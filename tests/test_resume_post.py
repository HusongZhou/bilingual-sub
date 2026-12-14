"""Run the actual resume path with temporary audio and brief stand-ins."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


def bash_executable():
    if os.name == "nt":
        git = shutil.which("git")
        shell = Path(git).resolve().parents[1] / "bin/bash.exe" if git else None
        return str(shell) if shell and shell.is_file() else None
    return shutil.which("bash")


@unittest.skipUnless(bash_executable(), "Requires Bash (Git Bash on Windows)")
class ResumeTest(unittest.TestCase):
    def test_output_directory_is_local_and_cli_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copyfile(Path(__file__).resolve().parents[1] / "bilingual_sub.sh",
                            root / "bilingual_sub.sh")
            (root / ".output-dir").write_bytes(b"/library/local directory\r\n")
            # Stop at the downloader boundary, with no network or user configuration.
            stubs = """
ffmpeg() { return 91; }
powershell.exe() { return 0; }
yt-dlp() {
  while [[ $# -gt 0 ]]; do
    if [[ "$1" == "-P" ]]; then printf 'root=%s\\n' "$2" >&2; return 93; fi
    shift
  done
  return 94
}
source "$0"
"""
            for args, expected in [([], "/library/local directory"),
                                   (["--out-dir", "/other folder"], "/other folder")]:
                result = subprocess.run(
                    [bash_executable(), "--noprofile", "--norc", "-c", stubs,
                     "./bilingual_sub.sh", "https://example.invalid/demo", *args],
                    cwd=root, capture_output=True, encoding="utf-8", errors="replace", timeout=25)
                self.assertEqual(result.returncode, 93, result.stderr)
                self.assertIn("root=" + expected, result.stderr.splitlines())

    def test_cut_requires_its_own_review_and_passes_the_cut_flag_to_post(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sub = root / "bilingual-sub"
            post = root / "bilibili-post/scripts"
            media = root / "test video"
            for directory in (sub, post, media / "review"):
                directory.mkdir(parents=True)
            shutil.copyfile(Path(__file__).resolve().parents[1] / "bilingual_sub.sh",
                            sub / "bilingual_sub.sh")
            video = media / "talk_cut.mp4"
            video.write_bytes(b"video")
            (media / "review/talk.en.bilingual.srt").write_text("original", encoding="utf-8")
            (sub / "audio_verify.py").write_text("""
import sys
from pathlib import Path
assert Path(sys.argv[4]).read_text(encoding="utf-8") == "reviewed cut"
for flag in ("--english-output", "--chinese-output"):
    Path(sys.argv[sys.argv.index(flag) + 1]).write_bytes(b"shifted track")
""", encoding="utf-8")
            (post / "bili_brief.py").write_text("""
import sys
from pathlib import Path
video = Path(sys.argv[1])
assert video.name == "talk_cut.mp4" and sys.argv[2:] == ["--cut"]
assert (video.parent / "talk.en.cleaned.cut.srt").read_bytes() == b"shifted track"
assert (video.parent / "talk.zh-Hans.cut.srt").read_bytes() == b"shifted track"
if (video.parent / "simulate_failure").exists():
    sys.exit(1)
(video.parent / "sent").touch()
""", encoding="utf-8")

            def resume(expected_code, error=""):
                # Make FFmpeg discoverable, but fail if the script tries to run it.
                result = subprocess.run(
                    [bash_executable(), "--noprofile", "--norc", "-c",
                     'ffmpeg() { return 91; }; yt-dlp() { return 92; }; source "$0"', "./bilingual_sub.sh",
                     "--resume", "../test video/talk_cut.mp4", "--cut", "--post"],
                    cwd=sub, capture_output=True, encoding="utf-8", errors="replace", timeout=25)
                self.assertEqual(result.returncode, expected_code, result.stdout + result.stderr)
                if error:
                    self.assertIn(error, result.stderr)

            resume(1, "Missing reviewed subtitles for this timeline")
            self.assertFalse((media / "sent").exists())
            self.assertFalse(list(media.glob("*.cut.srt")))
            (media / "review/talk.en.bilingual.cut.srt").write_text("reviewed cut", encoding="utf-8")
            resume(0)
            self.assertTrue((media / "sent").is_file())
            (media / "simulate_failure").touch()
            resume(2, "Brief failed.")
            self.assertEqual(video.read_bytes(), b"video")
            for name in ("talk.en.cleaned.cut.srt", "talk.zh-Hans.cut.srt"):
                self.assertEqual((media / name).read_bytes(), b"shifted track")
