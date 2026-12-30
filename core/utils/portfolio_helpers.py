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
_PHOTO_PREP_LOCK = None


def _photo_prep_lock():
    global _PHOTO_PREP_LOCK
    if _PHOTO_PREP_LOCK is None:
        import threading

        _PHOTO_PREP_LOCK = threading.Lock()
    return _PHOTO_PREP_LOCK


def _to_rgb_image(image):
    """Return an RGB copy. JPEG cannot store alpha or high-bit-depth modes."""
    if image.mode in {"RGBA", "LA"}:
        rgba_image = image.convert("RGBA")
        rgb_image = Image.new("RGB", rgba_image.size, "white")
        rgb_image.paste(rgba_image, mask=rgba_image.getchannel("A"))
        return rgb_image
    if image.mode == "RGB":
        return image.copy()
    return image.convert("RGB")


def prepare_slide_photo(source_path, output_path, errors=None, max_px=MAX_SLIDE_PHOTO_PX):
    """Decode one photo, downscale it, and write a compact JPEG for PowerPoint.

    The source may be HEIC, JPEG, or PNG. Only one decoded image is held at a
    time. Callers should insert ``output_path`` and then delete it.
    """
    source_path = Path(source_path)
    output_path = Path(output_path)
    temporary_path = output_path.with_name(f"{output_path.name}.tmp")

    try:
        ensure_heif_support()
        with _photo_prep_lock():
            with Image.open(source_path) as source:
                # Ask the decoder for a smaller frame when the format supports
                # it (JPEG draft, HEIC embedded thumbnail) before the full load.
                try:
                    source.draft("RGB", (max_px, max_px))
                except Exception:
                    pass
                source.load()
                transposed = ImageOps.exif_transpose(source)
                image = _to_rgb_image(transposed)
                if transposed is not source and transposed is not image:
                    transposed.close()

            image.thumbnail((max_px, max_px), Image.Resampling.LANCZOS)
            try:
                image.save(
                    temporary_path,
                    "JPEG",
                    quality=SLIDE_JPEG_QUALITY,
                    optimize=True,
                )
                os.replace(temporary_path, output_path)
            finally:
                image.close()
                if temporary_path.exists():
                    temporary_path.unlink()
        return True
    except Exception as error:
        logger.warning("Photo preparation failed for %s: %s", source_path, error)
        if errors is not None:
            errors.append(str(error))
        if output_path.exists():
            output_path.unlink()
        return False
    finally:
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
