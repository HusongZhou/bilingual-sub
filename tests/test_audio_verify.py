from pathlib import Path
import tempfile
import unittest
import sys
from contextlib import redirect_stderr
from io import StringIO
from unittest.mock import patch

import audio_verify


class AudioDeliveryTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.folder = Path(self.directory.name)
        self.source = self.folder / "original.mp4"
        self.source.write_bytes(b"wrong audio")
        self.subtitle = self.folder / "example.en.bilingual.srt"
        self.subtitle.write_text(
            "1\n00:00:02,150 --> 00:00:04,250\nEnglish line.\n中文字幕。\n\n",
            encoding="utf-8",
        )

    def test_wrong_in_place_audio_is_replaced_after_recheck(self):
        with patch("audio_verify.ensure_model"), \
             patch("audio_verify.verify", side_effect=[False, True]) as verify, \
             patch("audio_verify.download_original") as download, \
             patch("audio_verify.replace_audio", side_effect=self.write_replacement):
            audio_verify.deliver(self.source, self.source, self.source, self.subtitle, "source-url")

        self.assertEqual(verify.call_count, 2)
        download.assert_called_once()
        self.assertEqual(self.source.read_bytes(), b"verified audio")
        self.assertEqual(list(self.folder.glob("*.mp4")), [self.source])

    def test_missing_local_model_does_not_start_download(self):
        # Replacing the mapping avoids clearing and re-exporting the process environment.
        with patch("audio_verify.os.environ", {"LOCALAPPDATA": str(self.folder)}), \
             patch("audio_verify.urlopen") as transfer:
            with self.assertRaisesRegex(RuntimeError, "Missing cached Whisper"):
                audio_verify.deliver(self.source, self.source, self.source, self.subtitle, None)
            transfer.assert_not_called()

    def test_local_edit_mismatch_does_not_recover_original_audio(self):
        target = self.folder / "original_cut_burned.mp4"
        target.write_bytes(b"previous cut")
        with patch("audio_verify.ensure_model"), patch("audio_verify.verify", return_value=False), \
             patch("audio_verify.download_original") as download:
            with self.assertRaisesRegex(RuntimeError, "Local audio"):
                audio_verify.deliver(self.source, target, self.source, self.subtitle, None)
            download.assert_not_called()
        self.assertEqual(target.read_bytes(), b"previous cut")

    def test_bad_subtitles_do_not_publish_a_burn_or_overwrite_tracks(self):
        target = self.folder / "original_burned.mp4"
        target.write_bytes(b"previous burn")
        chinese = self.folder / "original.zh-Hans.srt"
        chinese.write_bytes(b"previous SRT")
        argv = ["audio_verify.py", str(self.source), str(target), str(self.source), str(self.subtitle),
                "--chinese-output", str(chinese)]
        for text in ["1\n00:00:00,000 --> 00:00:02,000\nMissing Chinese.\n",
                     "1\n00:00:02,000 --> 00:00:01,000\nNegative.\n反向。\n",
                     self.subtitle.read_text(encoding="utf-8") + "2\ninvalid timestamp\nEnglish\n中文\n"]:
            self.subtitle.write_text(text, encoding="utf-8")
            with patch.object(sys, "argv", argv), patch("audio_verify.deliver") as deliver, \
                 redirect_stderr(StringIO()), self.assertRaises(SystemExit) as stop:
                audio_verify.main()
            self.assertEqual(stop.exception.code, 1)
            deliver.assert_not_called()
            self.assertEqual(target.read_bytes(), b"previous burn")
            self.assertEqual(chinese.read_bytes(), b"previous SRT")

    def test_failed_recheck_preserves_original_and_previous_output(self):
        draft = self.folder / "candidate.mp4"
        target = self.folder / "finished.mp4"
        draft.write_bytes(b"draft video")
        target.write_bytes(b"previous video")
        with patch("audio_verify.ensure_model"), \
             patch("audio_verify.verify", side_effect=[False, False]), \
             patch("audio_verify.download_original"), \
             patch("audio_verify.replace_audio", side_effect=self.write_replacement):
            with self.assertRaisesRegex(RuntimeError, "still does not match"):
                audio_verify.deliver(draft, target, self.source, self.subtitle, "source-url")

        self.assertEqual(target.read_bytes(), b"previous video")
        self.assertEqual(self.source.read_bytes(), b"wrong audio")

    def test_single_language_srts_share_the_reviewed_timing(self):
        english = self.folder / "example.en.cleaned.srt"
        chinese = self.folder / "example.zh-Hans.srt"
        self.subtitle.write_text(
            "1\n00:00:02,150 --> 00:00:04,250\nEnglish line.\n中文字幕。\n保留 AI 品牌名。\n\n",
            encoding="utf-8",
        )
        audio_verify.write_subtitle_tracks(self.subtitle, english, chinese)
        self.assertEqual(english.read_text(encoding="utf-8"),
                         "1\n00:00:02,150 --> 00:00:04,250\nEnglish line.\n\n")
        self.assertEqual(chinese.read_text(encoding="utf-8"),
                         "1\n00:00:02,150 --> 00:00:04,250\n中文字幕。\n保留 AI 品牌名。\n\n")

    def test_missing_translation_preserves_existing_tracks(self):
        english = self.folder / "example.en.cleaned.srt"
        chinese = self.folder / "example.zh-Hans.srt"
        self.subtitle.write_text("1\n00:00:02,150 --> 00:00:04,250\nEnglish line.\n\n",
                                 encoding="utf-8")
        english.write_text("existing English", encoding="utf-8")
        chinese.write_text("existing Chinese", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "cue 1"):
            audio_verify.write_subtitle_tracks(self.subtitle, english, chinese)
        self.assertEqual(english.read_text(encoding="utf-8"), "existing English")
        self.assertEqual(chinese.read_text(encoding="utf-8"), "existing Chinese")

    @staticmethod
    def write_replacement(video, audio, output):
        output.write_bytes(b"verified audio")


if __name__ == "__main__":
    unittest.main()
