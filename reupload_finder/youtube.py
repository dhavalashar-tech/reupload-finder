"""YouTube Data API v3 calls: video details, search, channel stats. Tracks quota units spent."""
from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict

import requests

API_BASE = "https://www.googleapis.com/youtube/v3"

# Quota cost of each call, from Google's quota table.
COST = {"videos": 1, "channels": 1, "search": 100}

_ID_PATTERNS = [
    r"(?:v=|/shorts/|/embed/|/live/|youtu\.be/)([A-Za-z0-9_-]{11})",
    r"^([A-Za-z0-9_-]{11})$",
]


class YouTubeError(RuntimeError):
    pass


@dataclass
class Video:
    id: str
    title: str
    channel_id: str
    channel: str
    published_at: str  # ISO 8601, e.g. 2026-10-14T05:30:00Z
    description: str = ""
    tags: list[str] = field(default_factory=list)
    duration_s: int = 0
    views: int = 0
    thumbnail: str = ""
    subscribers: int | None = None
    language: str = ""

    @property
    def url(self) -> str:
        return f"https://www.youtube.com/watch?v={self.id}"

    def to_dict(self) -> dict:
        return asdict(self)


def extract_video_id(url_or_id: str) -> str:
    s = (url_or_id or "").strip()
    for pat in _ID_PATTERNS:
        m = re.search(pat, s)
        if m:
            return m.group(1)
    raise ValueError(f"Could not find a YouTube video id in: {url_or_id!r}")


def parse_duration(iso: str) -> int:
    """'PT1H2M3S' -> 3723 seconds."""
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m:
        return 0
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


def _best_thumb(thumbs: dict) -> str:
    for k in ("maxres", "standard", "high", "medium", "default"):
        if k in (thumbs or {}):
            return thumbs[k]["url"]
    return ""


class YouTubeClient:
    def __init__(self, api_key: str, session: requests.Session | None = None):
        if not api_key:
            raise YouTubeError("YOUTUBE_API_KEY is not set.")
        self.key = api_key
        self.session = session or requests.Session()
        self.units = 0  # quota units used by this client

    def _get(self, path: str, params: dict) -> dict:
        resp = self.session.get(f"{API_BASE}/{path}", params={**params, "key": self.key}, timeout=30)
        self.units += COST.get(path, 1)
        if resp.status_code != 200:
            try:
                err = resp.json()["error"]
                reason = (err.get("errors") or [{}])[0].get("reason", "")
                msg = f"{err.get('message')} ({reason})"
            except Exception:
                msg = resp.text[:300]
            if "quotaExceeded" in msg:
                raise YouTubeError("YouTube API daily quota is used up. Try again tomorrow or raise the quota in Google Cloud.")
            if "keyInvalid" in msg or "API key not valid" in msg:
                raise YouTubeError("The YouTube API key was not accepted. Check it in Secrets / .env.")
            raise YouTubeError(f"YouTube API error {resp.status_code}: {msg}")
        return resp.json()

    def videos(self, ids: list[str]) -> list[Video]:
        """Details for up to any number of ids (batched 50 per call, 1 unit each)."""
        out: list[Video] = []
        ids = list(dict.fromkeys(i for i in ids if i))
        for i in range(0, len(ids), 50):
            data = self._get("videos", {"part": "snippet,contentDetails,statistics", "id": ",".join(ids[i:i + 50]),
                                        "maxResults": 50})
            for it in data.get("items", []):
                sn, cd, st = it.get("snippet", {}), it.get("contentDetails", {}), it.get("statistics", {})
                out.append(Video(
                    id=it["id"], title=sn.get("title", ""), channel_id=sn.get("channelId", ""),
                    channel=sn.get("channelTitle", ""), published_at=sn.get("publishedAt", ""),
                    description=(sn.get("description") or "")[:3000], tags=sn.get("tags") or [],
                    duration_s=parse_duration(cd.get("duration", "")), views=int(st.get("viewCount", 0) or 0),
                    thumbnail=_best_thumb(sn.get("thumbnails", {})),
                    language=sn.get("defaultAudioLanguage") or sn.get("defaultLanguage") or "",
                ))
        return out

    def video(self, video_id: str) -> Video:
        vs = self.videos([video_id])
        if not vs:
            raise YouTubeError(f"Video {video_id} not found (it may be private or deleted).")
        return vs[0]

    def search(self, query: str, max_results: int = 25, relevance_language: str | None = None) -> list[str]:
        """Video ids for a search query. Costs 100 units per call."""
        params = {"part": "id", "q": query, "type": "video", "maxResults": min(max_results, 50), "safeSearch": "none"}
        if relevance_language:
            params["relevanceLanguage"] = relevance_language
        data = self._get("search", params)
        return [it["id"]["videoId"] for it in data.get("items", []) if it.get("id", {}).get("videoId")]

    def subscriber_counts(self, channel_ids: list[str]) -> dict[str, int | None]:
        out: dict[str, int | None] = {}
        ids = list(dict.fromkeys(i for i in channel_ids if i))
        for i in range(0, len(ids), 50):
            data = self._get("channels", {"part": "statistics", "id": ",".join(ids[i:i + 50]), "maxResults": 50})
            for it in data.get("items", []):
                st = it.get("statistics", {})
                out[it["id"]] = None if st.get("hiddenSubscriberCount") else int(st.get("subscriberCount", 0) or 0)
        return out
