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


def youtube_transcript(video_id: str) -> Transcript | None:
    """Any caption track for a public video, manual captions first. None if there is none or it is blocked."""
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
    except ImportError:
        return None
    try:
        tlist = YouTubeTranscriptApi().list(video_id)
        tracks = list(tlist)
        if not tracks:
            return None
        rank = {c: i for i, c in enumerate(PREFERRED_LANGS)}
        tracks.sort(key=lambda t: (t.is_generated, rank.get(t.language_code, 99)))
        t = tracks[0]
        fetched = t.fetch()
        segs = [Segment(float(s.start), float(s.duration), s.text.replace("\n", " ").strip()) for s in fetched]
        return Transcript(segs, t.language_code, "youtube-auto" if t.is_generated else "youtube-manual")
    except Exception:
        # No captions, captions disabled, IP blocked, video unavailable... all mean "unknown".
        return None
