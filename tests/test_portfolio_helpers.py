import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pillow_heif
from PIL import Image

from core.utils.portfolio_helpers import (
    MAX_SLIDE_IMAGE_EDGE,
    convert_heic_to_jpg,
    convert_heic_to_jpg_inprocess,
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

    def test_inprocess_conversion_still_handles_rgba(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "transparent.heic"
            output = Path(directory) / "converted.jpg"
            pillow_heif.from_pillow(Image.new("RGBA", (24, 16), (255, 0, 0, 127))).save(source)

            errors = []
            self.assertTrue(convert_heic_to_jpg_inprocess(source, output, errors))
            self.assertEqual(errors, [])
            with Image.open(output) as result:
                self.assertEqual(result.mode, "RGB")

    def test_returns_the_decoder_error_without_streamlit_worker_calls(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "not-an-image.heic"
            output = Path(directory) / "converted.jpg"
            source.write_text("not a HEIC image")

            errors = []
            self.assertFalse(convert_heic_to_jpg(source, output, errors))
            self.assertTrue(errors)
            self.assertFalse(output.exists())

    def test_reports_a_native_decoder_crash_instead_of_dying(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "photo.heic"
            output = Path(directory) / "converted.jpg"
            source.write_bytes(b"placeholder")
            crashed = subprocess.CompletedProcess(
                args=["python"], returncode=-11, stdout="", stderr=""
            )
            errors = []
            with patch("core.utils.portfolio_helpers.subprocess.run", return_value=crashed):
                self.assertFalse(convert_heic_to_jpg(source, output, errors))
            self.assertTrue(errors)
            self.assertIn("crashed with signal 11", errors[0])
            self.assertFalse(output.exists())

    def test_downscales_very_large_heic_images(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "huge.heic"
            output = Path(directory) / "converted.jpg"
            pillow_heif.from_pillow(
                Image.new("RGB", (MAX_SLIDE_IMAGE_EDGE + 200, 800), (10, 20, 30))
            ).save(source)

            errors = []
            self.assertTrue(convert_heic_to_jpg_inprocess(source, output, errors), errors)
            with Image.open(output) as result:
                self.assertLessEqual(max(result.size), MAX_SLIDE_IMAGE_EDGE)
                self.assertEqual(result.mode, "RGB")


if __name__ == "__main__":
    unittest.main()
