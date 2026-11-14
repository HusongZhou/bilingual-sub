"""Remove segments from a video without re-encoding (ffmpeg stream copy).

    python cut.py VIDEO --remove "1:20-1:45, 12:03-12:30.5" [-o OUT] [--srt SRT ...]

Times are SS, MM:SS or HH:MM:SS(.ms). The output is <video>_cut.<ext> by default.

Stream copy can only start a piece on a keyframe, so each kept piece starts at
the first keyframe at or after the end of the removed range: everything you asked
to remove is gone, plus up to one GOP (a few seconds on YouTube videos) after it.
The real cut points are printed.

Subtitle files are shifted to match: by default the bilingual .srt next to the
video, or any files passed with --srt. Each is written as <name>.cut.srt.
"""
import argparse
import bisect
import json
import os
import re
import subprocess
import sys
import tempfile


def parse_time(s):
    s = s.strip()
    if not re.fullmatch(r"\d+(:\d+){0,2}(\.\d+)?", s):
        raise ValueError(f"bad time: {s!r}")
    secs = 0.0
    for part in s.split(":"):
        secs = secs * 60 + float(part)
    return secs


def parse_ranges(text):
    ranges = []
    for chunk in text.split(","):
        if not chunk.strip():
            continue
        a, sep, b = chunk.partition("-")
        if not sep:
            raise ValueError(f"range needs START-END: {chunk.strip()!r}")
        start, end = parse_time(a), parse_time(b)
        if end <= start:
            raise ValueError(f"range ends before it starts: {chunk.strip()!r}")
        ranges.append((start, end))
    ranges.sort()
    merged = []
    for s, e in ranges:
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    return merged


def fmt(t):
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:06.3f}" if h else f"{int(m)}:{s:06.3f}"


def probe(video):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", video],
        capture_output=True, text=True, check=True).stdout
    duration = float(json.loads(out)["format"]["duration"])
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "packet=pts_time,flags", "-of", "csv=p=0", video],
        capture_output=True, text=True, check=True).stdout
    keys = sorted(float(t) for t, _, flags in (l.partition(",") for l in out.split())
                  if "K" in flags and t not in ("", "N/A"))
    return duration, keys or [0.0]


def kept_pieces(remove, duration, keys):
    """[(start, end)] of the source to keep; starts snapped forward to keyframes."""
    pieces = []
    cursor = 0.0
    for s, e in remove + [(duration, duration)]:
        if s > cursor + 0.05:
            pieces.append((cursor, min(s, duration)))
        i = bisect.bisect_left(keys, e - 1e-3)
        cursor = keys[i] if i < len(keys) else duration
    return pieces


def shift_srt(path, pieces, out_path):
    with open(path, encoding="utf-8-sig") as f:
        blocks = re.split(r"\n\s*\n", f.read().replace("\r\n", "\n").strip())
    ts = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")
    offsets, total = [], 0.0
    for s, e in pieces:
        offsets.append(total - s)
        total += e - s

    def srt_time(t):
        ms = round(t * 1000)
        h, ms = divmod(ms, 3600000)
        m, ms = divmod(ms, 60000)
        sec, ms = divmod(ms, 1000)
        return f"{h:02d}:{m:02d}:{sec:02d},{ms:03d}"

    out = []
    for block in blocks:
        lines = block.split("\n")
        idx = next((i for i, l in enumerate(lines) if ts.search(l)), None)
        if idx is None:
            continue
        g = [int(x) for x in ts.search(lines[idx]).groups()]
        a = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
        b = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
        # A cue can straddle a cut: keep the part inside each kept piece.
        for (ps, pe), off in zip(pieces, offsets):
            na, nb = max(a, ps), min(b, pe)
            if nb - na >= 0.2:
                out.append((na + off, nb + off, lines[idx + 1:]))
    with open(out_path, "w", encoding="utf-8") as f:
        for n, (a, b, text) in enumerate(out, 1):
            f.write(f"{n}\n{srt_time(a)} --> {srt_time(b)}\n" + "\n".join(text) + "\n\n")
    return len(out)


def default_srts(video):
    base = re.sub(r"_(bilingual|burned|edited)$", "", os.path.splitext(video)[0])
    return [p for p in (base + ".en.bilingual.srt", base + ".en-orig.bilingual.srt")
            if os.path.isfile(p)][:1]


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("video")
    p.add_argument("--remove", required=True, help='e.g. "1:20-1:45, 12:03-12:30"')
    p.add_argument("-o", "--output")
    p.add_argument("--srt", action="append", help="subtitle file to shift (repeatable)")
    p.add_argument("--no-srt", action="store_true", help="don't shift any subtitle file")
    args = p.parse_args()

    video = os.path.abspath(args.video)
    try:
        remove = parse_ranges(args.remove)
    except ValueError as e:
        sys.exit(f"--remove: {e}")
    duration, keys = probe(video)
    remove = [(s, min(e, duration)) for s, e in remove if s < duration]
    if not remove:
        sys.exit("Nothing to remove: every range is past the end of the video.")
    pieces = kept_pieces(remove, duration, keys)
    if not pieces:
        sys.exit("That would remove the whole video.")

    root, ext = os.path.splitext(video)
    out = args.output or f"{root}_cut{ext}"

    print("Keeping:")
    for s, e in pieces:
        print(f"  {fmt(s)} -> {fmt(e)}")

    # One ffmpeg run: the concat demuxer reads the same file once per kept piece.
    fd, listfile = tempfile.mkstemp(suffix=".txt")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("ffconcat version 1.0\n")
        quoted = video.replace("\\", "/").replace("'", "'\\''")
        for s, e in pieces:
            f.write(f"file '{quoted}'\ninpoint {s:.6f}\n")
            if e < duration:
                f.write(f"outpoint {e:.6f}\n")
    try:
        subprocess.run(
            ["ffmpeg", "-v", "error", "-stats", "-y", "-f", "concat", "-safe", "0",
             "-i", listfile, "-map", "0", "-c", "copy", "-movflags", "+faststart", out],
            check=True)
    finally:
        os.remove(listfile)

    kept = sum(e - s for s, e in pieces)
    size = lambda f: os.path.getsize(f) / 1024 ** 2
    print(f"Done: {out}")
    print(f"  {fmt(duration)} -> {fmt(kept)}, {size(video):.0f} MB -> {size(out):.0f} MB")

    srts = [] if args.no_srt else (args.srt or default_srts(video))
    for srt in srts:
        srt_out = os.path.splitext(srt)[0] + ".cut.srt"
        n = shift_srt(srt, pieces, srt_out)
        print(f"Subtitles: {srt_out} ({n} cues)")


if __name__ == "__main__":
    main()
