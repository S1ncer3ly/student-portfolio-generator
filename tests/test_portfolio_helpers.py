import tempfile
import unittest
from pathlib import Path

import pillow_heif
from PIL import Image

from core.utils.portfolio_helpers import convert_heic_to_jpg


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


if __name__ == "__main__":
    unittest.main()
