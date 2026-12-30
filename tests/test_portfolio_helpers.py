import tempfile
import unittest
from pathlib import Path

import pillow_heif
from PIL import Image

from core.utils.portfolio_helpers import (
    MAX_SLIDE_PHOTO_PX,
    convert_heic_to_jpg,
    prepare_slide_photo,
)


class ConvertHeicToJpgTests(unittest.TestCase):
    def test_converts_an_rgba_heic_to_rgb_jpeg(self):
        """Opaque HEIC photos become baseline RGB JPEGs for PowerPoint."""
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "opaque.heic"
            output = Path(directory) / "converted.jpg"
            pillow_heif.from_pillow(Image.new("RGBA", (24, 16), (255, 0, 0, 255))).save(source)

            errors = []
            self.assertTrue(convert_heic_to_jpg(source, output, errors))
            self.assertEqual(errors, [])

            with Image.open(output) as result:
                self.assertEqual(result.format, "JPEG")
                self.assertEqual(result.mode, "RGB")
                self.assertEqual(result.size, (24, 16))

    def test_returns_the_decoder_error_without_streamlit_worker_calls(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "not-an-image.heic"
            output = Path(directory) / "converted.jpg"
            source.write_text("not a HEIC image")

            errors = []
            self.assertFalse(convert_heic_to_jpg(source, output, errors))
            self.assertTrue(errors)
            self.assertFalse(output.exists())

    def test_normalizes_mpo_and_misnamed_png_for_slide_insertion(self):
        """Phone MPOs and PNGs named .jpg must become pptx-safe images."""
        from pptx import Presentation
        from pptx.enum.shapes import MSO_SHAPE_TYPE
        from pptx.util import Inches

        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            mpo_path = folder / "Ananya Jain_W1.jpg"
            png_named_jpg = folder / "Ananya Jain_W2.jpg"
            mpo_out = folder / "week1.jpg"
            png_out = folder / "week2.jpg"

            frame_one = Image.new("RGB", (48, 32), (200, 30, 30))
            frame_two = Image.new("RGB", (48, 32), (30, 30, 200))
            frame_one.save(mpo_path, format="MPO", save_all=True, append_images=[frame_two])
            Image.new("RGB", (40, 28), (20, 140, 60)).save(png_named_jpg, format="PNG")

            with Image.open(mpo_path) as opened:
                self.assertEqual(opened.format, "MPO")
            with Image.open(png_named_jpg) as opened:
                self.assertEqual(opened.format, "PNG")

            errors = []
            self.assertTrue(prepare_slide_photo(mpo_path, mpo_out, errors))
            self.assertTrue(prepare_slide_photo(png_named_jpg, png_out, errors))
            self.assertEqual(errors, [])

            with Image.open(mpo_out) as result:
                self.assertEqual(result.format, "JPEG")
                self.assertEqual(result.mode, "RGB")
            with Image.open(png_out) as result:
                self.assertEqual(result.format, "JPEG")
                self.assertEqual(result.mode, "RGB")

            presentation = Presentation()
            slide = presentation.slides.add_slide(presentation.slide_layouts[6])
            slide.shapes.add_picture(str(mpo_out), Inches(0.5), Inches(0.5), Inches(2), Inches(1.5))
            slide.shapes.add_picture(str(png_out), Inches(3.0), Inches(0.5), Inches(2), Inches(1.5))
            pictures = [shape for shape in slide.shapes if shape.shape_type == MSO_SHAPE_TYPE.PICTURE]
            self.assertEqual(len(pictures), 2)

            pptx_path = folder / "normalized.pptx"
            presentation.save(pptx_path)
            self.assertTrue(pptx_path.exists())

    def test_keeps_png_when_the_photo_truly_needs_alpha(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "transparent.png"
            output = Path(directory) / "slide.jpg"
            Image.new("RGBA", (20, 12), (255, 0, 0, 80)).save(source)

            errors = []
            self.assertTrue(prepare_slide_photo(source, output, errors))
            self.assertEqual(errors, [])
            with Image.open(output) as result:
                self.assertEqual(result.format, "PNG")
                self.assertEqual(result.mode, "RGBA")

    def test_downscales_large_photos_before_slide_insertion(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "iphone.jpg"
            output = Path(directory) / "slide.jpg"
            Image.new("RGB", (4032, 3024), (12, 80, 160)).save(source, quality=90)

            errors = []
            self.assertTrue(prepare_slide_photo(source, output, errors))
            self.assertEqual(errors, [])

            with Image.open(output) as result:
                self.assertEqual(result.format, "JPEG")
                self.assertEqual(result.mode, "RGB")
                self.assertLessEqual(max(result.size), MAX_SLIDE_PHOTO_PX)
                self.assertGreater(min(result.size), 0)


class GenerationMemoryHelpersTests(unittest.TestCase):
    def test_zip_is_written_to_disk_one_pptx_at_a_time(self):
        from core.presentation_generator import _zip_finished_presentations

        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "Ada_Lovelace.pptx").write_bytes(b"pptx-a")
            (folder / "Alan_Turing.pptx").write_bytes(b"pptx-b")
            (folder / "notes.txt").write_text("ignore")
            zip_path = folder / "Finished_PPTs.zip"

            _zip_finished_presentations(str(folder), str(zip_path))

            self.assertTrue(zip_path.exists())
            import zipfile

            with zipfile.ZipFile(zip_path) as archive:
                self.assertEqual(
                    sorted(archive.namelist()),
                    ["Ada_Lovelace.pptx", "Alan_Turing.pptx"],
                )


if __name__ == "__main__":
    unittest.main()
