"""Check the repository boundary without reading any local production files."""
from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless((ROOT / ".git").exists() and shutil.which("git"), "Requires a Git checkout")
class RepoPolicyTest(unittest.TestCase):
    def test_private_paths_stay_ignored(self):
        paths = {
            ".cache/episode/source.tsv", ".cache/episode/投稿包.md", ".cache/episode/章节.txt",
            ".cache/episode/layout/01-cover.jpg", ".cache/episode/final-covers/cover.png",
            ".cache/retry.py", "review/script.srt", "bili/投稿包.md", "video.mp4", "cover.jpg",
            "source.tsv", "章节.txt", "投稿包.md", ".env", ".env.local", ".output-dir", "credentials.key",
        }
        ignored = subprocess.check_output(
            ["git", "check-ignore", "--no-index", "-z", "--stdin"], cwd=ROOT,
            input=("\0".join(paths | {".env.example"}) + "\0").encode("utf-8"))
        self.assertEqual(set(ignored.decode("utf-8").strip("\0").split("\0")), paths)

    def test_index_contains_only_publishable_files(self):
        # Also catches forced additions and files tracked before an ignore rule was added.
        forbidden = subprocess.check_output(
            ["git", "ls-files", "--cached", "--ignored", "--exclude-per-directory=.gitignore", "-z"],
            cwd=ROOT)
        self.assertEqual(forbidden.count(b"\0"), 0,
                         "The Git index contains files excluded by the project .gitignore")
