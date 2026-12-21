"""youtube-transcript.io: a hosted service that fetches YouTube captions for us, so our server is never blocked.

POST https://www.youtube-transcript.io/api/transcripts with {"ids": [...]} (up to 50 per call),
header "Authorization: Basic <token>" (token from your youtube-transcript.io profile). Rate limit: 5 requests / 10 s.

The response layout isn't fully documented, so the parser looks for the first list of {text, start} items
for each video and accepts the usual spellings of the time fields.
"""
from __future__ import annotations

import os
import time

import requests

from .transcripts import Segment, Transcript

URL = "https://www.youtube-transcript.io/api/transcripts"
BATCH = 50


class ServiceError(RuntimeError):
    def __init__(self, msg: str, fatal: bool = False):
        super().__init__(msg)
        self.fatal = fatal  # bad token / out of credits: stop using the service for this scan


_START = ("start", "offset", "startMs", "start_ms", "tStartMs", "startTime", "time")
_DUR = ("dur", "duration", "durationMs", "duration_ms", "dDurationMs")


def _num(d: dict, keys) -> tuple[float | None, bool]:
    for k in keys:
        if k in d and d[k] not in (None, ""):
            try:
                return float(d[k]), "ms" in k.lower()
            except (TypeError, ValueError):
                continue
    return None, False


def _find_segments(obj, depth: int = 0):
    """First list of dicts that carry 'text' (depth-first, preferring 'tracks' / 'transcript' keys)."""
    if depth > 6:
        return None
    if isinstance(obj, list):
        if obj and all(isinstance(x, dict) for x in obj[:5]) and any("text" in x for x in obj[:5]):
            if any(_num(x, _START)[0] is not None for x in obj[:5]):
                return obj
        for x in obj:
            r = _find_segments(x, depth + 1)
            if r:
                return r
    elif isinstance(obj, dict):
        keys = sorted(obj, key=lambda k: (k not in ("tracks", "transcript", "transcripts", "segments"), k))
        for k in keys:
            r = _find_segments(obj[k], depth + 1)
            if r:
                return r
    return None


def _language(item) -> str:
    if isinstance(item, dict):
        for t in item.get("tracks") or []:
            if isinstance(t, dict) and t.get("language"):
                return str(t["language"])
        return str(item.get("language", ""))
    return ""


def parse_item(item) -> Transcript | None:
    raw = _find_segments(item)
    if not raw:
        return None
    segs = []
    for x in raw:
        text = str(x.get("text", "")).replace("\n", " ").strip()
        if not text:
            continue
        st, st_ms = _num(x, _START)
        du, du_ms = _num(x, _DUR)
        st = (st or 0.0) / (1000 if st_ms else 1)
        du = (du or 0.0) / (1000 if du_ms else 1)
        segs.append(Segment(st, du, text))
    return Transcript(segs, _language(item), "youtube-transcript.io") if segs else None


def _items_by_id(data, ids: list[str]) -> dict:
    """Map the response back to video ids, whether it is a list of objects or a dict keyed by id."""
    out = {}
    if isinstance(data, dict):
        for k in ("data", "results", "transcripts"):
            if isinstance(data.get(k), (list, dict)) and not any(i in data for i in ids):
                data = data[k]
                break
    if isinstance(data, dict):
        for i in ids:
            if i in data:
                out[i] = data[i]
    elif isinstance(data, list):
        for n, item in enumerate(data):
            vid = item.get("id") or item.get("videoId") or item.get("video_id") if isinstance(item, dict) else None
            if vid in ids:
                out[vid] = item
            elif vid is None and n < len(ids) and len(data) == len(ids):
                out[ids[n]] = item  # same order as requested
    return out


def fetch_many(ids: list[str], token: str | None = None, session: requests.Session | None = None,
               sleep=time.sleep) -> dict[str, Transcript | None]:
    token = token or os.environ.get("YT_TRANSCRIPT_IO_TOKEN", "")
    if not token:
        raise ServiceError("YT_TRANSCRIPT_IO_TOKEN is not set.", fatal=True)
    ids = list(dict.fromkeys(i for i in ids if i))
    result: dict[str, Transcript | None] = {}
    for b in range(0, len(ids), BATCH):
        chunk = ids[b:b + BATCH]
        for attempt in range(2):
            resp = (session or requests).post(URL, json={"ids": chunk}, timeout=120,
                                              headers={"Authorization": f"Basic {token}",
                                                       "Content-Type": "application/json"})
            if resp.status_code == 429 and attempt == 0:
                sleep(3)  # rate limit is 5 requests per 10 seconds
                continue
            break
        if resp.status_code in (401, 403):
            raise ServiceError("youtube-transcript.io didn't accept the token (check YT_TRANSCRIPT_IO_TOKEN, "
                               "and that your plan includes API access).", fatal=True)
        if resp.status_code == 402:
            raise ServiceError("youtube-transcript.io: out of credits for this month.", fatal=True)
        if resp.status_code != 200:
            raise ServiceError(f"youtube-transcript.io error {resp.status_code}: {resp.text[:200]}")
        try:
            data = resp.json()
        except ValueError:
            raise ServiceError(f"youtube-transcript.io sent an answer we couldn't read: {resp.text[:150]}")
        items = _items_by_id(data, chunk)
        if not items and data:
            # Answered, but in a layout we don't recognise: show a bit of it so the reader can be adjusted.
            raise ServiceError(f"youtube-transcript.io answered in an unexpected format: {resp.text[:150]}")
        for i in chunk:
            result[i] = parse_item(items[i]) if i in items else None
    return result


def make_service(token: str | None = None, session: requests.Session | None = None, sleep=time.sleep):
    """The list-of-ids -> {id: Transcript|None} function the scan calls when YouTube blocks us."""
    def service(ids: list[str]) -> dict[str, Transcript | None]:
        return fetch_many(ids, token=token, session=session, sleep=sleep)
    return service
