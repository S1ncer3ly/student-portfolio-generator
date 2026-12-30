import os
import subprocess
import sys
import threading
from pathlib import Path

import pillow_heif
from PIL import Image
from PIL import ImageOps

from core.runtime import get_logger

# Phone photos are often 12–48 MP. Embedding them at full size for every week of
# every student is unnecessary for slides and can exhaust memory.
MAX_SLIDE_IMAGE_EDGE = 4096
HEIC_CONVERT_TIMEOUT_SECONDS = 120

_HEIF_LOCK = threading.Lock()
_HEIF_READY = False
_CONVERT_LOCK = threading.Lock()


def ensure_heif_support() -> None:
    """Register the HEIF opener once and keep decoder extras conservative."""
    global _HEIF_READY
    with _HEIF_LOCK:
        if _HEIF_READY:
            return
        pillow_heif.options.DECODE_THREADS = 1
        pillow_heif.options.THUMBNAILS = False
        pillow_heif.options.AUX_IMAGES = False
        pillow_heif.options.DEPTH_IMAGES = False
        pillow_heif.register_heif_opener(
            decode_threads=1,
            thumbnails=False,
            aux_images=False,
            depth_images=False,
        )
        _HEIF_READY = True


def _to_rgb_jpeg_image(image: Image.Image) -> Image.Image:
    # JPEG has no alpha channel. Blend transparent HEIC pixels onto white
    # before saving so they display correctly in the generated Slides.
    if image.mode in {"RGBA", "LA"}:
        rgba_image = image.convert("RGBA")
        jpeg_image = Image.new("RGB", rgba_image.size, "white")
        jpeg_image.paste(rgba_image, mask=rgba_image.getchannel("A"))
        return jpeg_image
    if image.mode == "RGB":
        return image
    # Covers 16-bit, palette, grayscale, and CMYK HEIC variations.
    return image.convert("RGB")


def _downscale_for_slides(image: Image.Image) -> Image.Image:
    width, height = image.size
    longest = max(width, height)
    if longest <= MAX_SLIDE_IMAGE_EDGE:
        return image
    scale = MAX_SLIDE_IMAGE_EDGE / float(longest)
    new_size = (max(1, int(width * scale)), max(1, int(height * scale)))
    return image.resize(new_size, Image.Resampling.LANCZOS)


def convert_heic_to_jpg_inprocess(heic_path, output_path, errors=None):
    """Convert a HEIC image to a JPEG in the current process."""
    try:
        # Registering Pillow's HEIF opener keeps image metadata available for
        # orientation correction and supports modern HEIC pixel formats.
        ensure_heif_support()
        with Image.open(heic_path) as source:
            source.load()
            image = ImageOps.exif_transpose(source)

        jpeg_image = _downscale_for_slides(_to_rgb_jpeg_image(image))

        # Do not leave a partially written JPEG for Google Slides to consume.
        output_path = Path(output_path)
        temporary_path = output_path.with_name(f"{output_path.name}.tmp")
        try:
            jpeg_image.save(temporary_path, "JPEG", quality=90)
            os.replace(temporary_path, output_path)
        finally:
            if temporary_path.exists():
                temporary_path.unlink()

        return True
    except Exception as error:
        if errors is not None:
            errors.append(str(error))
        return False


def convert_heic_to_jpg(heic_path, output_path, errors=None):
    """Convert a HEIC image to a JPEG that PowerPoint and Google Slides can use.

    Phone-generated HEIC files are frequently RGBA or high-bit-depth images,
    neither of which JPEG can save directly. Conversion runs in a child process
    so a native decoder crash is reported instead of killing Streamlit. The
    optional ``errors`` list lets callers show the failure in the UI.
    """
    logger = get_logger()
    # Resolve before spawning the worker: generation may run with a different
    # working directory than the project root used by `python -m`.
    heic_path = str(Path(heic_path).resolve())
    output_path = str(Path(output_path).resolve())

    if getattr(sys, "frozen", False):
        with _CONVERT_LOCK:
            return convert_heic_to_jpg_inprocess(heic_path, output_path, errors)

    command = [sys.executable, "-m", "core.heic_convert_worker", heic_path, output_path]
    try:
        with _CONVERT_LOCK:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=HEIC_CONVERT_TIMEOUT_SECONDS,
                cwd=str(Path(__file__).resolve().parent.parent.parent),
            )
    except subprocess.TimeoutExpired:
        message = f"HEIC conversion timed out after {HEIC_CONVERT_TIMEOUT_SECONDS}s"
        logger.error("%s (%s)", message, heic_path)
        if errors is not None:
            errors.append(message)
        return False
    except Exception as error:
        logger.exception("Could not start HEIC conversion worker for %s", heic_path)
        # Fall back to in-process conversion if the worker cannot be launched.
        with _CONVERT_LOCK:
            return convert_heic_to_jpg_inprocess(heic_path, output_path, errors)

    if completed.returncode == 0 and Path(output_path).exists():
        return True

    if completed.returncode < 0:
        message = (
            f"HEIC decoder crashed with signal {-completed.returncode} while reading "
            f"{Path(heic_path).name}"
        )
    elif completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "Unknown conversion error").strip()
        message = detail.splitlines()[-1] if detail else "Unknown conversion error"
    else:
        message = "HEIC conversion produced no JPEG output"

    logger.error("HEIC conversion failed for %s: %s", heic_path, message)
    if errors is not None:
        errors.append(message)
    if Path(output_path).exists() and completed.returncode != 0:
        try:
            Path(output_path).unlink()
        except OSError:
            pass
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
