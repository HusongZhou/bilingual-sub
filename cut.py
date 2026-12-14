"""Remove segments from a video, cutting exactly where you asked (smart cut).

    python cut.py VIDEO --remove "1:20-1:45, 12:03-12:30.5" [-o OUT] [--srt SRT ...]

Times are SS, MM:SS or HH:MM:SS(.ms). The output is <video>_cut.<ext> by default.

Smart cut: a stream copy can only resume on a keyframe, so after each removed
range only the few seconds up to the next keyframe are re-encoded; everything
else is copied untouched. Audio is trimmed to the sample and re-encoded as AAC
(fast). With --copy-only nothing is re-encoded and each cut snaps forward to the
next keyframe instead (removes up to one GOP, a few seconds, more than asked).

Subtitle files are shifted to match: by default the reviewed bilingual .srt and
both exported tracks, or any files passed with --srt. Each is written as <name>.cut.srt. If the
input had a subtitle track (a _bilingual.mp4), the first shifted .srt is muxed
back in as a soft subtitle track.
"""
import argparse
import bisect
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

KEY_EPS = 0.01  # a cut this close to a keyframe counts as on it

# Encoders for the re-encoded joins. Quality is set high: these are a few seconds.
# Only codecs without frame reordering, which is what YouTube serves (VP9, AV1):
# every packet is one shown frame, so pieces can be counted and re-timed exactly.
# H.264/HEVC (B-frames, open GOPs) fall back to --copy-only.
ENCODERS = {
    "vp9": ["-c:v", "libvpx-vp9", "-crf", "18", "-b:v", "0", "-row-mt", "1",
            "-deadline", "good", "-cpu-used", "4"],
    "av1": ["-c:v", "libsvtav1", "-crf", "20", "-preset", "6"],
}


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


def run(cmd):
    # SVT_LOG=1: SVT-AV1 prints a banner per encode unless told errors only.
    subprocess.run(cmd, check=True, env={**os.environ, "SVT_LOG": "1"})


def probe(video):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "format=duration:stream=index,codec_type,codec_name,codec_tag_string,pix_fmt,"
         "time_base,r_frame_rate,bit_rate", "-of", "json", video],
        capture_output=True, text=True, check=True).stdout
    info = json.loads(out)
    duration = float(info["format"]["duration"])
    streams = info["streams"]
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "packet=pts_time,flags", "-of", "csv=p=0", video],
        capture_output=True, text=True, check=True).stdout
    packets = [(float(t), "K" in flags) for t, _, flags in (l.partition(",") for l in out.split())
               if t not in ("", "N/A")]
    frames = sorted(t for t, _ in packets)
    keys = sorted(t for t, k in packets if k)
    return duration, keys or [0.0], frames, streams


def kept_ranges(remove, duration):
    """[(start, end)] of the source to keep, exactly complementing `remove`."""
    pieces, cursor = [], 0.0
    for s, e in remove + [(duration, duration)]:
        if s > cursor + 0.05:
            pieces.append((cursor, min(s, duration)))
        cursor = max(cursor, e)
    return pieces


def snap_to_keyframes(pieces, keys, duration):
    """--copy-only: move each piece's start forward to the next keyframe."""
    out = []
    for s, e in pieces:
        i = bisect.bisect_left(keys, s - KEY_EPS)
        k = keys[i] if i < len(keys) else duration
        if e - k > 0.05:
            out.append((k, e))
    return out


def plan_segments(pieces, keys):
    """Split kept pieces into ('enc', a, b) joins and ('copy', a, b) runs."""
    segs = []
    for s, e in pieces:
        i = bisect.bisect_left(keys, s - KEY_EPS)
        k = keys[i] if i < len(keys) else e
        if k - s <= KEY_EPS:          # already on a keyframe
            segs.append(("copy", s, e))
        elif k >= e - KEY_EPS:        # no keyframe inside: re-encode it all
            segs.append(("enc", s, e))
        else:
            segs.append(("enc", s, k))
            segs.append(("copy", k, e))
    return segs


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
        # A cue can straddle a cut: keep the part inside each kept piece, unless
        # the cut leaves only a sliver of it.
        for (ps, pe), off in zip(pieces, offsets):
            na, nb = max(a, ps), min(b, pe)
            if nb > na and (nb - na >= 0.2 or (na, nb) == (a, b)):
                out.append((na + off, nb + off, lines[idx + 1:]))
    with open(out_path, "w", encoding="utf-8") as f:
        for n, (a, b, text) in enumerate(out, 1):
            f.write(f"{n}\n{srt_time(a)} --> {srt_time(b)}\n" + "\n".join(text) + "\n\n")
    return len(out)


def default_srts(video):
    base = re.sub(r"_(bilingual|burned|edited)$", "", os.path.splitext(video)[0])
    folder, title = os.path.split(base)
    review = os.path.join(folder, "review", title + ".en.bilingual.srt")
    candidates = (review, base + ".en.bilingual.srt", base + ".en-orig.bilingual.srt")
    bilingual = next((p for p in candidates if os.path.isfile(p)), None)
    uploads = [p for p in (base + ".en.cleaned.srt", base + ".zh-Hans.srt") if os.path.isfile(p)]
    return ([bilingual] if bilingual else []) + uploads


def copy_only(video, pieces, duration, out):
    """Old behaviour: one stream-copy pass over all streams via the concat demuxer."""
    fd, listfile = tempfile.mkstemp(suffix=".txt")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("ffconcat version 1.0\n")
        quoted = video.replace("\\", "/").replace("'", "'\\''")
        for s, e in pieces:
            f.write(f"file '{quoted}'\ninpoint {s:.6f}\n")
            if e < duration:
                f.write(f"outpoint {e:.6f}\n")
    try:
        run(["ffmpeg", "-v", "error", "-stats", "-y", "-f", "concat", "-safe", "0",
             "-i", listfile, "-map", "0", "-c", "copy", "-movflags", "+faststart", out])
    finally:
        os.remove(listfile)


def frame_count(frames, a, b):
    """Number of source frames whose pts falls in [a, b)."""
    return bisect.bisect_left(frames, b - 1e-4) - bisect.bisect_left(frames, a - 1e-4)


def frame_spans(pieces, frames, fps_num, fps_den):
    """For each kept piece, the time span its frames occupy: from the first
    frame's pts, one frame duration per frame (constant frame rate)."""
    spans = []
    for s, e in pieces:
        i0 = bisect.bisect_left(frames, s - 1e-4)
        n = frame_count(frames, s, e)
        start = frames[i0] if i0 < len(frames) else s
        spans.append((start, start + n * fps_den / fps_num))
    return spans


def smart_cut(video, pieces, keys, frames, streams, out, sub_file):
    v = next(s for s in streams if s["codec_type"] == "video")
    codec = v["codec_name"]
    enc = ENCODERS[codec]
    timescale = v["time_base"].split("/")[1]
    fps_num, fps_den = (int(x) for x in v["r_frame_rate"].split("/"))
    audio = next((s for s in streams if s["codec_type"] == "audio"), None)
    quoted = video.replace("\\", "/").replace("'", "'\\''")

    tmp = tempfile.mkdtemp(prefix="cut_", dir=os.path.dirname(out))
    try:
        files = []
        for n, (kind, a, b) in enumerate(plan_segments(pieces, keys)):
            seg = os.path.join(tmp, f"{n:03d}.mp4")
            if kind == "copy":
                # The concat demuxer's inpoint/outpoint copy exactly from the keyframe
                # at `a` (input -ss on a stream copy drops packets by dts and can lose
                # the keyframe itself).
                lst = os.path.join(tmp, f"{n:03d}.txt")
                with open(lst, "w", encoding="utf-8") as f:
                    f.write(f"ffconcat version 1.0\nfile '{quoted}'\ninpoint {a:.6f}\n")
                    if b < frames[-1]:
                        f.write(f"outpoint {b:.6f}\n")
                cmd = ["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", lst,
                       "-map", "0:v:0", "-c", "copy"]
            else:
                # Decode-accurate seek, then cut by frame count (-t can add or drop
                # a frame at the edge).
                print(f"  re-encoding {fmt(a)} -> {fmt(b)} ({b - a:.1f}s, {codec})")
                cmd = ["ffmpeg", "-v", "error", "-y", "-ss", f"{a:.6f}", "-i", video,
                       "-frames:v", str(frame_count(frames, a, b)), "-map", "0:v:0", *enc,
                       "-pix_fmt", v.get("pix_fmt") or "yuv420p"]
            run(cmd + ["-video_track_timescale", timescale, seg])
            files.append(seg)

        listfile = os.path.join(tmp, "list.txt")
        with open(listfile, "w", encoding="utf-8") as f:
            f.writelines(f"file '{os.path.basename(p)}'\n" for p in files)
        vfile = os.path.join(tmp, "video.mp4")
        run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", listfile,
             "-c", "copy", vfile])

        # Pieces carry their own start offsets, which the concat adds up into a
        # frame or so of drift per join. The source is constant frame rate and
        # every packet is a frame, so re-time frame N at exactly N / fps.
        retime = f"setts=ts=round(N*{fps_den}/({fps_num}*TB)):duration=round({fps_den}/({fps_num}*TB))"
        inputs, maps = ["-i", vfile], ["-map", "0:v"]
        codecs = ["-c:v", "copy", "-bsf:v", retime]
        if audio:
            # Trim audio to the frames each piece actually holds, so sound and
            # picture line up exactly at every join instead of drifting by the
            # fraction of a frame each cut point falls inside.
            spans = frame_spans(pieces, frames, fps_num, fps_den)
            parts = [f"[0:a:0]atrim={s:.6f}:{e:.6f},asetpts=PTS-STARTPTS[a{i}]"
                     for i, (s, e) in enumerate(spans)]
            graph = ";".join(parts) + ";" + "".join(f"[a{i}]" for i in range(len(pieces))) \
                + f"concat=n={len(pieces)}:v=0:a=1[a]"
            afile = os.path.join(tmp, "audio.m4a")
            rate = max(int(audio.get("bit_rate") or 0), 128000)
            run(["ffmpeg", "-v", "error", "-y", "-i", video, "-filter_complex", graph,
                 "-map", "[a]", "-c:a", "aac", "-b:a", str(rate), afile])
            inputs += ["-i", afile]
            maps += ["-map", "1:a"]
            codecs += ["-c:a", "copy"]
        if sub_file:
            inputs += ["-i", sub_file]
            maps += ["-map", f"{len(maps) // 2}:s"]
            codecs += ["-c:s", "mov_text", "-metadata:s:s:0", "language=chi"]
        run(["ffmpeg", "-v", "error", "-y", *inputs, *maps, *codecs,
             "-movflags", "+faststart", out])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("video")
    p.add_argument("--remove", required=True, help='e.g. "1:20-1:45, 12:03-12:30"')
    p.add_argument("-o", "--output")
    p.add_argument("--srt", action="append", help="subtitle file to shift (repeatable)")
    p.add_argument("--no-srt", action="store_true", help="don't shift any subtitle file")
    p.add_argument("--copy-only", action="store_true",
                   help="never re-encode; cuts snap forward to keyframes")
    p.add_argument("--dry-run", action="store_true",
                   help="show actual kept ranges after keyframe adjustment without writing any files")
    args = p.parse_args()

    video = os.path.abspath(args.video)
    try:
        remove = parse_ranges(args.remove)
    except ValueError as e:
        sys.exit(f"--remove: {e}")
    duration, keys, frames, streams = probe(video)
    remove = [(s, min(e, duration)) for s, e in remove if s < duration]
    if not remove:
        sys.exit("Nothing to remove: every range is past the end of the video.")
    pieces = kept_ranges(remove, duration)

    vcodec = next((s["codec_name"] for s in streams if s["codec_type"] == "video"), None)
    copy = args.copy_only
    if not copy and vcodec not in ENCODERS:
        print(f"warning: no smart-cut encoder for {vcodec}; falling back to --copy-only")
        copy = True
    if copy:
        snapped = snap_to_keyframes(pieces, keys, duration)
        if snapped != pieces:
            print("warning: kept ranges shifted to keyframes; check for extra removed content")
        pieces = snapped
    if not pieces:
        sys.exit("That would remove the whole video.")

    root, ext = os.path.splitext(video)
    out = args.output or f"{root}_cut{ext}"

    print("Keeping:")
    for s, e in pieces:
        print(f"  {fmt(s)} -> {fmt(e)}")
    if args.dry_run:
        return

    srts = [] if args.no_srt else (args.srt or default_srts(video))
    shifted = []
    for srt in srts:
        srt_out = os.path.splitext(srt)[0] + ".cut.srt"
        n = shift_srt(srt, pieces, srt_out)
        shifted.append((srt_out, n))

    if copy:
        copy_only(video, pieces, duration, out)
    else:
        had_subs = any(s["codec_type"] == "subtitle" for s in streams)
        if had_subs and not shifted:
            print("warning: the input's subtitle track is dropped (no .srt found to shift)")
        smart_cut(video, pieces, keys, frames, streams, out, shifted[0][0] if had_subs and shifted else None)

    kept = sum(e - s for s, e in pieces)
    size = lambda f: os.path.getsize(f) / 1024 ** 2
    print(f"Done: {out}")
    print(f"  {fmt(duration)} -> {fmt(kept)}, {size(video):.0f} MB -> {size(out):.0f} MB")
    for srt_out, n in shifted:
        print(f"Subtitles: {srt_out} ({n} cues)")


if __name__ == "__main__":
    main()
