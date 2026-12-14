"""Offline translation checks. No API clients or local credentials are loaded."""
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

import translate_srt as tr


class TranslationTest(unittest.TestCase):
    def test_retry_keeps_local_context_and_only_replaces_ambiguous_cue(self):
        complete = Mock(side_effect=["1|如果\n2|甲\n2|乙", "1|改写\n2|能完成", "1|就通知我。"])
        translate = tr.llm_translator(complete, None, 2)
        with redirect_stdout(StringIO()):
            self.assertEqual(translate(["If", "you can finish", "let me know."]),
                             ["如果", "能完成", "就通知我。"])
        self.assertEqual(complete.call_count, 3)
        self.assertEqual(complete.call_args_list[1].args[1].splitlines(),
                         ["context|If", "2|you can finish", "context|let me know."])

    def test_empty_response_can_recover(self):
        complete = Mock(side_effect=[None, "2|好。\n1|行吗？"])
        with redirect_stdout(StringIO()):
            self.assertEqual(tr.llm_translator(complete, None, 40)(["Okay?", "Yes."]), ["行吗？", "好。"])

    def test_failed_retry_reports_global_cue_numbers_once(self):
        for bad in [None, "", "1| \n2|None", "1|甲\n1|乙\n2|null"]:
            complete = Mock(side_effect=["1|甲\n2|乙", bad, bad])
            with redirect_stdout(StringIO()), self.assertRaisesRegex(ValueError, "cues 3, 4"):
                tr.llm_translator(complete, None, 2)(["A", "B", "C", "D", "E"])
            self.assertEqual(complete.call_count, 3)


class WorkingCopyTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.source = self.folder / "video.en.srt"
        self.source.write_text("1\n00:00:01,000 --> 00:00:03,000\nHello.\n\n", encoding="utf-8")
        self.target = self.folder / "video.en.bilingual.srt"
        self.target.write_bytes(b"reviewed")

    def run_offline(self, translations):
        argv = ["translate_srt.py", str(self.source), "-o", str(self.target)]
        with patch.object(sys, "argv", argv), patch.object(tr, "load_dotenv"), \
             patch.object(tr, "machine_translator", return_value=lambda lines: translations), \
             redirect_stdout(StringIO()):
            tr.main()

    def test_invalid_machine_translation_keeps_reviewed_copy(self):
        for result in [[None], [" "], []]:
            with self.assertRaisesRegex(SystemExit, "cues 1"):
                self.run_offline(result)
            self.assertEqual(self.target.read_bytes(), b"reviewed")

    def test_failed_write_cleans_staging_file_and_preserves_previous_copy(self):
        with patch.object(tr.pysrt.SubRipFile, "save", side_effect=OSError("disk full")), \
             self.assertRaises(OSError):
            self.run_offline(["你好。"])
        self.assertEqual(self.target.read_bytes(), b"reviewed")
        self.assertEqual(set(self.folder.iterdir()), {self.source, self.target})

    def test_valid_translations_preserve_source_and_timing(self):
        self.run_offline(["你好。"])
        self.assertIn("00:00:01,000 --> 00:00:03,000\nHello.\n你好。", self.target.read_text(encoding="utf-8"))
