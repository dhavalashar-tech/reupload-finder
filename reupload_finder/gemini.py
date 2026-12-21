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
# Tried in order when the main model is overloaded (503) or rate-limited for a moment. Each model has its own
# capacity, so when one is busy another usually isn't (the Flash-Lite models are rarely overloaded). Names that
# your account doesn't have are skipped. GEMINI_BACKUP_MODELS (comma-separated) is tried before this list.
DEFAULT_BACKUPS = ["gemini-3.7-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite",
                   "gemini-2.5-flash"]
BACKUP_MODELS = list(dict.fromkeys(
    [m.strip() for m in os.environ.get("GEMINI_BACKUP_MODELS", "").split(",") if m.strip()] + DEFAULT_BACKUPS))
RETRY_WAITS = (5,)  # one short wait before retrying the same model, then move on to the next one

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


def _unknown_model(e: GeminiError) -> bool:
    m = str(e).lower()
    return "not found" in m or "not supported" in m or "error 404" in m or "is not available" in m


def transcribe(video_id: str, api_key: str | None = None, max_seconds: int | None = None,
               session: requests.Session | None = None, model: str | None = None,
               usage: dict | None = None, sleep=time.sleep, prefer: list | None = None) -> Transcript:
    """Transcribe with retries: the same model once more after a short wait when it's busy, then the next model.

    `prefer` is a one-item list shared across a scan: the model that last worked goes first next time.
    """
    first = model or MODEL
    models = list(dict.fromkeys(([prefer[0]] if prefer else []) + [first] + BACKUP_MODELS))
    last: GeminiError | None = None
    tried = []
    for mdl in models:
        tried.append(mdl)
        for attempt in range(len(RETRY_WAITS) + 1):
            try:
                t = _transcribe_once(video_id, api_key, max_seconds, session, mdl, usage)
                if prefer is not None:
                    prefer[:] = [mdl]
                return t
            except GeminiError as e:
                if _unknown_model(e):
                    break  # this account doesn't have that model: next one
                last = e
                if not e.busy:
                    raise
                if attempt < len(RETRY_WAITS):
                    sleep(RETRY_WAITS[attempt])
    if last is None:
        raise GeminiError(f"None of these Gemini models are available to your key: {', '.join(tried)}. "
                          "Set GEMINI_MODEL in Secrets to one listed at aistudio.google.com.")
    raise GeminiError(f"{last} (tried {', '.join(tried)}; Gemini is busy, try again in a few minutes)",
                      quota=bool(last.quota), busy=True)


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
    prefer: list = []

    def fallback(video_id: str, max_seconds: int | None = None) -> Transcript:
        return transcribe(video_id, api_key=api_key, max_seconds=max_seconds, session=session, usage=usage,
                          sleep=sleep, prefer=prefer)
    return fallback
