"""Transcripts: from YouTube captions, or from an uploaded file with Whisper.

Note on candidate videos: YouTube's official API only lets an owner download captions of their OWN
videos. For other channels' videos this module uses the open-source youtube-transcript-api library,
which reads the public caption track. That is unofficial and can break or be blocked without notice;
the pipeline treats a missing transcript as "unknown", never as "not a copy".
"""
from __future__ import annotations

import os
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
    source: str = ""  # "youtube-manual", "youtube-auto", "whisper"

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


def whisper_transcript(path: str) -> Transcript:
    """Transcribe an uploaded video/audio file.

    Uses the OpenAI transcription API if OPENAI_API_KEY is set, otherwise a local faster-whisper
    model if that package is installed (pip install faster-whisper).
    """
    if os.environ.get("OPENAI_API_KEY"):
        import requests
        with open(path, "rb") as f:
            resp = requests.post(
                "https://api.openai.com/v1/audio/transcriptions",
                headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"},
                data={"model": os.environ.get("WHISPER_MODEL", "whisper-1"), "response_format": "verbose_json"},
                files={"file": (os.path.basename(path), f)},
                timeout=600,
            )
        if resp.status_code != 200:
            raise RuntimeError(f"Transcription failed ({resp.status_code}): {resp.text[:200]}")
        d = resp.json()
        segs = [Segment(float(s["start"]), float(s["end"]) - float(s["start"]), s["text"].strip())
                for s in d.get("segments", [])] or [Segment(0.0, 0.0, d.get("text", ""))]
        return Transcript(segs, d.get("language", ""), "whisper")
    try:
        from faster_whisper import WhisperModel
    except ImportError as e:
        raise RuntimeError("To transcribe uploaded files, set OPENAI_API_KEY or `pip install faster-whisper`.") from e
    model = WhisperModel(os.environ.get("WHISPER_LOCAL_MODEL", "small"), device="auto", compute_type="int8")
    segments, info = model.transcribe(path)
    segs = [Segment(float(s.start), float(s.end - s.start), s.text.strip()) for s in segments]
    return Transcript(segs, info.language or "", "whisper")
