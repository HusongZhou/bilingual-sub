#!/usr/bin/env bash
# Generic pipeline: give it any YouTube URL and get back a video with
# embedded English/Chinese bilingual subtitles.
#
# Output goes to <out-dir>/<video title>/ ; <out-dir> defaults to the folder
# two levels above this script (tools/bilingual-sub -> E:\Asset Library\youtube).
#
# Usage:
#   ./bilingual_sub.sh <youtube_url> [--engine ENGINE] [--api-key KEY] [--model M] [--base-url URL] [--context "..."] [--out-dir DIR] [--reseg auto|on|off] [--burn] [--post]
#
# --engine: google (default, no key) | deepl | microsoft | yandex | claude | deepseek | openai
# API keys: put them in .env next to this script (copy .env.example), or pass --api-key.
# See translate_srt.py for details.
# --burn permanently renders the subtitles into the video frame instead of
#   attaching them as a selectable soft-subtitle track.
# --reseg: how YouTube auto-captions are tidied before translation (see autocaps.py).
#   auto (default) regroups punctuated rolling captions into sentence cues; human
#   subtitles are never regrouped unless you pass --reseg on.
# --post hands the finished folder to the bilibili-post skill: it only generates
#   bili/brief.md (metadata + hook material), the writing itself is done by the agent.
set -e
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

URL="$1"
shift || true

ENGINE="google"
API_KEY=""
REGION=""
MODEL=""
BASE_URL=""
CONTEXT=""
OUT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
BURN=0
POST=0
RESEG=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --engine) ENGINE="$2"; shift 2 ;;
    --api-key) API_KEY="$2"; shift 2 ;;
    --region) REGION="$2"; shift 2 ;;
    --model) MODEL="$2"; shift 2 ;;
    --base-url) BASE_URL="$2"; shift 2 ;;
    --context) CONTEXT="$2"; shift 2 ;;
    --out-dir) OUT_DIR="$2"; shift 2 ;;
    --reseg) RESEG="$2"; shift 2 ;;
    --burn) BURN=1; shift ;;
    --post) POST=1; shift ;;
    *) echo "Unknown option: $1"; exit 1 ;;
  esac
done

if [[ -z "$URL" ]]; then
  echo "Usage: $0 <youtube_url> [--engine ENGINE] [--api-key KEY] [--model M] [--context \"...\"] [--out-dir DIR] [--reseg auto|on|off] [--burn] [--post]"
  exit 1
fi

# Windows: keys saved with `setx` only reach terminals opened afterwards; read the saved value as a fallback.
for VAR in DEEPSEEK_API_KEY ANTHROPIC_API_KEY OPENAI_API_KEY DEEPL_API_KEY MICROSOFT_TRANSLATOR_KEY YANDEX_API_KEY; do
  if [[ -z "${!VAR}" ]] && command -v powershell.exe >/dev/null; then
    VAL=$(powershell.exe -NoProfile -Command "[Environment]::GetEnvironmentVariable('$VAR','User')" | tr -d '\r\n')
    [[ -n "$VAL" ]] && export "$VAR=$VAL"
  fi
done

if ! command -v ffmpeg >/dev/null && command -v cygpath >/dev/null; then
  FF_DIR=$(ls -d "$(cygpath -u "$LOCALAPPDATA")"/Microsoft/WinGet/Packages/*FFmpeg*/*/bin 2>/dev/null | head -1)
  [[ -z "$FF_DIR" ]] && { echo "ffmpeg not found. Install it: winget install ffmpeg"; exit 1; }
  export PATH="$FF_DIR:$PATH"
fi
command -v ffmpeg >/dev/null || { echo "ffmpeg not found. Install it first."; exit 1; }

export PYTHONIOENCODING=utf-8
LOG=$(mktemp)
trap 'rm -f "$LOG"' EXIT

echo "== Downloading video, thumbnail + English subtitles into $OUT_DIR =="
# -S res,tbr: highest resolution, then highest bitrate. yt-dlp's default ranks AV1
# above VP9, which on YouTube means ~1/3 the bitrate at the same resolution.
# -N 4 fetches HLS fragments in parallel (the top-bitrate stream is often HLS).
yt-dlp --encoding utf-8 -f "bv*+ba/best" -S "res,tbr" -N 4 --merge-output-format mp4 \
  --write-subs --write-auto-subs --sub-langs "en,en-orig,en-US,en-GB" \
  --sub-format srt --convert-subs srt \
  --write-thumbnail --convert-thumbnails jpg \
  --write-info-json \
  --print after_move:filepath \
  -P "$OUT_DIR" -o "%(title)s/%(title)s.%(ext)s" \
  "$URL" > "$LOG"

VIDEO=$(grep -E '\.(mp4|mkv|webm)$' "$LOG" | tail -1)
[[ -n "$VIDEO" ]] && command -v cygpath >/dev/null && VIDEO=$(cygpath -u "$VIDEO")
VIDEO_DIR=$(dirname "$VIDEO")
BASENAME="${VIDEO%.*}"
EN_SRT=""
SUB_KIND=""
# Human subs first, else the original-language ASR (en-orig), never YouTube's auto-translated "en".
if [[ -n "$VIDEO" ]]; then
  IFS=$'\t' read -r EN_SRT SUB_KIND < <(python "$SCRIPT_DIR/autocaps.py" --pick "$BASENAME" | tr -d '\r') || true
  [[ -n "$EN_SRT" ]] && command -v cygpath >/dev/null && EN_SRT=$(cygpath -u "$EN_SRT")
fi

if [[ -z "$VIDEO" || -z "$EN_SRT" ]]; then
  echo "Could not locate the downloaded video or its English subtitle file."
  echo "The video may have no English subtitles. yt-dlp output:"
  cat "$LOG"
  exit 1
fi

echo "Folder: $VIDEO_DIR"
echo "Video:  $(basename "$VIDEO")"
echo "Subs:   $(basename "$EN_SRT") ($SUB_KIND)"

echo "== Translating to bilingual subtitles (engine: $ENGINE) =="
TRANSLATE_ARGS=(--engine "$ENGINE")
[[ -n "$API_KEY" ]] && TRANSLATE_ARGS+=(--api-key "$API_KEY")
[[ -n "$REGION" ]] && TRANSLATE_ARGS+=(--region "$REGION")
[[ -n "$MODEL" ]] && TRANSLATE_ARGS+=(--model "$MODEL")
[[ -n "$BASE_URL" ]] && TRANSLATE_ARGS+=(--base-url "$BASE_URL")
[[ -n "$CONTEXT" ]] && TRANSLATE_ARGS+=(--context "$CONTEXT")
if [[ -z "$RESEG" ]]; then
  [[ "$SUB_KIND" == "manual" ]] && RESEG=off || RESEG=auto
fi
TRANSLATE_ARGS+=(--reseg "$RESEG")

# Always the same name whichever track was used; older runs may have left <title>.en-orig.bilingual.srt.
BILINGUAL_SRT="${BASENAME}.en.bilingual.srt"
[[ ! -f "$BILINGUAL_SRT" && -f "${BASENAME}.en-orig.bilingual.srt" ]] && BILINGUAL_SRT="${BASENAME}.en-orig.bilingual.srt"
if [[ -f "$BILINGUAL_SRT" ]]; then
  echo "Reusing existing $(basename "$BILINGUAL_SRT") (delete it to re-translate)"
else
  python "$SCRIPT_DIR/translate_srt.py" "$EN_SRT" -o "$BILINGUAL_SRT" "${TRANSLATE_ARGS[@]}"
fi

if [[ "$BURN" -eq 1 ]]; then
  echo "== Burning subtitles into the video =="
  OUT="${BASENAME}_burned.mp4"
  # A real 1-frame encode, since ffmpeg can list h264_nvenc on machines without a usable NVIDIA GPU.
  if ffmpeg -v error -f lavfi -i color=s=256x256:d=0.1 -c:v h264_nvenc -f null - 2>/dev/null; then
    echo "Using NVIDIA GPU encoder (h264_nvenc)"
    DECODE=(-hwaccel auto)
    CODEC=(-c:v h264_nvenc -preset p5 -cq 23)
  else
    echo "No NVIDIA GPU encoder, using CPU (libx264, slower)"
    DECODE=()
    CODEC=(-c:v libx264 -preset medium -crf 20)
  fi
  # ffmpeg's subtitles filter can't take paths with spaces/colons/quotes, so use a plain temp name.
  cd "$VIDEO_DIR"
  cp "$BILINGUAL_SRT" .burn_tmp.srt
  # One near-opaque box behind both lines (BorderStyle=4, libass), so subtitles
  # stay readable over on-screen text such as conference lower-thirds. At
  # alpha &H40 the ticker still showed through and per-line boxes (style 3)
  # left gaps; &H18 hides it. Sizes are in libass's 288-line space for SRT
  # input, so they scale with the video's resolution.
  SUB_STYLE="FontName=Microsoft YaHei,FontSize=17,BorderStyle=4,Outline=3,Shadow=0,BackColour=&H18000000,MarginV=10"
  ffmpeg -y "${DECODE[@]}" -i "$VIDEO" -vf "subtitles=.burn_tmp.srt:force_style='$SUB_STYLE'" "${CODEC[@]}" -c:a copy "$OUT"
  rm -f .burn_tmp.srt
else
  echo "== Muxing subtitles into the video =="
  OUT="${BASENAME}_bilingual.mp4"
  ffmpeg -y -i "$VIDEO" -i "$BILINGUAL_SRT" -map 0 -map 1 -c copy -c:s mov_text \
    -metadata:s:s:0 language=chi "$OUT"
fi

echo "Done: $OUT"

# Hand the finished folder to the bilibili-post skill. It only prepares data
# (bili/brief.md + transcript); the copywriting is done by the agent from SKILL.md.
if [[ "$POST" -eq 1 ]]; then
  BRIEF="$SCRIPT_DIR/../bilibili-post/scripts/bili_brief.py"
  if [[ -f "$BRIEF" ]]; then
    echo "== Post brief (bilibili-post) =="
    python "$BRIEF" "$VIDEO_DIR" || echo "Brief failed. The video above is still fine."
  else
    echo "bilibili-post not found at $BRIEF, skipped the brief."
  fi
fi
