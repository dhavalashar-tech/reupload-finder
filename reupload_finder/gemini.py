"""Gemini fallback: when YouTube blocks our server's caption requests, Gemini fetches the public YouTube
video on Google's side and transcribes it, so our server never asks YouTube for captions.

Uses the Gemini API's YouTube-URL input (public videos only, one video per request). To keep cost down it
watches at a low frame rate and low resolution (we only need the speech), and can stop after max_seconds.
"""
from __future__ import annotations

import json
import os
import re
import time

import requests

from .transcripts import Segment, Transcript

API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.6-flash")
# Tried in order when the main model is overloaded (503) or rate-limited for a moment.
BACKUP_MODELS = [m.strip() for m in os.environ.get("GEMINI_BACKUP_MODELS", "gemini-3.5-flash").split(",") if m.strip()]
RETRY_WAITS = (4, 12)  # seconds to wait before retrying the same model

PROMPT = """Transcribe everything that is said in this video, word for word, in the language that is spoken (do not translate).
Return only JSON in this shape: {"language": "<ISO 639-1 code>", "segments": [{"start": <seconds from the start of the video, a number>, "text": "<words>"}]}
Start a new segment roughly every 5 to 15 seconds. If nobody speaks, return {"language": "", "segments": []}."""


class GeminiError(RuntimeError):
    def __init__(self, msg: str, quota: bool = False, busy: bool = False):
        super().__init__(msg)
        self.quota = quota
        self.busy = busy  # temporary: overloaded or a server hiccup, worth retrying


def _parse(text: str) -> dict:
    """Parse the model's JSON; if the answer was cut off, keep every complete segment."""
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        cut = text.rfind("}")
        while cut > 0:
            try:
                return json.loads(text[: cut + 1] + "]}")
            except json.JSONDecodeError:
                cut = text.rfind("}", 0, cut)
    raise GeminiError("Gemini's transcript could not be read.")


def transcribe(video_id: str, api_key: str | None = None, max_seconds: int | None = None,
               session: requests.Session | None = None, model: str | None = None,
               usage: dict | None = None, sleep=time.sleep) -> Transcript:
    """Transcribe with retries: the same model again after short waits when it's busy, then backup models."""
    models = [model or MODEL] + [m for m in BACKUP_MODELS if m != (model or MODEL)]
    last: GeminiError | None = None
    for mi, mdl in enumerate(models):
        for attempt in range(len(RETRY_WAITS) + 1):
            try:
                return _transcribe_once(video_id, api_key, max_seconds, session, mdl, usage)
            except GeminiError as e:
                last = e
                if not e.busy:
                    if "not found" in str(e).lower() and mi + 1 < len(models):
                        break  # unknown model name: go straight to the backup model
                    raise
                if attempt < len(RETRY_WAITS):
                    sleep(RETRY_WAITS[attempt])
    raise GeminiError(f"{last} (tried {', '.join(models)}; Gemini is busy, try again in a few minutes)",
                      quota=bool(last and last.quota), busy=True)


def _transcribe_once(video_id: str, api_key: str | None, max_seconds: int | None,
                     session: requests.Session | None, model: str, usage: dict | None) -> Transcript:
    key = api_key or os.environ.get("GEMINI_API_KEY", "")
    if not key:
        raise GeminiError("GEMINI_API_KEY is not set.")
    meta = {"fps": 0.2}  # one frame every 5 s: we need the audio, not the pictures
    if max_seconds:
        meta.update(startOffset="0s", endOffset=f"{int(max_seconds)}s")
    body = {
        "contents": [{"parts": [
            {"fileData": {"fileUri": f"https://www.youtube.com/watch?v={video_id}"}, "videoMetadata": meta},
            {"text": PROMPT},
        ]}],
        "generationConfig": {"responseMimeType": "application/json", "mediaResolution": "MEDIA_RESOLUTION_LOW",
                             "maxOutputTokens": 65536, "temperature": 0},
    }
    resp = (session or requests).post(API.format(model=model), json=body,
                                      headers={"x-goog-api-key": key}, timeout=600)
    if resp.status_code != 200:
        try:
            msg = resp.json()["error"]["message"]
        except Exception:
            msg = resp.text[:300]
        daily = "per day" in msg.lower() or "PerDay" in msg
        quota = resp.status_code == 429 and daily or ("quota" in msg.lower() and daily)
        busy = resp.status_code in (500, 502, 503, 504) or (resp.status_code == 429 and not daily)
        if resp.status_code in (401, 403) and "API key" in msg:
            msg = "The Gemini key was not accepted. Check GEMINI_API_KEY in Secrets."
        raise GeminiError(f"Gemini error {resp.status_code}: {msg}", quota=quota, busy=busy)
    data = resp.json()
    if usage is not None:
        um = data.get("usageMetadata", {})
        usage["input_tokens"] = usage.get("input_tokens", 0) + int(um.get("promptTokenCount", 0))
        usage["output_tokens"] = usage.get("output_tokens", 0) + int(um.get("candidatesTokenCount", 0))
        usage["videos"] = usage.get("videos", 0) + 1
    try:
        parts = data["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts)
    except (KeyError, IndexError):
        reason = (data.get("promptFeedback") or {}).get("blockReason") or "no answer"
        raise GeminiError(f"Gemini returned no transcript ({reason}).")
    out = _parse(text)
    raw = [s for s in out.get("segments", []) if str(s.get("text", "")).strip()]
    starts = []
    for s in raw:
        try:
            starts.append(float(s.get("start", 0)))
        except (TypeError, ValueError):
            starts.append(starts[-1] if starts else 0.0)
    segs = [Segment(st, max(0.0, (starts[i + 1] if i + 1 < len(starts) else st + 8) - st), str(s["text"]).strip())
            for i, (st, s) in enumerate(zip(starts, raw))]
    return Transcript(segs, out.get("language", ""), "gemini")


def make_fallback(api_key: str | None = None, usage: dict | None = None, session: requests.Session | None = None,
                  sleep=time.sleep):
    """The (video_id, max_seconds) function the scan calls when YouTube blocks a transcript."""
    def fallback(video_id: str, max_seconds: int | None = None) -> Transcript:
        return transcribe(video_id, api_key=api_key, max_seconds=max_seconds, session=session, usage=usage,
                          sleep=sleep)
    return fallback
