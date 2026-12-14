"""Exercise the real match decision without media, FFmpeg or a model."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import audio_verify


class TwoWindowTest(unittest.TestCase):
    def test_both_samples_must_match(self):
        first = "orange purple silver green copper yellow crimson blue"
        middle = "chair desk window sofa table carpet curtain door"
        with tempfile.TemporaryDirectory() as tmp:
            srt = Path(tmp) / "test.srt"
            srt.write_text(f"1\n00:00:12,000 --> 00:00:15,000\n{first}\n开头\n\n"
                           f"2\n00:01:00,000 --> 00:01:04,000\n{middle}\n中段\n",
                           encoding="utf-8")
            for heard, expected in [((first, middle), True), ((first, first), False),
                                    ((middle, middle), False)]:
                with self.subTest(heard=heard), patch.object(audio_verify, "read_duration", return_value=120), \
                     patch.object(audio_verify, "speech_sample", side_effect=heard) as sample, \
                     redirect_stdout(StringIO()):
                    self.assertIs(audio_verify.verify("test.mp4", srt, None), expected)
                    self.assertEqual([c.args[1] for c in sample.call_args_list], [12.0, 60.0])
