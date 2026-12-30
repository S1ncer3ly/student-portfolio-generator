import gc
import os
from pathlib import Path

from PIL import Image
from PIL import ImageOps

from core.runtime import ensure_heif_support, logger

# Slide photo frames are about 11 inches wide. 2000 px on the long edge is
# enough for classroom projection and keeps decoded iPhone photos from
# exhausting Streamlit Community Cloud memory.
MAX_SLIDE_PHOTO_PX = 2000
SLIDE_JPEG_QUALITY = 82
PHOTO_EXTENSIONS = (
    ".heic",
    ".heif",
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".mpo",
    ".tif",
    ".tiff",
    ".bmp",
    ".gif",
)
_PHOTO_PREP_LOCK = None
_DRAFT_FORMATS = {"JPEG", "MPO"}


def _photo_prep_lock():
    global _PHOTO_PREP_LOCK
    if _PHOTO_PREP_LOCK is None:
        import threading

        _PHOTO_PREP_LOCK = threading.Lock()
    return _PHOTO_PREP_LOCK


def _image_needs_alpha(image):
    """Keep PNG only when the photo actually uses transparency."""
    if image.mode in {"RGBA", "LA"}:
        alpha = image.getchannel("A")
        extrema = alpha.getextrema()
        return extrema[0] < 255
    if image.mode == "P" and "transparency" in image.info:
        converted = image.convert("RGBA")
        try:
            return converted.getchannel("A").getextrema()[0] < 255
        finally:
            converted.close()
    return False


def _to_rgb_image(image):
    """Return an RGB copy. JPEG cannot store alpha or high-bit-depth modes."""
    if image.mode in {"RGBA", "LA"}:
        rgba_image = image.convert("RGBA")
        rgb_image = Image.new("RGB", rgba_image.size, "white")
        rgb_image.paste(rgba_image, mask=rgba_image.getchannel("A"))
        rgba_image.close()
        return rgb_image
    if image.mode == "RGB":
        return image.copy()
    return image.convert("RGB")


def _first_frame(source):
    """Return a loaded copy of the first frame, independent of container format."""
    try:
        source.seek(0)
    except (EOFError, ValueError):
        pass
    source.load()
    return source.copy()


def prepare_slide_photo(source_path, output_path, errors=None, max_px=MAX_SLIDE_PHOTO_PX):
    """Normalize one photo into a PowerPoint-safe file.

    Format is detected from file content, not the extension. Multi-frame
    containers such as MPO use the first frame. The result is a baseline JPEG
    unless the image truly needs alpha, in which case a PNG is written.
    Callers should insert ``output_path`` and then delete it.
    """
    source_path = Path(source_path)
    output_path = Path(output_path)
    temporary_path = output_path.with_name(f"{output_path.name}.tmp")

    frame = None
    transposed = None
    prepared = None
    try:
        ensure_heif_support()
        with _photo_prep_lock():
            with Image.open(source_path) as source:
                detected_format = (source.format or "").upper()
                if detected_format in _DRAFT_FORMATS:
                    try:
                        source.draft("RGB", (max_px, max_px))
                    except Exception:
                        pass
                frame = _first_frame(source)

            transposed = ImageOps.exif_transpose(frame)
            if transposed is not frame:
                frame.close()
                frame = None

            transposed.thumbnail((max_px, max_px), Image.Resampling.LANCZOS)

            if _image_needs_alpha(transposed):
                prepared = transposed.convert("RGBA")
                save_format = "PNG"
                save_kwargs = {"optimize": True}
            else:
                prepared = _to_rgb_image(transposed)
                save_format = "JPEG"
                save_kwargs = {
                    "quality": SLIDE_JPEG_QUALITY,
                    "optimize": True,
                    "progressive": False,
                }

            prepared.save(temporary_path, save_format, **save_kwargs)
            os.replace(temporary_path, output_path)
        return True
    except Exception as error:
        logger.warning("Photo preparation failed for %s: %s", source_path, error)
        if errors is not None:
            errors.append(str(error))
        if output_path.exists():
            output_path.unlink()
        return False
    finally:
        for image in (prepared, transposed, frame):
            if image is not None:
                try:
                    image.close()
                except Exception:
                    pass
        if temporary_path.exists():
            temporary_path.unlink()
        gc.collect()


def convert_heic_to_jpg(heic_path, output_path, errors=None):
    """Convert a HEIC image to a JPEG that Google Slides can use.

    Phone-generated HEIC files are frequently RGBA or high-bit-depth images,
    neither of which JPEG can save directly. The optional ``errors`` list lets
    callers show the failure in Streamlit's main thread instead of using
    Streamlit from a parallel generation worker.
    """
    return prepare_slide_photo(heic_path, output_path, errors)


def replace_text_recursive(shapes, replacements):
    """Deep search and replace tags like {{NAME}} inside groups."""
    for shape in shapes:
        if shape.has_text_frame:
            for paragraph in shape.text_frame.paragraphs:
                for run in paragraph.runs:
                    for key, value in replacements.items():
                        if key in run.text:
                            run.text = run.text.replace(key, str(value))
        if shape.shape_type == 6:
            replace_text_recursive(shape.shapes, replacements)
