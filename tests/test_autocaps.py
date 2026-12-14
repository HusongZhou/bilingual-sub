"""Run: python -m unittest discover tests"""
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import autocaps  # noqa: E402


def srt(rows):
    return autocaps.format_srt(rows)


# Shaped like YouTube's en-orig auto-captions: every cue lasts until the cue after next.
ROLLING = srt([
    (0.00, 3.76, "To start with, believe in"),
    (2.16, 5.48, "yourself,"),
    (3.76, 7.36, "because that's"),
    (5.48, 9.56, "what matters most."),
    (7.36, 11.56, ">> Welcome to Ms. Mojo, and today we're"),
    (9.56, 13.84, "counting down our picks for the show's"),
    (11.56, 14.40, "most uplifting words of"),
    (13.84, 15.76, "wisdom."),
    (14.40, 17.44, ">> You ca n't do that. [music] I don't want"),
    (15.76, 19.60, "to hear it.  All right?"),
    (17.44, 21.04, ".   So, you know,"),
    (19.60, 21.68, "knock it off."),
])

MANUAL = srt([
    (0.0, 2.5, "Believe in yourself."),
    (2.6, 5.0, "Believe in one another."),
    (5.2, 8.0, "That's fundamental to being alive."),
])

BARE = srt([
    (0.0, 3.0, "so today we are going to"),
    (1.5, 4.5, "talk about nate and why"),
    (3.0, 6.0, "he turns on ted in the"),
    (4.5, 7.5, "second season of the show"),
    (6.0, 9.0, "and what his father has"),
    (7.5, 10.0, "to do with all of it"),
])


def texts(cues):
    return [t for _, _, t in cues]


class Rolling(unittest.TestCase):
    def setUp(self):
        self.src = autocaps.parse_srt(ROLLING)
        self.out, self.kind, self.reseg, _ = autocaps.process(self.src, "auto")

    def test_classified_and_resegmented(self):
        self.assertEqual(self.kind, "rolling-punct")
        self.assertTrue(self.reseg)

    def test_check_passes(self):
        self.assertEqual(autocaps.check(self.out, source=self.src), [])

    def test_sentence_tail_not_glued_to_next(self):
        for t in texts(self.out):
            self.assertFalse("wisdom." in t and "You" in t, t)

    def test_abbreviation_is_not_a_sentence_end(self):
        self.assertTrue(any("Ms. Mojo" in t for t in texts(self.out)))
        self.assertTrue(any(t.startswith("Welcome") for t in texts(self.out)))

    def test_long_sentence_split_at_comma(self):
        self.assertTrue(texts(self.out)[0].endswith("yourself,"), texts(self.out))
        self.assertTrue(texts(self.out)[1].startswith("because"), texts(self.out))

    def test_noise_removed(self):
        joined = "\n".join(texts(self.out))
        self.assertIn("can't", joined)
        for bad in (">>", "[music]", "  ", " n't"):
            self.assertNotIn(bad, joined)
        for t in texts(self.out):
            self.assertRegex(t, r"\w")

    def test_no_overlaps(self):
        for a, b in zip(self.out, self.out[1:]):
            self.assertLessEqual(a[1], b[0] + 1e-6)


class Manual(unittest.TestCase):
    def test_left_untouched(self):
        src = autocaps.parse_srt(MANUAL)
        out, kind, reseg, _ = autocaps.process(src, "auto")
        self.assertEqual(kind, "clean")
        self.assertFalse(reseg)
        self.assertEqual(out, src)


class Bare(unittest.TestCase):
    def test_only_clamped(self):
        src = autocaps.parse_srt(BARE)
        out, kind, reseg, _ = autocaps.process(src, "auto")
        self.assertEqual(kind, "rolling-bare")
        self.assertFalse(reseg)
        self.assertEqual(texts(out), texts(src))
        for a, b in zip(out, out[1:]):
            self.assertLessEqual(a[1], b[0] + 1e-6)

    def test_forced_on_keeps_words(self):
        src = autocaps.parse_srt(BARE)
        out, _, reseg, _ = autocaps.process(src, "on")
        self.assertTrue(reseg)
        self.assertEqual(" ".join(texts(out)).split(), " ".join(texts(src)).split())


class PickTrack(unittest.TestCase):
    def make(self, info, langs):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        d = directory.name
        base = os.path.join(d, "Video")
        if info is not None:
            with open(base + ".info.json", "w", encoding="utf-8") as f:
                json.dump(info, f)
        for lang, body in langs.items():
            with open(f"{base}.{lang}.srt", "w", encoding="utf-8") as f:
                f.write(body)
        return base

    def test_auto_prefers_en_orig(self):
        base = self.make({"language": "en-US", "subtitles": {"live_chat": []},
                          "automatic_captions": {"en": [], "en-orig": []}},
                         {"en": ROLLING, "en-orig": ROLLING})
        path, kind = autocaps.pick_track(base)
        self.assertTrue(path.endswith(".en-orig.srt"))
        self.assertEqual(kind, "auto")

    def test_human_subs_win(self):
        base = self.make({"language": "en", "subtitles": {"en": []}, "automatic_captions": {"en-orig": []}},
                         {"en": MANUAL, "en-orig": ROLLING})
        path, kind = autocaps.pick_track(base)
        self.assertTrue(path.endswith(".en.srt"))
        self.assertEqual(kind, "manual")

    def test_regional_human_track_beats_machine_translation(self):
        base = self.make({"subtitles": {"en-GB": []}},
                         {"en": ROLLING, "en-GB": MANUAL, "en-orig": ROLLING})
        self.assertEqual(autocaps.pick_track(base), (base + ".en-GB.srt", "manual"))

    def test_missing_manual_track_does_not_relabel_autogenerated_en(self):
        base = self.make({"subtitles": {"en-GB": []}}, {"en": ROLLING, "en-orig": ROLLING})
        self.assertEqual(autocaps.pick_track(base), (base + ".en-orig.srt", "auto"))

    def test_no_info_json_prefers_non_rolling(self):
        base = self.make(None, {"en": MANUAL, "en-orig": ROLLING})
        path, kind = autocaps.pick_track(base)
        self.assertTrue(path.endswith(".en.srt"))
        self.assertEqual(kind, "unknown")

    def test_nothing_found(self):
        base = self.make(None, {})
        with self.assertRaises(FileNotFoundError):
            autocaps.pick_track(base)


class WorkingCopyTest(unittest.TestCase):
    def check_file(self, content):
        with tempfile.TemporaryDirectory() as directory, redirect_stdout(StringIO()):
            source = os.path.join(directory, "work.srt")
            with open(source, "w", encoding="utf-8") as f:
                f.write(content)
            return autocaps.main([source, "--check", "--bilingual"])

    def test_required_translation_detects_missing_whole_track(self):
        self.assertEqual(self.check_file(MANUAL), 1)
        self.assertEqual(self.check_file(srt([(0, 2, "Hello.\n你好。")])), 0)

    def test_empty_and_invalid_time_are_not_valid_copies(self):
        self.assertEqual(self.check_file(""), 1)
        self.assertEqual(self.check_file(srt([(2, 2, "Hello.\n你好。")])), 1)


if __name__ == "__main__":
    unittest.main()
