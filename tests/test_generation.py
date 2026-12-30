import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd
import pillow_heif
from PIL import Image
from pptx import Presentation
from pptx.util import Inches

from core.presentation_generator import process_single_student, safe_presentation_filename
from core.runtime import configure_runtime, fault_log_path, log_path


def _write_template(path: Path) -> None:
    presentation = Presentation()
    presentation.slide_width = Inches(13.333)
    presentation.slide_height = Inches(7.5)
    blank = presentation.slide_layouts[6]
    for index in range(8):
        slide = presentation.slides.add_slide(blank)
        if index == 1:
            box = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(8), Inches(1))
            box.text_frame.paragraphs[0].text = "{{NAME}} {{CLASS}} {{SECTION}} {{THEME}}"
    presentation.save(path)


class GenerationTests(unittest.TestCase):
    def test_safe_filename_strips_path_separators(self):
        self.assertEqual(safe_presentation_filename("Ada Lovelace", 0), "Ada_Lovelace.pptx")
        self.assertNotIn("/", safe_presentation_filename("A/B", 1))
        self.assertTrue(safe_presentation_filename("A/B", 1).endswith(".pptx"))

    def test_runtime_logging_helpers_point_at_log_files(self):
        configure_runtime()
        self.assertTrue(str(log_path()).endswith(".log"))
        self.assertTrue(str(fault_log_path()).endswith(".log"))

    def test_process_single_student_builds_pptx_from_heic_photos(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for week in range(1, 5):
                week_dir = root / f"Week {week}"
                week_dir.mkdir()
                photo = week_dir / f"Ada Lovelace_W{week}.heic"
                pillow_heif.from_pillow(Image.new("RGB", (64, 48), (week * 40, 80, 120))).save(photo)

            template = root / "template.pptx"
            _write_template(template)
            row = pd.Series({"Name": "Ada Lovelace", "Class": "1", "Section": "A"})
            mapping = {"name": "Name", "class": "Class", "section": "Section", "theme": None}

            previous_cwd = os.getcwd()
            os.chdir(root)
            try:
                result = process_single_student(
                    0, row, mapping, str(root), None, None, "Local Computer",
                    "Heroes", str(template), {}, {}, threading.Event(), 4, {}, None
                )
            finally:
                os.chdir(previous_cwd)

            self.assertTrue(result["success"], result)
            output = root / "Finished_PPTs" / "Ada_Lovelace.pptx"
            self.assertTrue(output.exists())

    def test_bad_student_returns_error_instead_of_raising(self):
        row = pd.Series({"Name": "Broken Student", "Class": "1", "Section": "A"})
        mapping = {"name": "Name", "class": "Class", "section": "Section", "theme": None}
        result = process_single_student(
            0, row, mapping, "/tmp/does-not-matter", None, None, "Local Computer",
            "Heroes", "/tmp/missing-template.pptx", {}, {}, threading.Event(), 4, {}, None
        )
        self.assertFalse(result["success"])
        self.assertTrue(result["error"])
        self.assertTrue(any("Critical Error" in line for line in result["logs"]))

    def test_missing_photo_does_not_fail_the_student(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for week in range(1, 5):
                (root / f"Week {week}").mkdir()
            template = root / "template.pptx"
            _write_template(template)
            row = pd.Series({"Name": "No Photos", "Class": "1", "Section": "A"})
            mapping = {"name": "Name", "class": "Class", "section": "Section", "theme": None}

            previous_cwd = os.getcwd()
            os.chdir(root)
            try:
                result = process_single_student(
                    1, row, mapping, str(root), None, None, "Local Computer",
                    "Heroes", str(template), {}, {}, threading.Event(), 4, {}, None
                )
            finally:
                os.chdir(previous_cwd)

            self.assertTrue(result["success"], result)
            self.assertTrue((root / "Finished_PPTs" / "No_Photos.pptx").exists())
            self.assertTrue(any("Not found" in line for line in result["logs"]))


class GeneratePresentationsLoopTests(unittest.TestCase):
    def test_one_failing_student_is_skipped_and_reported(self):
        from core import presentation_generator

        dataframe = pd.DataFrame([
            {"Name": "Good Student", "Class": "1", "Section": "A"},
            {"Name": "Bad Student", "Class": "1", "Section": "A"},
        ])
        mapping = {"name": "Name", "class": "Class", "section": "Section", "theme": None}

        def fake_process(index, row, *args, **kwargs):
            name = row[mapping["name"]]
            if name == "Bad Student":
                return {"name": name, "success": False, "logs": ["boom"], "error": "bad photo"}
            return {"name": name, "success": True, "logs": ["ok"], "error": None}

        fake_st = MagicMock()
        fake_st.session_state = {}
        fake_st.progress.return_value = MagicMock()
        fake_st.empty.return_value = MagicMock()
        fake_st.expander.return_value = MagicMock()

        with tempfile.TemporaryDirectory() as directory:
            with patch.object(presentation_generator, "st", fake_st), \
                    patch.object(presentation_generator, "process_single_student", side_effect=fake_process):
                presentation_generator.generate_presentations(
                    directory, None, None, None, "Local Computer",
                    "template.pptx", dataframe, mapping, "Heroes", 4
                )

        error_messages = [call.args[0] for call in fake_st.error.call_args_list]
        self.assertTrue(any("Bad Student" in str(message) for message in error_messages))
        success_text = fake_st.empty.return_value.success.call_args[0][0]
        self.assertIn("1 presentations created", success_text)
        self.assertIn("1 skipped", success_text)


if __name__ == "__main__":
    unittest.main()
