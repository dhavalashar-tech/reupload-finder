"""Read a transcript the owner gives us: a captions file downloaded from YouTube Studio (.srt, .vtt, .sbv)
or plain pasted text. This always works, whatever YouTube does to our server, because nothing is fetched.

YouTube Studio > Subtitles > your video > ... > Download (.srt or .vtt). Plain text without times gets
evenly spaced times (about 2.5 words a second), which is enough for overlap matching.
"""
from __future__ import annotations

import re

from .transcripts import Segment, Transcript

_TIME = r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})"
_CUE = re.compile(_TIME + r"\s*(?:-->|,)\s*" + _TIME)
_TAG = re.compile(r"<[^>]+>|\{[^}]+\}")


def _secs(h, m, s, frac) -> float:
    return int(h or 0) * 3600 + int(m) * 60 + int(s) + int(frac.ljust(3, "0")[:3]) / 1000


def _from_cues(text: str) -> list[Segment]:
    segs: list[Segment] = []
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    i = 0
    while i < len(lines):
        m = _CUE.search(lines[i])
        if not m:
            i += 1
            continue
        g = m.groups()
        start, end = _secs(*g[:4]), _secs(*g[4:])
        i += 1
        words = []
        while i < len(lines) and lines[i].strip() and not _CUE.search(lines[i]):
            words.append(_TAG.sub("", lines[i]).strip())
            i += 1
        t = " ".join(w for w in words if w)
        # .vtt from YouTube repeats the previous line in "rolling" cues: drop exact repeats
        if t and not (segs and segs[-1].text == t):
            segs.append(Segment(start, max(0.0, end - start), t))
    return segs


def _from_plain(text: str) -> list[Segment]:
    words = re.sub(r"\s+", " ", _TAG.sub("", text)).strip().split(" ")
    words = [w for w in words if w]
    segs, step = [], 20  # 20 words per segment, ~8 seconds
    for n in range(0, len(words), step):
        chunk = words[n:n + step]
        segs.append(Segment(n / 2.5, len(chunk) / 2.5, " ".join(chunk)))
    return segs


def parse(text: str) -> Transcript | None:
    """Captions file contents or pasted text -> Transcript (None if there are no words)."""
    if not text or not text.strip():
        return None
    segs = _from_cues(text)
    if len(segs) < 2:  # not a captions file: treat it as plain text
        body = "\n".join(l for l in text.splitlines() if l.strip().upper() != "WEBVTT")
        segs = _from_plain(body)
    return Transcript(segs, "", "owner-upload") if segs else None


def read_upload(data: bytes) -> Transcript | None:
    for enc in ("utf-8-sig", "utf-16", "latin-1"):
        try:
            return parse(data.decode(enc))
        except UnicodeDecodeError:
            continue
    return None
