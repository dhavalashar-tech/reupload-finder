"""Text matching: metadata similarity, and transcript overlap with matching time ranges."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, asdict

from rapidfuzz import fuzz

from .transcripts import Transcript

SHINGLE = 4  # words per shingle; 4 survives small caption differences between two uploads of the same audio


def tokens(text: str) -> list[str]:
    text = unicodedata.normalize("NFKC", text or "").lower()
    return re.findall(r"[^\W_]+", text)


def _clean_title(t: str) -> str:
    # Drop hashtags, emojis and "| Explained"-style decorations that reuploaders often change.
    t = re.sub(r"#\w+", " ", t or "")
    return " ".join(tokens(t))


def metadata_score(orig, cand) -> int:
    """0-100 from title, description, tags and duration. Upload date is deliberately NOT used."""
    title = fuzz.token_set_ratio(_clean_title(orig.title), _clean_title(cand.title))
    desc = fuzz.token_set_ratio(" ".join(tokens(orig.description[:600])), " ".join(tokens(cand.description[:600]))) \
        if orig.description and cand.description else 0
    ot, ct = {t.lower() for t in orig.tags}, {t.lower() for t in cand.tags}
    tags = 100 * len(ot & ct) / len(ot | ct) if ot and ct else 0
    if orig.duration_s and cand.duration_s:
        diff = abs(orig.duration_s - cand.duration_s) / orig.duration_s
        dur = max(0.0, 100 - diff * 400)  # within 2% ~ 92+, 25% off -> 0
    else:
        dur = 0
    return round(0.45 * title + 0.2 * desc + 0.1 * tags + 0.25 * dur)


@dataclass
class Overlap:
    orig_start: float
    orig_end: float
    cand_start: float
    cand_end: float
    shingles: int

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class TranscriptMatch:
    score: int  # 0-100
    share_of_candidate: int  # % of the candidate's speech that is yours
    share_of_original: int  # % of your speech found in the candidate
    overlaps: list[Overlap]

    def to_dict(self) -> dict:
        return {**{k: v for k, v in asdict(self).items() if k != "overlaps"},
                "overlaps": [o.to_dict() for o in self.overlaps]}


def _shingles(tr: Transcript) -> list[tuple[str, float]]:
    """(shingle, time) for every run of SHINGLE consecutive words, timed by the segment it starts in."""
    words: list[tuple[str, float]] = []
    for seg in tr.segments:
        for w in tokens(seg.text):
            words.append((w, seg.start))
    return [(" ".join(w for w, _ in words[i:i + SHINGLE]), words[i][1]) for i in range(len(words) - SHINGLE + 1)]


def transcript_match(orig: Transcript, cand: Transcript) -> TranscriptMatch:
    o, c = _shingles(orig), _shingles(cand)
    if not o or not c:
        return TranscriptMatch(0, 0, 0, [])
    first_time: dict[str, float] = {}
    for s, t in o:
        first_time.setdefault(s, t)
    oset = set(first_time)
    pairs = [(first_time[s], t) for s, t in c if s in oset]
    share_c = len(pairs) / len(c)
    share_o = len(oset & {s for s, _ in c}) / len(oset)
    overlaps = _ranges(pairs)
    # A short clip is a copy even if it covers little of yours, so take the stronger of the two views,
    # but don't let a 20-word candidate score 100 on a couple of stock phrases.
    weight = min(1.0, len(c) / 40)
    score = round(100 * max(share_c * weight, share_o))
    return TranscriptMatch(score, round(100 * share_c), round(100 * share_o), overlaps)


def _ranges(pairs: list[tuple[float, float]], gap: float = 30.0, drift: float = 25.0) -> list[Overlap]:
    """Group matched shingles into continuous stretches: same time offset, no big gaps."""
    out: list[Overlap] = []
    cur: list[tuple[float, float]] = []
    for ot, ct in sorted(pairs, key=lambda p: p[1]):
        if cur:
            pot, pct = cur[-1]
            same_offset = abs((ct - ot) - (pct - pot)) <= drift
            if not (same_offset and ct - pct <= gap):
                _flush(cur, out)
                cur = []
        cur.append((ot, ct))
    _flush(cur, out)
    return sorted(out, key=lambda r: -r.shingles)


def _flush(cur, out):
    if len(cur) >= 3:
        out.append(Overlap(min(p[0] for p in cur), max(p[0] for p in cur) + 5,
                           min(p[1] for p in cur), max(p[1] for p in cur) + 5, len(cur)))


def fmt_time(s: float) -> str:
    s = int(s)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60:02d}:{s % 60:02d}"
