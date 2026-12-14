"""Run: python -m unittest discover tests"""
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cut  # noqa: E402

FPS = 25
FRAMES = [i / FPS for i in range(25 * 60)]          # one minute at 25 fps
KEYS = [float(k) for k in range(0, 60, 2)]           # a keyframe every 2 s


class PlanTest(unittest.TestCase):
    def test_kept_ranges_are_exact(self):
        self.assertEqual(cut.kept_ranges([(10.0, 13.3), (40.0, 41.0)], 60.0),
                         [(0.0, 10.0), (13.3, 40.0), (41.0, 60.0)])

    def test_overlapping_and_edge_ranges(self):
        self.assertEqual(cut.parse_ranges("0:10-0:20, 0:15-0:25"), [(10.0, 25.0)])
        self.assertEqual(cut.kept_ranges([(0.0, 5.0)], 60.0), [(5.0, 60.0)])
        self.assertEqual(cut.kept_ranges([(55.0, 60.0)], 60.0), [(0.0, 55.0)])

    def test_segments_reencode_only_up_to_next_keyframe(self):
        segs = cut.plan_segments([(0.0, 10.0), (13.3, 40.0)], KEYS)
        self.assertEqual(segs, [("copy", 0.0, 10.0), ("enc", 13.3, 14.0), ("copy", 14.0, 40.0)])

    def test_cut_on_keyframe_needs_no_reencode(self):
        self.assertEqual(cut.plan_segments([(20.0, 30.0)], KEYS), [("copy", 20.0, 30.0)])

    def test_piece_without_keyframe_is_reencoded_whole(self):
        self.assertEqual(cut.plan_segments([(20.5, 21.5)], KEYS), [("enc", 20.5, 21.5)])

    def test_copy_only_snaps_forward(self):
        self.assertEqual(cut.snap_to_keyframes([(0.0, 10.0), (13.3, 40.0)], KEYS, 60.0),
                         [(0.0, 10.0), (14.0, 40.0)])

    def test_preview_reports_actual_keyframes_without_touching_outputs(self):
        with tempfile.TemporaryDirectory() as folder:
            video = Path(folder) / "review sample.mp4"
            subtitle = video.with_suffix(".en.cleaned.srt")
            subtitle.write_text("1\n00:00:01,000 --> 00:00:02,000\nHello.\n", encoding="utf-8")
            streams = [{"codec_type": "video", "codec_name": "h264"}]
            log = StringIO()
            with patch.object(sys, "argv", ["cut.py", str(video), "--remove", "10-13.3", "--dry-run"]), \
                 patch("cut.probe", return_value=(60, KEYS, FRAMES, streams)), \
                 patch("cut.copy_only") as encode, redirect_stdout(log):
                cut.main()
            encode.assert_not_called()
            self.assertIn("0:14.000 -> 1:00.000", log.getvalue())
            self.assertEqual(list(Path(folder).iterdir()), [subtitle])

    def test_frame_count_and_spans(self):
        self.assertEqual(cut.frame_count(FRAMES, 13.3, 14.0), 17)   # frames 13.32 .. 13.96
        (s, e), = cut.frame_spans([(13.3, 14.0)], FRAMES, FPS, 1)
        self.assertAlmostEqual(s, 13.32)
        self.assertAlmostEqual(e, 13.32 + 17 / FPS)


class ShiftSrtTest(unittest.TestCase):
    def shift(self, text, pieces):
        with tempfile.TemporaryDirectory() as d:
            src, dst = os.path.join(d, "a.srt"), os.path.join(d, "a.cut.srt")
            with open(src, "w", encoding="utf-8") as f:
                f.write(text)
            cut.shift_srt(src, pieces, dst)
            with open(dst, encoding="utf-8") as f:
                return f.read()

    def test_shift_drop_and_clip(self):
        text = ("1\n00:00:08,000 --> 00:00:11,000\nbefore\n\n"
                "2\n00:00:11,000 --> 00:00:12,000\nad\n\n"
                "3\n00:00:13,500 --> 00:00:15,000\nafter\n\n")
        out = self.shift(text, [(0.0, 10.0), (13.0, 60.0)])
        self.assertIn("00:00:08,000 --> 00:00:10,000\nbefore", out)   # clipped at the cut
        self.assertNotIn("ad", out)                                    # inside the cut
        self.assertIn("00:00:10,500 --> 00:00:12,000\nafter", out)    # shifted by 3 s

    def test_short_cue_away_from_cuts_is_kept(self):
        text = "1\n00:00:30,000 --> 00:00:30,150\nUh\n\n"
        self.assertIn("Uh", self.shift(text, [(0.0, 10.0), (13.0, 60.0)]))

    def test_sliver_left_by_a_cut_is_dropped(self):
        text = "1\n00:00:09,900 --> 00:00:11,000\nmostly cut\n\n"
        self.assertNotIn("mostly cut", self.shift(text, [(0.0, 10.0), (13.0, 60.0)]))


if __name__ == "__main__":
    unittest.main()
