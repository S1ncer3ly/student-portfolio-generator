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
        """JPEG rejects RGBA directly; Google Slides needs a valid RGB JPEG."""
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "transparent.heic"
            output = Path(directory) / "converted.jpg"
            pillow_heif.from_pillow(Image.new("RGBA", (24, 16), (255, 0, 0, 127))).save(source)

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
