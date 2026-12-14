"""Tidy YouTube auto-captions before translation.

yt-dlp's SRT of YouTube auto-captions is "rolling": every cue stays on screen
until the cue after next starts, sentences are cut mid-phrase, and there are
`>>` speaker markers, `[music]` tags and lone `.` cues. Translating that cue by
cue gives fragments. This module detects such tracks and regroups them into
sentence-level cues (when the track has punctuation), or just trims the
overlaps (old unpunctuated ASR, where sentence boundaries can't be trusted).

Usage:
    python autocaps.py IN.srt [-o OUT.srt] [--reseg auto|on|off] [--max-chars N] [--max-dur S]
    python autocaps.py IN.srt --check            check a file as-is (English or bilingual)
    python autocaps.py IN.srt --check --bilingual   require the Chinese lines even if most are missing
    python autocaps.py IN.srt -o OUT.srt --check process, then check OUT against IN
    python autocaps.py --pick BASENAME           print "path<TAB>kind" of the best English track

Modes: auto (default) regroups punctuated rolling captions, only trims
unpunctuated ones and leaves clean (non-overlapping) tracks untouched;
on always regroups; off only trims overlaps.
"""
import argparse
import json
import os
import re
import sys

Cue = tuple  # (start: float, end: float, text: str)

# ---------------------------------------------------------------- SRT I/O

_TIME = r"(\d+):(\d{1,2}):(\d{1,2})[,.](\d{1,3})"
_TIMING_RE = re.compile(_TIME + r"\s*-->\s*" + _TIME)


def _sec(h, m, s, ms):
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000


def _parse_blocks(text):
    """[(start, end, [lines])] in file order."""
    text = text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    out = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = block.split("\n")
        for i, line in enumerate(lines):
            m = _TIMING_RE.search(line)
            if m:
                g = m.groups()
                body = [ln.strip() for ln in lines[i + 1:]]
                out.append((_sec(*g[:4]), _sec(*g[4:]), [ln for ln in body if ln]))
                break
    return out


def parse_srt(text):
    """Parse SRT text (or bytes) into [(start, end, text)]; multi-line text is joined with a space."""
    if isinstance(text, bytes):
        text = text.decode("utf-8-sig")
    return [(a, z, " ".join(lines)) for a, z, lines in _parse_blocks(text)]


def read_srt(path):
    with open(path, encoding="utf-8-sig") as f:
        return parse_srt(f.read())


def _ts(x):
    ms = max(0, int(round(x * 1000)))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def format_srt(cues):
    return "".join(f"{i}\n{_ts(a)} --> {_ts(z)}\n{t}\n\n" for i, (a, z, t) in enumerate(cues, 1))


# ---------------------------------------------------------------- analysis

_SENT_PUNCT_RE = re.compile(r"[.!?]")
_TAG_RE = re.compile(r"\[(?!\s*__\s*\])[^\[\]]*\]")  # any [tag] except the [ __ ] bleep
_CONTRACTION_RE = re.compile(r"\b(\w+) (n't|'s|'re|'ll|'ve|'m|'d)\b", re.I)
_CJK_RE = re.compile(r"[㐀-鿿豈-﫿]")


def _overlaps(cues):
    return sum(1 for c, n in zip(cues, cues[1:]) if c[1] > n[0] + 0.01)


def _is_frag_start(text):
    """Starts lowercase (or with an apostrophe), not counting a lone "i"."""
    t = text.lstrip()
    if not t:
        return False
    if t.startswith("'"):
        return True
    return t[0].islower() and not (t.startswith("i ") or t == "i")


def stats(cues):
    n = len(cues)
    texts = [t for _, _, t in cues]
    nonempty = [t for t in texts if t.strip()]
    return {
        "n": n,
        "overlap_ratio": _overlaps(cues) / max(n - 1, 1),
        "punct_ratio": sum(1 for t in nonempty if _SENT_PUNCT_RE.search(t)) / max(len(nonempty), 1),
        "frag_start_ratio": sum(1 for t in nonempty if _is_frag_start(t)) / max(len(nonempty), 1),
        "empty": n - len(nonempty),
        "max_chars": max((len(t) for t in texts), default=0),
        "max_dur": max((z - a for a, z, _ in cues), default=0.0),
    }


def classify(cues):
    s = stats(cues)
    if s["overlap_ratio"] < 0.5:
        return "clean"
    return "rolling-punct" if s["punct_ratio"] >= 0.15 else "rolling-bare"


def clamp(cues):
    """Trim each cue so it ends where the next one starts (at least 50 ms long)."""
    out = []
    for i, (a, z, t) in enumerate(cues):
        if i + 1 < len(cues):
            z = min(z, max(cues[i + 1][0], a + 0.05))
        out.append((a, z, t))
    return out


def clean_text(s):
    """Strip caption noise. Returns (text, speaker_change)."""
    s = s.strip()
    speaker = False
    if s.startswith(">>"):
        speaker = True
        s = s.lstrip(">").strip()
    s = s.replace(">>", " ")  # a marker in mid-cue: keep the words, drop the marker
    s = _TAG_RE.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = _CONTRACTION_RE.sub(r"\1\2", s)
    return s, speaker


# ---------------------------------------------------------------- words

_TOKEN_RE = re.compile(r"\[ __ \]|\S+")
_ORPHAN_RE = re.compile(r"^(n't|'s|'re|'ll|'ve|'m|'d)(?![\w'])(.*)$", re.I)
_LEAD_PUNCT_RE = re.compile(r"^([.,!?;:…]+)(.*)$")
_END_RE = re.compile(r"[.!?…][\"')\]]?$")
_ABBREV = {"mr.", "mrs.", "ms.", "dr.", "st.", "jr.", "vs.", "etc.", "e.g.", "i.e.", "u.s.", "u.k."}


class Word:
    __slots__ = ("text", "start", "end", "brk", "gap")

    def __init__(self, text, start, end, brk=False):
        self.text, self.start, self.end, self.brk = text, start, end, brk
        self.gap = None  # seconds of silence after this word if it ends a source cue


def _words(cues):
    """Clamp, clean and split cues into timed words (time shared out by character length)."""
    cues = clamp(cues)
    words = []
    pending_brk = False
    for i, (a, z, raw) in enumerate(cues):
        text, speaker = clean_text(raw)
        pending_brk = pending_brk or speaker
        toks = _TOKEN_RE.findall(text)
        total = sum(len(t) for t in toks) or 1
        t = a
        for tok in toks:
            d = (z - a) * len(tok) / total
            t0, t = t, t + d
            if words and not pending_brk:
                m = _ORPHAN_RE.match(tok) or _LEAD_PUNCT_RE.match(tok)
                if m:
                    glue, tok = m.group(1), m.group(2)
                    prev = words[-1]
                    # a lone "." after "right?" adds nothing
                    if not (glue in (".", "…") and _END_RE.search(prev.text)):
                        prev.text += glue
                    prev.end = t0 + d * len(glue) / len(m.group(0))
                    t0 = prev.end
                    if not tok:
                        continue
            words.append(Word(tok, t0, t, pending_brk))
            pending_brk = False
        if words and toks:
            nxt = cues[i + 1][0] if i + 1 < len(cues) else None
            words[-1].gap = max(0.0, nxt - z) if nxt is not None else 0.0
    return words


def _bare(w):
    return re.sub(r"^[\"'(\[]+|[\"')\].,!?;:…]+$", "", w).lower()


def _ends_sentence(words, i):
    w = words[i].text
    if not _END_RE.search(w):
        return False
    core = w.rstrip("\"')]")
    low = core.lower()
    if low in _ABBREV or re.fullmatch(r"[A-Z]\.", core) or re.fullmatch(r"(?:[A-Za-z]\.){2,}", core):
        return False
    if low == "no." and i + 1 < len(words) and words[i + 1].text[:1].isdigit():
        return False
    return True


def _sentences(words):
    sents, cur = [], []
    for i, w in enumerate(words):
        if w.brk and cur:
            sents.append(cur)
            cur = []
        cur.append(w)
        if _ends_sentence(words, i):
            sents.append(cur)
            cur = []
    if cur:
        sents.append(cur)
    return sents


# ---------------------------------------------------------------- fitting

_CONJ = {"and", "but", "so", "because", "or", "which", "who", "that", "when", "if", "while", "then"}
_WEAK = {"a", "an", "the", "of", "to", "in", "for", "on", "with", "my", "your", "his", "her", "our", "their"}


def _text(ws):
    return " ".join(w.text for w in ws)


def _fit(ws, max_chars, max_dur, bare=False):
    """Split one sentence into pieces that fit max_chars / max_dur. Returns [[Word]]."""
    if len(ws) <= 1:
        return [ws]
    lens = [len(w.text) for w in ws]
    pre = [0]
    for n in lens:
        pre.append(pre[-1] + n)

    def chars(i, j):  # words i..j-1
        return pre[j] - pre[i] + (j - i - 1)

    def eff(i, j):  # length, or duration scaled to chars, whichever is tighter
        return max(chars(i, j), (ws[j - 1].end - ws[i].start) / max_dur * max_chars)

    def rec(i, j):
        if eff(i, j) <= max_chars or j - i <= 1:
            return [ws[i:j]]
        best, best_k = None, None
        for strict in (True, False):
            for k in range(i + 1, j):
                if strict and (k - i < 2 or j - k < 2 or chars(i, k) < 12 or chars(k, j) < 12):
                    continue
                el, er = eff(i, k), eff(k, j)
                # prefer the fewest pieces: a side that still needs splitting costs extra
                score = max(el, er) + 40 * ((el > max_chars) + (er > max_chars))
                left, right = ws[k - 1].text, ws[k].text
                if re.search(r"[,;:]$|[-–—]$", left) or right in ("-", "–", "—", "--"):
                    score -= 20
                elif _bare(left) in _WEAK:
                    score += 15
                if _bare(right) in _CONJ:
                    score -= 10
                if bare and ws[k - 1].gap is not None:
                    score -= 5 + 20 * min(ws[k - 1].gap, 2.0)
                if best is None or score < best:
                    best, best_k = score, k
            if best_k is not None:
                break
        return rec(i, best_k) + rec(best_k, j)

    return rec(0, len(ws))


def _polish(cues, min_dur):
    out = [list(c) for c in cues]
    for i, c in enumerate(out):
        nxt = out[i + 1][0] if i + 1 < len(out) else None
        limit = nxt if nxt is not None else c[0] + max(min_dur, c[1] - c[0])
        if c[1] - c[0] < min_dur:
            c[1] = max(c[1], min(c[0] + min_dur, limit))
        if c[1] < c[0] + 0.3:
            c[1] = max(c[1], min(c[0] + 0.3, limit))
        if nxt is not None and c[1] > nxt:
            c[1] = nxt
    return [tuple(c) for c in out]


def resegment(cues, max_chars=84, max_dur=6.5, min_dur=1.0):
    """Regroup rolling captions into sentence-level cues."""
    words = _words(cues)
    if not words:
        return []
    bare = stats(cues)["punct_ratio"] < 0.15
    if bare:
        # no punctuation: the "sentences" are whole speaker turns, so cut short chunks
        sents = [[w for w in s] for s in _split_at_breaks(words)]
        limit = min(max_chars, 60)
    else:
        sents = _sentences(words)
        limit = max_chars
    pieces = []  # (words, whole_sentence)
    for s in sents:
        parts = _fit(s, limit, max_dur, bare)
        pieces.extend((p, len(parts) == 1 and not bare) for p in parts)

    merged = []
    for ws, whole in pieces:
        if merged:
            pws, pwhole = merged[-1]
            if (whole and pwhole and not ws[0].brk
                    and len(_text(pws)) + 1 + len(_text(ws)) <= max_chars // 2
                    and ws[-1].end - pws[0].start <= max_dur
                    and ws[0].start - pws[-1].end <= 0.3):
                merged[-1] = (pws + ws, True)
                continue
        merged.append((ws, whole))
    return _polish([(ws[0].start, ws[-1].end, _text(ws)) for ws, _ in merged], min_dur)


def _split_at_breaks(words):
    sents, cur = [], []
    for w in words:
        if w.brk and cur:
            sents.append(cur)
            cur = []
        cur.append(w)
    if cur:
        sents.append(cur)
    return sents


def process(cues, mode="auto", max_chars=84, max_dur=6.5):
    """Apply a --reseg mode. Returns (cues, kind, resegmented, message)."""
    kind = classify(cues)
    if mode == "on" or (mode == "auto" and kind == "rolling-punct"):
        out = resegment(cues, max_chars, max_dur)
        return out, kind, True, f"reseg: {len(cues)} cues -> {len(out)} sentence cues ({kind})"
    if mode == "auto" and kind == "clean":
        return list(cues), kind, False, f"reseg: {len(cues)} cues kept as-is ({kind})"
    out = []
    for a, z, t in clamp(cues):
        t = clean_text(t)[0]
        if re.search(r"\w", t):
            out.append((a, z, t))
    why ="no punctuation, kept original lines" if kind == "rolling-bare" and mode == "auto" else "--reseg off"
    return out, kind, False, f"reseg: {len(cues)} cues, overlaps trimmed ({kind}; {why})"


# ---------------------------------------------------------------- checks

def _out_tokens(cues):
    return [w for _, _, t in cues for w in _TOKEN_RE.findall(t)]


def check(cues, max_chars=84, max_dur=6.5, source=None):
    """Return a list of problems ([] = OK)."""
    if not cues:
        return ["no subtitle cues found"]
    probs = []
    invalid = [i + 1 for i, (a, z, _) in enumerate(cues) if z <= a]
    if invalid:
        probs.append(f"{len(invalid)} cues with non-positive duration (e.g. #{invalid[0]})")
    n_ov = _overlaps(cues)
    if n_ov:
        probs.append(f"{n_ov} overlapping cues")
    bad = [i + 1 for i, (_, _, t) in enumerate(cues) if not re.search(r"\w", t)]
    if bad:
        probs.append(f"{len(bad)} empty or punctuation-only cues (e.g. #{bad[0]})")
    noise = [i + 1 for i, (_, _, t) in enumerate(cues)
             if ">>" in t or _TAG_RE.search(t) or re.search(r" (n't|'re)\b", t)]
    if noise:
        probs.append(f"{len(noise)} cues with >>, [tags] or split contractions (e.g. #{noise[0]})")
    long_c = [i + 1 for i, (_, _, t) in enumerate(cues) if len(t) > max_chars and " " in t.strip()]
    if long_c:
        probs.append(f"{len(long_c)} cues over {max_chars} chars (e.g. #{long_c[0]})")
    long_d = [i + 1 for i, (a, z, t) in enumerate(cues) if z - a > max_dur + 0.01 and " " in t.strip()]
    if long_d:
        probs.append(f"{len(long_d)} cues over {max_dur}s (e.g. #{long_d[0]})")
    cross = []
    for i, (_, _, t) in enumerate(cues):
        ws = [Word(x, 0, 0) for x in _TOKEN_RE.findall(t)]
        if ws and _END_RE.search(ws[-1].text):
            continue
        if any(_ends_sentence(ws, k) and ws[k + 1].text[:1].isupper() for k in range(len(ws) - 1)):
            cross.append(i + 1)
    if cross:
        probs.append(f"{len(cross)} cues run across a sentence end (e.g. #{cross[0]})")
    s = stats(cues)
    if s["punct_ratio"] >= 0.15:
        # a lowercase start is fine after a clause break (",", ";", dash) or at a conjunction
        frag = sum(1 for k, (_, _, t) in enumerate(cues) if _is_frag_start(t)
                   and not (k and re.search(r"[,;:\-–—]$", cues[k - 1][2].rstrip()))
                   and _bare(t.split()[0]) not in _CONJ)
        ratio = frag / max(len(cues) - s["empty"], 1)
        if ratio > 0.15:
            probs.append(f"{ratio:.0%} of cues start mid-sentence")
    if source is not None:
        src = [w.text for w in _words(source)]
        if src != _out_tokens(cues):
            out = _out_tokens(cues)
            k = next((i for i, (x, y) in enumerate(zip(src, out)) if x != y), min(len(src), len(out)))
            probs.append(f"words differ from source at word {k}: "
                         f"{' '.join(src[k:k + 5])!r} vs {' '.join(out[k:k + 5])!r}")
        ratio = len(cues) / max(len(source), 1)
        if not 0.3 <= ratio <= 0.9:
            probs.append(f"cue ratio {ratio:.2f} outside 0.3-0.9 ({len(source)} -> {len(cues)})")
    return probs


def check_bilingual(blocks):
    """For a bilingual file: cues with no Chinese after the English line."""
    bad = [i + 1 for i, (_, _, lines) in enumerate(blocks)
           if len(lines) < 2 or not _CJK_RE.search(" ".join(lines[1:]))]
    return [f"{len(bad)} cues without a Chinese line (e.g. #{bad[0]})"] if bad else []


# ---------------------------------------------------------------- track choice

def pick_track(basename):
    """Choose the English subtitle file for a yt-dlp download. Returns (path, kind)."""
    def existing(codes):
        return [basename + f".{c}.srt" for c in codes if os.path.isfile(basename + f".{c}.srt")]

    info_path = basename + ".info.json"
    if os.path.isfile(info_path):
        with open(info_path, encoding="utf-8") as f:
            info = json.load(f)
        lang = info.get("language")
        if lang and not str(lang).lower().startswith("en"):
            print(f"warning: video language is {lang!r}, English subtitles may be a machine translation",
                  file=sys.stderr)
        human = [k for k in (info.get("subtitles") or {}) if k.lower().startswith("en") and k != "live_chat"]
        if human:
            preferred = ["en", "en-US", "en-GB"]
            found = existing([k for k in preferred if k in human] + [k for k in human if k not in preferred])
            if found:
                return found[0], "manual"
        found = existing(["en-orig", "en", "en-US", "en-GB"])
        if found:
            if not found[0].endswith(".en-orig.srt"):
                print("warning: no manual or en-orig track available; English may be machine translated",
                      file=sys.stderr)
            return found[0], "auto"
        raise FileNotFoundError(f"no English .srt next to {basename}")
    found = existing(["en-orig", "en", "en-US", "en-GB"])
    if not found:
        raise FileNotFoundError(f"no English .srt next to {basename}")
    for path in found:
        try:
            if stats(read_srt(path))["overlap_ratio"] < 0.5:
                return path, "unknown"
        except (OSError, UnicodeDecodeError):
            continue
    return found[0], "unknown"


# ---------------------------------------------------------------- CLI

def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("input", nargs="?")
    p.add_argument("-o", "--output")
    p.add_argument("--check", action="store_true")
    p.add_argument("--bilingual", action="store_true", help="check the file as an English/Chinese working copy")
    p.add_argument("--max-chars", type=int, default=84)
    p.add_argument("--max-dur", type=float, default=6.5)
    p.add_argument("--reseg", choices=["auto", "on", "off"], default="auto")
    p.add_argument("--pick", metavar="BASENAME")
    a = p.parse_args(argv)

    if a.bilingual and (not a.check or a.output or a.pick):
        p.error("--bilingual requires --check on a file without --output or --pick")
    if a.pick:
        try:
            path, kind = pick_track(a.pick)
        except FileNotFoundError as e:
            print(f"error: {e}", file=sys.stderr)
            return 1
        sys.stdout.write(f"{path}\t{kind}\n")
        return 0
    if not a.input:
        p.error("input .srt required")

    with open(a.input, encoding="utf-8-sig") as f:
        raw = f.read()

    if a.check and not a.output:
        blocks = _parse_blocks(raw)
        bilingual = sum(1 for _, _, ls in blocks if len(ls) >= 2 and _CJK_RE.search(" ".join(ls)))
        if a.bilingual or (blocks and bilingual > len(blocks) / 2):
            cues = [(s, e, ls[0] if ls else "") for s, e, ls in blocks]
            probs = check(cues, a.max_chars, a.max_dur) + check_bilingual(blocks)
            label = "bilingual"
        else:
            cues = parse_srt(raw)
            probs = check(cues, a.max_chars, a.max_dur)
            label = classify(cues)
        print(f"{a.input}: {len(cues)} cues ({label})")
        for pr in probs:
            print(f"  problem: {pr}")
        print("  OK" if not probs else f"  {len(probs)} problem(s)")
        return 1 if probs else 0

    src = parse_srt(raw)
    out, kind, resegmented, msg = process(src, a.reseg, a.max_chars, a.max_dur)
    print(msg, file=sys.stderr)
    text = format_srt(out)
    if a.output:
        with open(a.output, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        sys.stdout.write(text)
    if a.check:
        probs = check(out, a.max_chars, a.max_dur, source=src if resegmented else None)
        for pr in probs:
            print(f"  problem: {pr}", file=sys.stderr)
        print("  OK" if not probs else f"  {len(probs)} problem(s)", file=sys.stderr)
        return 1 if probs else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
