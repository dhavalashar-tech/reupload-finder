"""Transcripts from YouTube caption tracks (no file upload in this version).

Note on candidate videos: YouTube's official API only lets an owner download captions of their OWN
videos. For other channels' videos this module uses the open-source youtube-transcript-api library,
which reads the public caption track. That is unofficial and can break or be blocked without notice;
the pipeline treats a missing transcript as "unknown", never as "not a copy".
"""
from __future__ import annotations

from dataclasses import dataclass, asdict


@dataclass
class Segment:
    start: float  # seconds
    duration: float
    text: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Transcript:
    segments: list[Segment]
    language: str = ""
    source: str = ""  # "youtube-manual" or "youtube-auto"

    @property
    def text(self) -> str:
        return " ".join(s.text for s in self.segments)

    def to_dict(self) -> dict:
        return {"language": self.language, "source": self.source, "segments": [s.to_dict() for s in self.segments]}

    @classmethod
    def from_dict(cls, d: dict) -> "Transcript":
        return cls([Segment(**s) for s in d.get("segments", [])], d.get("language", ""), d.get("source", ""))


PREFERRED_LANGS = ["en", "hi", "en-IN", "mr", "gu", "ta", "te", "bn", "pa", "ar", "ur", "es"]


# Why a transcript is missing. "blocked" means YouTube refused this server, which is fixable by
# running from another network; "none" means the video simply has no captions.
OK, NONE, BLOCKED, ERROR, SKIPPED = "ok", "none", "blocked", "error", "skipped"

_CACHE: dict[str, tuple["Transcript | None", str]] = {}  # per server process; blocked results are never cached


def fetch_transcript(video_id: str) -> tuple[Transcript | None, str]:
    """(transcript, status) for a public video, manual captions first. Status is one of OK/NONE/BLOCKED/ERROR."""
    if video_id in _CACHE:
        return _CACHE[video_id]
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
        from youtube_transcript_api import _errors as yerr
    except ImportError:
        return None, ERROR
    try:
        tracks = list(YouTubeTranscriptApi().list(video_id))
        if not tracks:
            out = (None, NONE)
        else:
            rank = {c: i for i, c in enumerate(PREFERRED_LANGS)}
            tracks.sort(key=lambda t: (t.is_generated, rank.get(t.language_code, 99)))
            t = tracks[0]
            segs = [Segment(float(x.start), float(x.duration), x.text.replace("\n", " ").strip()) for x in t.fetch()]
            out = (Transcript(segs, t.language_code, "youtube-auto" if t.is_generated else "youtube-manual"), OK)
    except (yerr.RequestBlocked, yerr.PoTokenRequired):
        return None, BLOCKED
    except yerr.YouTubeRequestFailed as e:
        return None, BLOCKED if "429" in str(e) or "Too Many" in str(e) else ERROR
    except (yerr.TranscriptsDisabled, yerr.NoTranscriptFound):
        out = (None, NONE)
    except Exception:
        return None, ERROR
    _CACHE[video_id] = out
    return out


def youtube_transcript(video_id: str) -> Transcript | None:
    """Transcript only (None when missing for any reason)."""
    return fetch_transcript(video_id)[0]
