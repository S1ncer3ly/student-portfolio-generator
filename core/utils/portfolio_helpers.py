import os
from pathlib import Path

import pillow_heif
from PIL import Image
from PIL import ImageOps


def convert_heic_to_jpg(heic_path, output_path, errors=None):
    """Convert a HEIC image to a JPEG that Google Slides can use.

    Phone-generated HEIC files are frequently RGBA or high-bit-depth images,
    neither of which JPEG can save directly. The optional ``errors`` list lets
    callers show the failure in Streamlit's main thread instead of using
    Streamlit from a parallel generation worker.
    """
    try:
        # Registering Pillow's HEIF opener keeps image metadata available for
        # orientation correction and supports modern HEIC pixel formats.
        pillow_heif.register_heif_opener()
        with Image.open(heic_path) as source:
            source.load()
            image = ImageOps.exif_transpose(source)

        # JPEG has no alpha channel. Blend transparent HEIC pixels onto white
        # before saving so they display correctly in the generated Slides.
        if image.mode in {"RGBA", "LA"}:
            rgba_image = image.convert("RGBA")
            jpeg_image = Image.new("RGB", rgba_image.size, "white")
            jpeg_image.paste(rgba_image, mask=rgba_image.getchannel("A"))
        elif image.mode == "RGB":
            jpeg_image = image
        else:
            # Covers 16-bit, palette, grayscale, and CMYK HEIC variations.
            jpeg_image = image.convert("RGB")

        # Do not leave a partially written JPEG for Google Slides to consume.
        output_path = Path(output_path)
        temporary_path = output_path.with_name(f"{output_path.name}.tmp")
        try:
            jpeg_image.save(temporary_path, "JPEG", quality=95)
            os.replace(temporary_path, output_path)
        finally:
            if temporary_path.exists():
                temporary_path.unlink()

        return True
    except Exception as error:
        if errors is not None:
            errors.append(str(error))
        return False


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
