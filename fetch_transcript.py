"""Fallback subtitle fetch via youtube-transcript-api, for when yt-dlp got the
video but no English subtitles (e.g. every subtitle request hit HTTP 429).

    python fetch_transcript.py BASENAME

Reads the video id from BASENAME.info.json, fetches the English track (human
subtitles first, else YouTube's auto-generated ASR) and writes it where
`autocaps.py --pick` looks: BASENAME.en.srt for human subtitles,
BASENAME.en-orig.srt for auto ones. Prints "path<TAB>kind" on success.
Run it with a Python that has youtube-transcript-api installed.
"""
import json
import sys

from youtube_transcript_api import YouTubeTranscriptApi


def ts(sec):
    ms = int(round(sec * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def main():
    base = sys.argv[1]
    with open(base + ".info.json", encoding="utf-8") as f:
        video_id = json.load(f)["id"]

    tracks = [t for t in YouTubeTranscriptApi().list(video_id) if t.language_code.lower().startswith("en")]
    manual = [t for t in tracks if not t.is_generated]
    auto = [t for t in tracks if t.is_generated]
    track = (manual or auto or [None])[0]
    if track is None:
        sys.exit("youtube-transcript-api: no English track for " + video_id)

    kind = "auto" if track.is_generated else "manual"
    out = base + (".en-orig.srt" if track.is_generated else ".en.srt")
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        for i, s in enumerate(track.fetch().snippets, 1):
            f.write(f"{i}\n{ts(s.start)} --> {ts(s.start + s.duration)}\n{s.text.strip()}\n\n")
    sys.stdout.reconfigure(encoding="utf-8")
    print(f"{out}\t{kind}")


if __name__ == "__main__":
    main()
