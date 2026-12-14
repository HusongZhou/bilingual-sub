"""Verify a finished video against its English captions before publishing the file."""

import argparse
from difflib import SequenceMatcher
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.request import urlopen

import pysrt


MODEL_NAME = "ggml-tiny.bin"
MODEL_URL = (
    "https://huggingface.co/ggerganov/whisper.cpp/resolve/"
    "fb5ed9369c26eaf08392504d8446da431e0fffb9/" + MODEL_NAME
)
MODEL_SHA256 = "be07e048e1e599ad46341c8d2a135645097a538221678b7acdd1b1919c6e1b21"
ORIGINAL_ENGLISH = r"ba[language^=en][format_note~='(?i)\boriginal\b']"
COMMON = set("a an and are as at be but by can do for from had has have he i in is it "
             "its of on or so that the their them there they this to was we were what "
             "when which who will with would you your".split())


def ensure_model(allow_download=True):
    cache = Path(os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_CACHE_HOME")
                 or Path.home() / ".cache") / "video-production"
    model = cache / MODEL_NAME
    if model.is_file():
        return model
    if not allow_download:
        raise RuntimeError(f"Missing cached Whisper model: {model}. Local resume cannot download it.")

    cache.mkdir(parents=True, exist_ok=True)
    print("Audio check: downloading the local Whisper model (78 MB)", flush=True)
    with tempfile.NamedTemporaryFile(dir=cache, suffix=".download", delete=False) as out:
        temporary = Path(out.name)
    try:
        digest = hashlib.sha256()
        with urlopen(MODEL_URL, timeout=45) as stream, temporary.open("wb") as out:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
                out.write(block)
        if digest.hexdigest() != MODEL_SHA256:
            raise RuntimeError("Whisper model checksum mismatch")
        os.replace(temporary, model)
    finally:
        temporary.unlink(missing_ok=True)
    return model


def words(text):
    text = re.sub(r"<[^>]+>|\[[^\]]*\]", " ", text).lower().replace("’", "'")
    return [word for word in re.findall(r"[a-z]+(?:'[a-z]+)?|\d+", text) if word not in COMMON]


def sample_windows(cues, duration):
    """Use two distinct speech-heavy windows near the opening and the midpoint."""
    span = min(15.0, duration / 2)
    middle = duration / 2
    early_limit = max(0.0, min(90.0, middle - span))
    zones = [(0.0, early_limit, min(12.0, early_limit)),
             (middle, min(middle + 45, duration - span), middle)]
    for low, high, anchor in zones:
        starts = {anchor, low, high}
        starts.update(start for start, _, _ in cues if low <= start <= high)
        for start in sorted(starts, key=lambda at: (abs(at - anchor), at)):
            expected = [word for a, b, tokens in cues
                        if a < start + span + 1 and b > start - 1 for word in tokens]
            if len(set(expected)) >= 7:
                yield start, span, expected
                break
        else:
            raise RuntimeError("Cannot locate enough English dialogue in both audio sample regions")


def agreement(expected, heard):
    matcher = SequenceMatcher(None, expected, heard, autojunk=False)
    matched = {word for a, _, size in matcher.get_matching_blocks() for word in expected[a:a + size]}
    return matcher.ratio(), len(matched)


def read_duration(video):
    value = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(video)], text=True, timeout=30)
    return float(value)


def speech_sample(video, start, span, model):
    # Relative names keep Windows drive letters out of FFmpeg's filter syntax.
    with tempfile.NamedTemporaryFile(dir=model.parent, suffix=".txt", delete=False) as out:
        transcript = Path(out.name)
    try:
        subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{span:.3f}",
             "-i", str(video), "-map", "0:a:0", "-vn", "-af",
             f"whisper=model={model.name}:language=auto:queue={span:.3f}:use_gpu=0:"
             f"destination={transcript.name}:format=text",
             "-f", "null", "-"], cwd=model.parent, check=True, timeout=120)
        return transcript.read_text(encoding="utf-8")
    finally:
        transcript.unlink(missing_ok=True)


def verify(video, subtitle, model):
    cues = [(cue.start.ordinal / 1000, cue.end.ordinal / 1000, words(cue.text.split("\n", 1)[0]))
            for cue in pysrt.open(str(subtitle), encoding="utf-8-sig")]
    windows = list(sample_windows(cues, read_duration(video)))
    passed = True
    for location, (start, span, expected) in zip(("opening", "middle"), windows):
        heard = words(speech_sample(video, start, span, model))
        ratio, matched = agreement(expected, heard)
        same = ratio >= 0.45 and matched >= 5
        print(f"Audio check {location} {start:.1f}s: "
              f"{'match' if same else 'mismatch'} ({ratio:.0%}, {matched} matching words)",
              flush=True)
        passed = passed and same
    return passed


def download_original(url, metadata, folder):
    command = [
        "yt-dlp", "--no-update", "--no-playlist", "--no-simulate", "--no-progress",
        "--socket-timeout", "20", "--retries", "1", "-f", ORIGINAL_ENGLISH, "-S", "lang,abr",
        "--print", "before_dl:Recovery audio: %(language)s (%(format_note)s)",
        "--print", "after_move:filepath", "-o", str(folder / "original.%(ext)s"),
    ]
    attempts = [[url]]
    if metadata.is_file():
        attempts.append(["--load-info-json", str(metadata)])
    for attempt in attempts:
        run = subprocess.run(command + attempt, stdout=subprocess.PIPE, text=True,
                             encoding="utf-8", check=False, timeout=240)
        print(run.stdout, end="", flush=True)
        if run.returncode == 0:
            lines = run.stdout.splitlines()
            if lines:
                audio = Path(lines[-1]).resolve()
                if audio.parent == folder and audio.is_file():
                    return audio
    raise RuntimeError("Could not retrieve an English track marked as original")


def replace_audio(video, audio, output):
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(video), "-i", str(audio),
         "-map", "0:v", "-map", "1:a:0", "-map", "0:s?", "-map_metadata", "0",
         "-map_chapters", "0", "-c", "copy", "-metadata:s:a:0", "language=eng", str(output)],
        check=True, timeout=240)
    if abs(read_duration(video) - read_duration(output)) > 0.5:
        raise RuntimeError("The replacement audio changes the video duration")


def deliver(staged, target, source, subtitle, url):
    model = ensure_model(allow_download=bool(url))
    if verify(staged, subtitle, model):
        if staged != target:
            os.replace(staged, target)
        return
    if not url:
        raise RuntimeError("Local audio does not match the subtitles. Check the video and subtitle timeline.")

    print("Audio mismatch: retrieving the English original and checking again", flush=True)
    with tempfile.TemporaryDirectory(dir=staged.parent) as scratch:
        folder = Path(scratch).resolve()
        audio = download_original(url, source.with_suffix(".info.json"), folder)
        repaired = folder / "verified.mp4"
        replace_audio(staged, audio, repaired)
        if not verify(repaired, subtitle, model):
            raise RuntimeError("The recovered audio still does not match the English subtitles")
        # Update the cached source as well, so repeats reuse the verified track.
        if source != target:
            repaired_source = folder / "source.mp4"
            replace_audio(source, audio, repaired_source)
            os.replace(repaired_source, source)
        os.replace(repaired, target)


def read_working_copy(bilingual, require_chinese=True):
    # Close the file before strict parsing so invalid input never leaves it locked on Windows.
    text = Path(bilingual).read_text(encoding="utf-8-sig")
    subtitles = pysrt.from_string(text, error_handling=pysrt.ERROR_RAISE)
    if not subtitles:
        raise ValueError("The subtitle working copy has no cues")
    for cue in subtitles:
        if cue.end <= cue.start:
            raise ValueError(f"Subtitle cue {cue.index} has non-positive duration")
    lines = [cue.text.partition("\n") for cue in subtitles]
    if require_chinese:
        for cue, (english, separator, chinese) in zip(subtitles, lines):
            if not english.strip() or not separator or not chinese.strip():
                raise ValueError(f"Subtitle cue {cue.index} is missing English or Chinese text")
    return subtitles, lines


def write_subtitle_tracks(bilingual, english_output=None, chinese_output=None):
    """Export separate language tracks from the reviewed working copy."""
    subtitles, lines = read_working_copy(bilingual, require_chinese=bool(chinese_output))

    pending = []
    try:
        for output, field in ((english_output, 0), (chinese_output, 2)):
            if output is None:
                continue
            track = pysrt.SubRipFile([
                pysrt.SubRipItem(index=cue.index, start=cue.start, end=cue.end, text=line[field])
                for cue, line in zip(subtitles, lines)
            ])
            with tempfile.NamedTemporaryFile(dir=output.parent, suffix=".srt", delete=False) as tmp:
                temporary = Path(tmp.name)
            pending.append((temporary, output))
            track.save(str(temporary), encoding="utf-8")
        for temporary, output in pending:
            os.replace(temporary, output)
    finally:
        for temporary, _ in pending:
            temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("staged", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("source", type=Path)
    parser.add_argument("subtitle", type=Path)
    parser.add_argument("url", nargs="?", help="omit to verify local edits without downloading anything")
    parser.add_argument("--english-output", type=Path)
    parser.add_argument("--chinese-output", type=Path)
    args = parser.parse_args()
    try:
        # A malformed working copy must not replace a previously approved burn.
        if args.english_output or args.chinese_output:
            read_working_copy(args.subtitle, require_chinese=bool(args.chinese_output))
        deliver(args.staged.resolve(), args.target.resolve(), args.source.resolve(),
                args.subtitle.resolve(), args.url)
        if args.english_output or args.chinese_output:
            write_subtitle_tracks(args.subtitle, args.english_output, args.chinese_output)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, pysrt.Error) as error:
        parser.exit(1, f"Audio check failed: {error}\n")


if __name__ == "__main__":
    main()
