"""Contact sheets of a video for visual review: one frame every N seconds, each tile
labelled with its timestamp, 5x4 tiles per sheet.

    python sheets.py VIDEO [-o OUTDIR] [--every 5] [--cols 5] [--rows 4] [--width 384]
    python sheets.py VIDEO --start 2:55 --end 3:15 --every 1 -o OUTDIR   zoom into a window

OUTDIR defaults to <video folder>/review/frames. Writes sheet_000.jpg, sheet_001.jpg, ...
and index.txt (which time range each sheet covers). A tile labelled 03:05 shows the
frame at about that second (+- half the interval).
"""
import argparse
import glob
import os
import shutil
import subprocess
import sys
import tempfile

from PIL import Image, ImageDraw, ImageFont

FONTS = ["C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/arial.ttf",
         "/System/Library/Fonts/Helvetica.ttc", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]


def mmss(t):
    t = int(round(t))
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02}:{s:02}" if h else f"{m:02}:{s:02}"


def parse_time(s):
    secs = 0.0
    for part in str(s).split(":"):
        secs = secs * 60 + float(part)
    return secs


def font(size):
    for f in FONTS:
        if os.path.isfile(f):
            return ImageFont.truetype(f, size)
    return ImageFont.load_default()


def extract(video, every, width, tmp, start=0.0, end=None):
    window = (["-ss", str(start)] if start else []) + (["-t", str(end - start)] if end else [])
    cmd = ["ffmpeg", "-v", "error", "-hwaccel", "auto", *window, "-i", video,
           "-vf", f"fps=1/{every},scale={width}:-2", "-q:v", "4", os.path.join(tmp, "f%05d.jpg")]
    if subprocess.run(cmd).returncode != 0:  # some hwaccel setups fail; retry on CPU
        for f in glob.glob(os.path.join(tmp, "*.jpg")):
            os.remove(f)
        cmd.remove("-hwaccel"); cmd.remove("auto")
        subprocess.run(cmd, check=True)
    return sorted(glob.glob(os.path.join(tmp, "f*.jpg")))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("video")
    ap.add_argument("-o", "--out")
    ap.add_argument("--every", type=float, default=5.0, help="seconds between frames")
    ap.add_argument("--cols", type=int, default=5)
    ap.add_argument("--rows", type=int, default=4)
    ap.add_argument("--width", type=int, default=384, help="tile width in pixels")
    ap.add_argument("--start", default="0", help="SS, MM:SS or H:MM:SS")
    ap.add_argument("--end", help="SS, MM:SS or H:MM:SS")
    a = ap.parse_args()
    start = parse_time(a.start)
    end = parse_time(a.end) if a.end else None

    out = a.out or os.path.join(os.path.dirname(os.path.abspath(a.video)), "review", "frames")
    os.makedirs(out, exist_ok=True)
    for old in glob.glob(os.path.join(out, "sheet_*.jpg")):
        os.remove(old)

    tmp = tempfile.mkdtemp(prefix="sheets_")
    try:
        frames = extract(a.video, a.every, a.width, tmp, start, end)
        if not frames:
            sys.exit("no frames extracted")
        per = a.cols * a.rows
        f_label = font(max(14, a.width // 12))
        index = []
        for s in range(0, len(frames), per):
            batch = frames[s:s + per]
            first = Image.open(batch[0])
            tw, th = first.size
            sheet = Image.new("RGB", (tw * a.cols, th * a.rows), (0, 0, 0))
            draw = ImageDraw.Draw(sheet)
            for i, path in enumerate(batch):
                x, y = (i % a.cols) * tw, (i // a.cols) * th
                sheet.paste(Image.open(path).convert("RGB").resize((tw, th)), (x, y))
                label = mmss(start + (s + i) * a.every)
                box = draw.textbbox((0, 0), label, font=f_label)
                draw.rectangle([x, y, x + box[2] + 12, y + box[3] + 8], fill=(0, 0, 0))
                draw.text((x + 6, y + 3), label, font=f_label, fill=(255, 230, 0))
            name = f"sheet_{s // per:03}.jpg"
            sheet.save(os.path.join(out, name), quality=85)
            index.append(f"{name}: {mmss(start + s * a.every)} - {mmss(start + (s + len(batch) - 1) * a.every)}"
                         f" ({len(batch)} frames, every {a.every:g}s, left to right, top to bottom)")
        with open(os.path.join(out, "index.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(index) + "\n")
        print(f"{len(frames)} frames -> {len(index)} sheets in {out}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
