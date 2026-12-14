# bilingual-sub

[中文](README.md) | **English**

Give it a YouTube URL to get the original MP4 and separate English and Simplified Chinese SRTs. The reviewed bilingual copy can also be burned into a second MP4.

## What it looks like

Each subtitle shows the English line with the Chinese translation beneath it:

```
i worked my ass off
我拼了老命
```

## Features

- **One command, end to end** — download video and thumbnail → translate → verify audio → export two SRTs
- **LLM translation**: DeepSeek, Claude, or any OpenAI-compatible model (Qwen, Kimi, local Ollama, ...). Lines are sent 40 at a time so the model sees the surrounding dialogue and handles slang, idioms and jokes naturally. Use `--context` to tell the model what the video is about
- **Machine translation too**: Google (no key), DeepL, Microsoft, Yandex
- **Handles auto-generated captions**: prefers the original-language ASR track `en-orig` over YouTube's machine-translated `en`. Auto captions roll (cues overlap and sentences are chopped up); punctuated ones are regrouped into sentence cues before translation, unpunctuated older ones just get the overlaps trimmed. Lines the model skips are re-translated automatically
- **One MP4 and two separate SRTs** by default. Use `--burn` to generate an additional hard-subtitled copy.
- **Audio check**: local speech recognition compares opening and middle samples with the English captions. A detected mismatch triggers one retry with the original English audio.

## Requirements

- [yt-dlp](https://github.com/yt-dlp/yt-dlp)
- [FFmpeg](https://ffmpeg.org/) with ffprobe and the `whisper` filter. The first URL run caches a 78 MB model. Burning requires the `subtitles` filter.
- Python 3.9+
- bash (Git Bash on Windows)

```bash
pip install -r requirements.txt
```

## API keys

```bash
cp .env.example .env
```

Then fill in the keys for the engines you use (only those). `.env` is git-ignored and never committed.

Lookup order: `--api-key` on the command line > environment variables > `.env`.

## Usage

```bash
./bilingual_sub.sh "https://www.youtube.com/watch?v=xxxx" --engine deepseek
```

Output goes to a folder named after the video title. To set a local default, put an absolute Bash path on the first line of an untracked `.output-dir` file next to the script. Otherwise the root defaults to two levels above the script. An explicit `--out-dir` takes precedence.

```
<out-dir>/<video title>/
├── <title>.mp4                  original video
├── <title>.jpg                  video thumbnail
├── <title>.en.srt / .en-orig.srt  English subtitles (re-downloaded by yt-dlp on every run)
├── <title>.en-orig.reseg.srt    English regrouped into sentences (when auto captions were regrouped)
├── <title>.zh-Hans.srt         Simplified Chinese subtitles
├── <title>.en.cleaned.srt      English-only subtitles
├── review/<title>.en.bilingual.srt  working copy for subtitle review
└── <title>_burned.mp4           subtitles burned into the frame (with --burn)
```

### Options

| Option | Description |
|---|---|
| `--engine` | `google` (default) \| `deepl` \| `microsoft` \| `yandex` \| `claude` \| `deepseek` \| `openai` |
| `--model` | Model name. Defaults: `deepseek-flash` for deepseek, `claude-opus-5-5` for claude |
| `--context "..."` | What the video is about, so the LLM gets names and references right |
| `--out-dir DIR` | Output root folder |
| `--reseg auto\|on\|off` | Auto-caption tidying: `auto` (default) regroups punctuated rolling captions and leaves human subtitles alone; `on` always regroups; `off` only trims overlaps |
| `--burn` | Burn subtitles into the frame, saved as `_burned.mp4`. Both lines sit on one near-opaque black box (Microsoft YaHei), so they stay readable over on-screen text such as conference lower-thirds; the style is `SUB_STYLE` in the script. Uses the NVIDIA GPU encoder when available, otherwise the CPU (slower) |
| `--api-key KEY` | Use this key for this run, overriding `.env` |

### Examples

```bash
# DeepSeek, with some context about the video
./bilingual_sub.sh "URL" --engine deepseek --context "Ted Lasso S2 character analysis"

# Claude
./bilingual_sub.sh "URL" --engine claude

# Another OpenAI-compatible API (set OPENAI_BASE_URL / OPENAI_MODEL in .env)
./bilingual_sub.sh "URL" --engine openai

# Re-export the reviewed subtitles locally, optionally with --burn
./bilingual_sub.sh --resume "<title>.mp4" --burn
```

### Translate a single .srt file

```bash
python translate_srt.py input.en.srt --engine deepseek            # --reseg auto by default
python translate_srt.py input.en.srt --engine deepseek --reseg off

# Check a subtitle file only (overlaps, empty cues, cross-sentence cues, length; missing Chinese for bilingual files)
python autocaps.py input.en.bilingual.srt --check --bilingual
```

### Cut out segments (smart cut)

```bash
python cut.py "<title>.mp4" --remove "0:20-1:00, 10:00-12:30" --dry-run
# Check the actual kept ranges before cutting
python cut.py "<title>.mp4" --remove "0:20-1:00, 10:00-12:30"
./bilingual_sub.sh --resume "<title>_cut.mp4" --cut --post
```

Writes `_cut.mp4`, cut exactly at the times you give. A stream copy can only resume on a keyframe, so after each removed range only the few seconds up to the next keyframe are re-encoded; everything else is copied at the original quality and bitrate. Audio is trimmed on frame boundaries and re-encoded as AAC, so sound and picture stay in sync at every join. The bilingual subtitles next to the video are shifted into `.en.bilingual.cut.srt`; if the input has a soft subtitle track (`_bilingual.mp4`), the shifted subtitles are muxed back in.

Smart cut supports VP9 and AV1. H.264 and HEVC fall back to `--copy-only`, which can discard extra footage up to the next keyframe. Preview the kept ranges with `--dry-run` without writing any files.

`--resume` verifies audio and exports the reviewed copy locally without downloading media or translating again. It stops if the model or matching subtitles are missing or the audio check fails. Add `--cut` to pair the edited video with `.en.bilingual.cut.srt` and export `.zh-Hans.cut.srt` and `.en.cleaned.cut.srt`. Optional `--burn` creates `_cut_burned.mp4`. Optional `--post` refreshes the Bilibili brief on the same timeline.

### Tests

```bash
python -m unittest discover tests
```

## Notes

- The video needs English subtitles (manual or auto-generated)
- A failed subtitle track (e.g. HTTP 429 rate limiting) no longer aborts the run: the other tracks and the video still download. If no English track came through at all, the script falls back to youtube-transcript-api (`uv tool install youtube-transcript-api`) and the `Subs:` line says `via youtube-transcript-api`. `--test-subs-fallback` skips yt-dlp's subtitles on purpose to exercise that path
- Re-running reuses the bilingual working copy. To translate again without losing manual changes, save to another path with `translate_srt.py -o`
- To fix subtitles by hand, edit `.en.bilingual.srt`, not `.en.srt`: yt-dlp re-downloads the English subtitles on every run
- Downloads prefer tracks marked as original, then sort by language, resolution and bitrate (`-S lang,res,tbr`)
- Videos may be VP9 or AV1; the built-in Windows player may need the matching extension, while VLC and PotPlayer play them directly
- For personal study only. Respect YouTube's Terms of Service and the video's copyright

## License

[MIT](LICENSE). The license covers the code in this repository only, not any video content you download with it.
