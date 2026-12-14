#!/usr/bin/env bash
# Download an original video with separate English and Chinese SRT files.
#
# Output goes to <out-dir>/<video title>/. A local .output-dir can override
# the default root two levels above this script. --out-dir takes precedence.
#
# Usage:
#   ./bilingual_sub.sh <youtube_url> [--engine ENGINE] [--api-key KEY] [--model M] [--base-url URL] [--context "..."] [--out-dir DIR] [--reseg auto|on|off] [--burn] [--post]
#
#   ./bilingual_sub.sh --resume VIDEO.mp4 [--cut] [--burn] [--post]
#
# --engine: google (default, no key) | deepl | microsoft | yandex | claude | deepseek | openai
# API keys: put them in .env next to this script (copy .env.example), or pass --api-key.
# See translate_srt.py for details.
# --resume exports the local reviewed copy without fetching any media.
#   --cut pairs <title>_cut.mp4 with the shifted .cut.srt files.
# --burn also renders the subtitles permanently into a second video.
# --reseg: how YouTube auto-captions are tidied before translation (see autocaps.py).
#   auto (default) regroups punctuated rolling captions into sentence cues; human
#   subtitles are never regrouped unless you pass --reseg on.
# --post hands the finished folder to the bilibili-post skill: it only generates
#   bili/brief.md (metadata + hook material), the writing itself is done by the agent.
# Subtitles: if yt-dlp gets the video but no English subtitle track (e.g. HTTP 429
#   on every subtitle request), fetch_transcript.py fetches them with
#   youtube-transcript-api instead. --test-subs-fallback skips yt-dlp's subtitles
#   on purpose, to exercise that path.
set -e
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

URL=""
RESUME=""
CUT=0
if [[ "$1" == "--resume" ]]; then
  RESUME="$2"
  [[ -n "$RESUME" && "$RESUME" != -* ]] || { echo "--resume needs a local video path" >&2; exit 1; }
  shift 2
else
  URL="$1"
  shift || true
fi

ENGINE="google"
API_KEY=""
REGION=""
MODEL=""
BASE_URL=""
CONTEXT=""
OUT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
if [[ -s "$SCRIPT_DIR/.output-dir" ]]; then
  # Read as data. Never source a local path as a shell script.
  LOCAL_ROOT=$(head -n 1 "$SCRIPT_DIR/.output-dir" | tr -d '\r')
  if [[ -n "$LOCAL_ROOT" ]]; then
    OUT_DIR="$LOCAL_ROOT"
  fi
fi
BURN=0
POST=0
RESEG=""
TEST_SUBS_FALLBACK=0
SUBTITLE_SIZE=12

while [[ $# -gt 0 ]]; do
  if [[ -n "$RESUME" ]]; then
    case "$1" in
      --cut) CUT=1; shift; continue ;;
      --burn|--post) ;;
      *) echo "--resume only supports --cut, --burn and --post" >&2; exit 1 ;;
    esac
  fi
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
    --test-subs-fallback) TEST_SUBS_FALLBACK=1; shift ;;
    *) echo "Unknown option: $1"; exit 1 ;;
  esac
done

if [[ -z "$URL" && -z "$RESUME" ]]; then
  echo "Usage: $0 <youtube_url> [--engine ENGINE] [--api-key KEY] [--model M] [--context \"...\"] [--out-dir DIR] [--reseg auto|on|off] [--burn] [--post]"
  echo "       $0 --resume VIDEO.mp4 [--cut] [--burn] [--post]"
  exit 1
fi

if ! command -v ffmpeg >/dev/null && command -v cygpath >/dev/null; then
  FF_DIR=$(ls -d "$(cygpath -u "$LOCALAPPDATA")"/Microsoft/WinGet/Packages/*FFmpeg*/*/bin 2>/dev/null | head -1)
  [[ -z "$FF_DIR" ]] && { echo "ffmpeg not found. Install it: winget install ffmpeg"; exit 1; }
  export PATH="$FF_DIR:$PATH"
fi
command -v ffmpeg >/dev/null || { echo "ffmpeg not found. Install it first."; exit 1; }

export PYTHONIOENCODING=utf-8
LOG=""
PICK_ERR=""
VERIFY_DIR=""
cleanup() {
  if [[ -n "$LOG" ]]; then rm -f "$LOG" "$PICK_ERR"; fi
  if [[ -n "$VERIFY_DIR" ]]; then
    rm -f "$VERIFY_DIR/candidate.mp4" "$VERIFY_DIR/burn.srt"
    rmdir "$VERIFY_DIR" 2>/dev/null || true
  fi
}
trap cleanup EXIT

TRACK_SUFFIX=""
BRIEF_FLAGS=()
if [[ -n "$RESUME" ]]; then
  VIDEO="$RESUME"
  if command -v cygpath >/dev/null; then VIDEO=$(cygpath -u "$VIDEO"); fi
  [[ -f "$VIDEO" ]] || { echo "Missing local video: $VIDEO" >&2; exit 1; }
  VIDEO_DIR=$(cd "$(dirname "$VIDEO")" && pwd)
  VIDEO="$VIDEO_DIR/$(basename "$VIDEO")"
  BASENAME="${VIDEO%.*}"
  if [[ "$CUT" -eq 1 ]]; then
    [[ "$BASENAME" == *_cut ]] || { echo "--cut requires <title>_cut.mp4" >&2; exit 1; }
    BASENAME="${BASENAME%_cut}"
    TRACK_SUFFIX=".cut"
    BRIEF_FLAGS+=(--cut)
  fi
  echo "Folder: $VIDEO_DIR"
  echo "Video:  $(basename "$VIDEO")"
else
  # Windows: keys saved with `setx` only reach terminals opened afterwards; read the saved value as a fallback.
  for VAR in DEEPSEEK_API_KEY ANTHROPIC_API_KEY OPENAI_API_KEY DEEPL_API_KEY MICROSOFT_TRANSLATOR_KEY YANDEX_API_KEY; do
    if [[ -z "${!VAR}" ]] && command -v powershell.exe >/dev/null; then
      VAL=$(powershell.exe -NoProfile -Command "[Environment]::GetEnvironmentVariable('$VAR','User')" | tr -d '\r\n')
      [[ -n "$VAL" ]] && export "$VAR=$VAL"
    fi
  done

  LOG=$(mktemp)
  PICK_ERR=$(mktemp)
  echo "== Downloading video, thumbnail + English subtitles into $OUT_DIR =="
  # Choose the source audio before ranking by resolution and bitrate. A dubbed
  # audio track can have a higher bitrate, and its numbered format ID can change.
  ORIGINAL_AUDIO="[format_note~='(?i)\boriginal\b']"
  # -N 4 fetches HLS fragments in parallel (the top-bitrate stream is often HLS).
  # -i turns a failed subtitle track (e.g. HTTP 429 on "en") into a warning, so the
  # other tracks and the video still download instead of the whole run aborting.
  SUB_ARGS=(--write-subs --write-auto-subs --sub-langs "en,en-orig,en-US,en-GB" --sub-format srt --convert-subs srt)
  [[ "$TEST_SUBS_FALLBACK" -eq 1 ]] && SUB_ARGS=()
  yt-dlp --encoding utf-8 --no-playlist -i -f "bv+ba$ORIGINAL_AUDIO/best$ORIGINAL_AUDIO/bv*+ba/best" \
    -S "lang,res,tbr" -N 4 --merge-output-format mp4 --remux-video mp4 \
    "${SUB_ARGS[@]}" \
    --no-embed-subs --write-thumbnail --convert-thumbnails jpg \
    --write-info-json \
    --print 'before_dl:Selected audio: %(requested_formats.-1.language,language)s (%(requested_formats.-1.format_note,format_note)s)' \
    --print after_move:filepath \
    -P "$OUT_DIR" -o "%(title)s/%(title)s.%(ext)s" \
    -- "$URL" > "$LOG"

  grep -m1 '^Selected audio:' "$LOG" || true
  VIDEO=$(tr -d '\r' < "$LOG" | grep -E '\.(mp4|mkv|webm)$' | tail -1)
  [[ -n "$VIDEO" ]] && command -v cygpath >/dev/null && VIDEO=$(cygpath -u "$VIDEO")
  VIDEO_DIR=$(dirname "$VIDEO")
  BASENAME="${VIDEO%.*}"
  EN_SRT=""
  SUB_KIND=""
  # Prefer human captions and original ASR to potentially translated tracks.
  if [[ -n "$VIDEO" ]]; then
    IFS=$'\t' read -r EN_SRT SUB_KIND < <(python "$SCRIPT_DIR/autocaps.py" --pick "$BASENAME" 2>"$PICK_ERR" | tr -d '\r') || true
    [[ -n "$EN_SRT" ]] && command -v cygpath >/dev/null && EN_SRT=$(cygpath -u "$EN_SRT")
    # Pass on --pick's warnings, but not its "no English .srt" error when the fallback below is about to handle it.
    if [[ -n "$EN_SRT" ]]; then
      cat "$PICK_ERR" >&2
    else
      grep -v '^error: no English \.srt' "$PICK_ERR" >&2 || true
    fi
  fi

  # Fallback: video is here but yt-dlp got no English subtitles.
  SUB_SOURCE="yt-dlp"
  if [[ -n "$VIDEO" && -z "$EN_SRT" ]]; then
    echo "== yt-dlp got no English subtitles; trying youtube-transcript-api =="
    YTA_PY=""
    if python -c "import youtube_transcript_api" 2>/dev/null; then
      YTA_PY=python
    else
      # Where `uv tool install youtube-transcript-api` keeps its own Python.
      for P in "${APPDATA:+$APPDATA/uv/tools/youtube-transcript-api/Scripts/python.exe}" \
               "$HOME/.local/share/uv/tools/youtube-transcript-api/bin/python"; do
        [[ -n "$P" ]] && command -v cygpath >/dev/null && P=$(cygpath -u "$P")
        [[ -n "$P" && -x "$P" ]] && { YTA_PY="$P"; break; }
      done
    fi
    if [[ -z "$YTA_PY" ]]; then
      echo "youtube-transcript-api not found. Install it: uv tool install youtube-transcript-api"
    elif "$YTA_PY" "$SCRIPT_DIR/fetch_transcript.py" "$(cygpath -m "$BASENAME" 2>/dev/null || printf '%s' "$BASENAME")" > "$PICK_ERR"; then
      IFS=$'\t' read -r EN_SRT SUB_KIND < <(tr -d '\r' < "$PICK_ERR") || true
      [[ -n "$EN_SRT" ]] && command -v cygpath >/dev/null && EN_SRT=$(cygpath -u "$EN_SRT")
      SUB_SOURCE="youtube-transcript-api"
    fi
  fi

  if [[ -z "$VIDEO" || -z "$EN_SRT" ]]; then
    echo "Could not locate the downloaded video or its English subtitle file."
    echo "The video may have no English subtitles. yt-dlp output:"
    cat "$LOG"
    exit 1
  fi

  echo "Folder: $VIDEO_DIR"
  echo "Video:  $(basename "$VIDEO")"
  echo "Subs:   $(basename "$EN_SRT") ($SUB_KIND, via $SUB_SOURCE)"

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
fi

# Keep new subtitle working copies with the review files and reuse old copies as-is.
BILINGUAL_SRT="$VIDEO_DIR/review/$(basename "$BASENAME").en.bilingual${TRACK_SUFFIX}.srt"
if [[ ! -f "$BILINGUAL_SRT" ]]; then
  for LEGACY_SRT in "${BASENAME}.en.bilingual${TRACK_SUFFIX}.srt" "${BASENAME}.en-orig.bilingual${TRACK_SUFFIX}.srt"; do
    if [[ -f "$LEGACY_SRT" ]]; then
      BILINGUAL_SRT="$LEGACY_SRT"
      break
    fi
  done
fi
if [[ -f "$BILINGUAL_SRT" ]]; then
  echo "Reusing existing $BILINGUAL_SRT"
elif [[ -n "$RESUME" ]]; then
  echo "Missing reviewed subtitles for this timeline: $BILINGUAL_SRT" >&2
  exit 1
else
  mkdir -p "$(dirname "$BILINGUAL_SRT")"
  python "$SCRIPT_DIR/translate_srt.py" "$EN_SRT" -o "$BILINGUAL_SRT" "${TRANSLATE_ARGS[@]}"
fi

OUT="$VIDEO"
DRAFT="$VIDEO"
if [[ "$BURN" -eq 1 ]]; then
  echo "== Burning subtitles into the video =="
  VERIFY_DIR=$(mktemp -d "$VIDEO_DIR/.bilingual-check.XXXXXX")
  DRAFT="$VERIFY_DIR/candidate.mp4"
  OUT="${VIDEO%.*}_burned.mp4"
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
  cp "$BILINGUAL_SRT" "$VERIFY_DIR/burn.srt"
  # One near-opaque box behind both lines (BorderStyle=4, libass), so subtitles
  # stay readable over on-screen text such as conference lower-thirds. At
  # alpha &H40 the ticker still showed through and per-line boxes (style 3)
  # left gaps; &H18 hides it. Sizes are in libass's 288-line space for SRT
  # input, so they scale with the video's resolution.
  SUB_STYLE="FontName=Microsoft YaHei,FontSize=$SUBTITLE_SIZE,BorderStyle=4,Outline=2,Shadow=0,BackColour=&H18000000,MarginV=10"
  (cd "$VERIFY_DIR" && ffmpeg -y "${DECODE[@]}" -i "$VIDEO" -vf "subtitles=burn.srt:force_style='$SUB_STYLE'" "${CODEC[@]}" -c:a copy "$DRAFT")
fi

echo "== Checking the finished video's actual audio against its English subtitles =="
ENGLISH_SRT="${BASENAME}.en.cleaned${TRACK_SUFFIX}.srt"
CHINESE_SRT="${BASENAME}.zh-Hans${TRACK_SUFFIX}.srt"
python "$SCRIPT_DIR/audio_verify.py" "$DRAFT" "$OUT" "$VIDEO" "$BILINGUAL_SRT" ${URL:+"$URL"} \
  --english-output "$ENGLISH_SRT" --chinese-output "$CHINESE_SRT"
echo "English SRT: $ENGLISH_SRT"
echo "Chinese SRT: $CHINESE_SRT"
echo "Done: $OUT"

# Hand the finished folder to the bilibili-post skill. It only prepares data
# (bili/brief.md + transcript); the copywriting is done by the agent from SKILL.md.
if [[ "$POST" -eq 1 ]]; then
  BRIEF="$SCRIPT_DIR/../bilibili-post/scripts/bili_brief.py"
  if [[ -f "$BRIEF" ]]; then
    echo "== Post brief (bilibili-post) =="
    if ! python "$BRIEF" "$VIDEO" "${BRIEF_FLAGS[@]}"; then
      echo "Brief failed. Video and subtitles are ready. Retry only bili_brief.py for this timeline." >&2
      exit 2
    fi
  else
    echo "bilibili-post not found at $BRIEF. Video and subtitles are ready, but the brief is missing." >&2
    exit 2
  fi
fi
