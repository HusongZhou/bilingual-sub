# bilingual-sub

[中文](README.md) | **English**

Give it a YouTube URL: it downloads the video and its English subtitles, translates them into Chinese, and embeds **stacked English/Chinese subtitles** into the video. Built for learning English from videos.

## What it looks like

Each subtitle shows the English line with the Chinese translation beneath it:

```
i worked my ass off
我拼了老命
```

## Features

- **One command, end to end**: download video and thumbnail → translate → embed subtitles
- **LLM translation**: DeepSeek, Claude, or any OpenAI-compatible model (Qwen, Kimi, local Ollama, ...). Lines are sent 40 at a time so the model sees the surrounding dialogue and handles slang, idioms and jokes naturally. Use `--context` to tell the model what the video is about
- **Machine translation too**: Google (no key), DeepL, Microsoft, Yandex
- **Handles auto-generated captions**: prefers the original-language ASR track `en-orig` over YouTube's machine-translated `en`. Auto captions roll (cues overlap and sentences are chopped up); punctuated ones are regrouped into sentence cues before translation, unpunctuated older ones just get the overlaps trimmed. Lines the model skips are re-translated automatically
- **Two ways to embed**: a soft subtitle track by default (toggle it in your player), or `--burn` to render it permanently into the frame

## Requirements

- [yt-dlp](https://github.com/yt-dlp/yt-dlp)
- [ffmpeg](https://ffmpeg.org/) (Windows: `winget install ffmpeg`)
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

Output goes to a folder named after the video title, two levels above the script (change it with `--out-dir`):

```
<out-dir>/<video title>/
├── <title>.mp4                  original video
├── <title>.jpg                  video thumbnail
├── <title>.en.srt / .en-orig.srt  English subtitles (re-downloaded by yt-dlp on every run)
├── <title>.en-orig.reseg.srt    English regrouped into sentences (when auto captions were regrouped)
├── <title>.en.bilingual.srt     bilingual subtitles (usable as an external sub file)
├── <title>_bilingual.mp4        soft-subtitle version (default)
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

# Burn subtitles into the frame
./bilingual_sub.sh "URL" --engine deepseek --burn
```

### Translate a single .srt file

```bash
python translate_srt.py input.en.srt --engine deepseek            # --reseg auto by default
python translate_srt.py input.en.srt --engine deepseek --reseg off

# Check a subtitle file only (overlaps, empty cues, cross-sentence cues, length; missing Chinese for bilingual files)
python autocaps.py input.en.bilingual.srt --check
```

### Cut out segments (smart cut)

```bash
python cut.py "<title>_bilingual.mp4" --remove "0:20-1:00, 10:00-12:30"
```

Writes `_cut.mp4`, cut exactly at the times you give. A stream copy can only resume on a keyframe, so after each removed range only the few seconds up to the next keyframe are re-encoded; everything else is copied at the original quality and bitrate. Audio is trimmed on frame boundaries and re-encoded as AAC, so sound and picture stay in sync at every join. The bilingual subtitles next to the video are shifted into `.en.bilingual.cut.srt`; if the input has a soft subtitle track (`_bilingual.mp4`), the shifted subtitles are muxed back in.

Smart cut supports VP9 and AV1 (what YouTube serves). H.264 / HEVC (B-frames, open GOPs) fall back to `--copy-only`: nothing is re-encoded and each removed range takes 1–5 extra seconds with it; the kept ranges are printed.

### Tests

```bash
python -m unittest discover tests
```

## Notes

- The video needs English subtitles (manual or auto-generated)
- Re-running on the same video (e.g. soft version first, then `--burn`) reuses the existing `.en.bilingual.srt` instead of translating (or regrouping) again; delete it to redo
- To fix subtitles by hand, edit `.en.bilingual.srt`, not `.en.srt`: yt-dlp re-downloads the English subtitles on every run
- Downloads pick the highest resolution, then the highest bitrate (`-S res,tbr`). That's usually VP9 at about 3× the bitrate (and file size) of the AV1 stream yt-dlp picks by default
- Videos may be VP9 or AV1; the built-in Windows player may need the matching extension, while VLC and PotPlayer play them directly
- For personal study only. Respect YouTube's Terms of Service and the video's copyright

## License

[MIT](LICENSE). The license covers the code in this repository only, not any video content you download with it.
