"""The scan funnel.

  0. Understand the original: details, transcript, search plan (Claude)
  1. Find candidates: YouTube search with the title AND spoken phrases / translations
  2. Cheap filter: metadata + thumbnail (loose on purpose)
  3. Transcript match on the survivors
  4. Claude judges the top few (copy type, cross-language similarity, one-line explanation)
  5. Combine scores and rank. Upload dates are shown, never used to filter or score.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field, asdict
from datetime import date, datetime, timezone
from typing import Callable

from . import ai, textsim, thumbs
from .transcripts import BLOCKED, ERROR, NONE, OK, SKIPPED, Transcript, fetch_transcript
from .youtube import Video, YouTubeClient, extract_video_id

WEIGHTS = {"transcript": 0.5, "thumbnail": 0.3, "metadata": 0.2}
STEPS = [
    "Reading your video details",
    "Getting your transcript and planning searches",
    "Searching YouTube for candidates",
    "Comparing titles, details and thumbnails",
    "Comparing transcripts",
    "Checking the top matches with AI",
    "Ranking matches",
]


@dataclass
class ScanOptions:
    use_transcript: bool = True
    use_thumbnail: bool = True
    use_metadata: bool = True
    first_platform: str = "YouTube"
    first_date: str = ""  # YYYY-MM-DD, where the owner published first
    max_queries: int = 6
    results_per_query: int = 25
    keep_after_filter: int = 30
    judge_top: int = 10
    search_languages: str = "Hindi and English"
    transcript_top: int = 10  # fetch transcripts for this many candidates only (fewer requests, less blocking)
    transcript_delay: float = 1.0  # seconds between transcript requests
    exclude_channels: list[str] = field(default_factory=list)  # owner's other channels: names or UC... ids
    gemini_top: int = 5  # when YouTube blocks us, let Gemini transcribe up to this many candidates
    gemini_candidate_max_s: int = 900  # ...watching at most their first 15 minutes
    gemini_owner_max_s: int = 3 * 3600  # owner's video: up to 3 hours
    youtube_wait_s: float = 20  # longest wait for one caption request
    gemini_owner_wait_s: float = 300  # longest wait for Gemini on the owner's video
    compare_wait_s: float = 180  # whole "Comparing transcripts" step; then carry on with what was found


@dataclass
class Match:
    video: dict
    found_via: list[str]
    metadata: int | None = None
    thumbnail: int | None = None
    transcript: int | None = None  # word-overlap score; None = no transcript available
    transcript_ai: int | None = None  # Claude's estimate, counts translations
    share_of_candidate: int | None = None
    share_of_original: int | None = None
    overlaps: list[dict] = field(default_factory=list)
    copy_type: str = ""
    explanation: str = ""
    combined: int = 0
    band: str = "weak"
    days_vs_youtube: int | None = None  # negative = uploaded before the owner's YouTube upload
    days_vs_first: int | None = None  # vs the owner's first publish anywhere
    ai_likelihood: int | None = None  # Claude's overall copy likelihood; stands in when no transcript
    transcript_status: str = ""  # ok / none / blocked / error / skipped
    transcript_via: str = ""  # "youtube" captions or "gemini" (Gemini watched the video)

    @property
    def id(self) -> str:
        return self.video["id"]

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ScanResult:
    original: dict
    transcript_source: str
    first_platform: str
    first_date: str
    matches: list[Match]
    stats: dict
    created_at: str

    def to_dict(self) -> dict:
        return {**{k: v for k, v in asdict(self).items() if k != "matches"},
                "matches": [m.to_dict() for m in self.matches]}

    @classmethod
    def from_dict(cls, d: dict) -> "ScanResult":
        return cls(d["original"], d.get("transcript_source", ""), d.get("first_platform", ""), d.get("first_date", ""),
                   [Match(**m) for m in d["matches"]], d.get("stats", {}), d.get("created_at", ""))


@dataclass
class Deps:
    yt: YouTubeClient
    ai_client: object | None = None  # anthropic.Anthropic; None skips the Claude steps
    get_transcript: Callable = fetch_transcript  # returns (Transcript|None, status) or just Transcript|None
    load_image: Callable[[str], object] = thumbs.load_image
    sleep: Callable[[float], None] = time.sleep
    gemini: Callable | None = None  # (video_id, max_seconds) -> Transcript; used only when YouTube blocks us
    transcript_service: Callable | None = None  # ([ids]) -> {id: Transcript|None}; youtube-transcript.io


_PAID: dict[str, Transcript] = {}  # transcripts already paid for: a repeat scan must not spend credits again
_PAID_MAX = 1000


class _TooSlow(RuntimeError):
    pass


def _within(seconds: float, fn: Callable, *args):
    """fn(*args), but give up waiting after `seconds`."""
    box: dict = {}

    def work():
        try:
            box["value"] = fn(*args)
        except Exception as e:
            box["error"] = e
    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(max(0.0, seconds))
    if "error" in box:
        raise box["error"]
    if "value" not in box:
        raise _TooSlow("took too long, so it was skipped")
    return box["value"]


def _get_tr(deps: Deps, vid: str) -> tuple[Transcript | None, str]:
    r = deps.get_transcript(vid)
    if isinstance(r, tuple):
        return r
    return r, (OK if r else NONE)


def _day(iso: str) -> date | None:
    try:
        return date.fromisoformat((iso or "")[:10])
    except ValueError:
        return None


def band(score: int) -> str:
    return "strong" if score >= 70 else "possible" if score >= 45 else "weak"


def combine(m: Match, opts: ScanOptions) -> int:
    t = None
    if opts.use_transcript:
        vals = [v for v in (m.transcript, m.transcript_ai) if v is not None and v >= 0]
        t = max(vals) if vals else None
        if t is None and m.ai_likelihood is not None:
            t = m.ai_likelihood  # no transcript to compare: Claude's overall judgement takes its place
    parts = {"transcript": t, "thumbnail": m.thumbnail if opts.use_thumbnail else None,
             "metadata": m.metadata if opts.use_metadata else None}
    have = {k: v for k, v in parts.items() if v is not None}
    if not have:
        return 0
    score = sum(WEIGHTS[k] * v for k, v in have.items()) / sum(WEIGHTS[k] for k in have)
    # Any one very strong signal is itself evidence: an identical transcript or thumbnail shouldn't be
    # dragged down by a changed title.
    strong = [v for k, v in have.items() if k != "metadata"]
    if strong and len(have) > 1:
        score = max(score, 0.85 * max(strong))
    if m.copy_type == "same_topic_not_copy":
        score = min(score, 40)
    return round(score)


def scan(video_url_or_id: str, deps: Deps, opts: ScanOptions | None = None,
         owner_transcript: Transcript | None = None,
         progress: Callable[[int, str], None] | None = None) -> ScanResult:
    opts = opts or ScanOptions()
    say = progress or (lambda i, msg: None)
    usage = {"input_tokens": 0, "output_tokens": 0}

    def add_usage(u):
        for k in usage:
            usage[k] += u.get(k, 0)

    def fetch(video_id: str, wait: float) -> tuple[Transcript | None, str]:
        try:
            return _within(wait, _get_tr, deps, video_id)
        except _TooSlow:
            return None, ERROR

    # 0. The original
    say(0, STEPS[0])
    vid = extract_video_id(video_url_or_id)
    original = deps.yt.video(vid)
    say(1, STEPS[1])
    if owner_transcript is not None:
        tr, owner_status = owner_transcript, OK
    elif opts.use_transcript:
        tr, owner_status = fetch(vid, opts.youtube_wait_s)
    else:
        tr, owner_status = None, SKIPPED
    gem = {"used": 0, "owner": False, "errors": [], "off": deps.gemini is None}

    def via_gemini(video_id: str, seconds: int, wait: float) -> Transcript | None:
        if gem["off"]:
            return None
        try:
            t = _within(wait, deps.gemini, video_id, seconds)
        except Exception as e:  # GeminiError, network...
            gem["errors"].append(str(e)[:200])
            if isinstance(e, _TooSlow) or getattr(e, "quota", False) or getattr(e, "busy", False) or "API key" in str(e) \
                    or "available to your key" in str(e):
                gem["off"] = True  # every model is busy / no quota / bad key: don't make the user wait on each video
            return None
        gem["used"] += 1
        return t

    svc = {"used": 0, "owner": False, "errors": [], "off": deps.transcript_service is None, "cache": {}}

    def via_service(ids: list[str]) -> dict:
        """Ask youtube-transcript.io once for every id we don't have yet (it takes 50 per request)."""
        if not svc["off"]:
            svc["cache"].update({i: _PAID[i] for i in ids if i in _PAID and i not in svc["cache"]})
        ask = [i for i in ids if i not in svc["cache"]]
        if ask and not svc["off"]:
            try:
                got = deps.transcript_service(ask) or {}
            except Exception as e:  # ServiceError, network...
                svc["errors"].append(str(e)[:200])
                svc["off"] = svc["off"] or getattr(e, "fatal", False)
                got = {}
            for i in ask:
                svc["cache"][i] = got.get(i)
                if got.get(i) is not None:
                    svc["used"] += 1
                    if len(_PAID) >= _PAID_MAX:
                        _PAID.pop(next(iter(_PAID)))
                    _PAID[i] = got[i]
        return {i: svc["cache"].get(i) for i in ids}

    if opts.use_transcript and tr is None and owner_status in (BLOCKED, ERROR):
        n_err = len(svc["errors"])
        st = via_service([vid]).get(vid)
        if st and st.segments:
            tr, owner_status, svc["owner"] = st, OK, True
        elif not svc["off"] and len(svc["errors"]) == n_err:
            svc["errors"].append("youtube-transcript.io had no transcript for your video.")
    if opts.use_transcript and tr is None and owner_status in (BLOCKED, ERROR):
        cap = min(original.duration_s or opts.gemini_owner_max_s, opts.gemini_owner_max_s)
        gt = via_gemini(vid, cap, opts.gemini_owner_wait_s)
        if gt and gt.segments:
            tr, owner_status, gem["owner"] = gt, OK, True
    title_q = " ".join(textsim._clean_title(original.title).split()[:12]) or original.title
    queries: list[tuple[str, str, str | None]] = [(title_q, "title", None)]
    if deps.ai_client is not None and (tr or original.description):
        plan, u = ai.plan_search(original, tr.text if tr else "", deps.ai_client, opts.max_queries,
                                 opts.search_languages)
        add_usage(u)
        for q in plan:
            if q.q.strip().lower() != title_q.lower():
                queries.append((q.q, q.why or "phrase", q.language or None))
    queries = queries[: opts.max_queries + 1]

    # 1. Candidates
    say(2, STEPS[2])
    found: dict[str, list[str]] = {}
    for q, why, lang in queries:
        for cid in deps.yt.search(q, opts.results_per_query, lang):
            if cid != vid:
                found.setdefault(cid, []).append(why)
    excl = {x.strip().lower().lstrip("@") for x in opts.exclude_channels if x.strip()}
    cands, n_excluded = [], 0
    for v in deps.yt.videos(list(found)):
        if v.channel_id == original.channel_id:
            continue
        if excl and (v.channel.strip().lower().lstrip("@") in excl or v.channel_id.lower() in excl):
            n_excluded += 1
            continue
        cands.append(v)

    # 2. Cheap filter
    say(3, STEPS[3])
    orig_img = deps.load_image(original.thumbnail) if opts.use_thumbnail else None
    matches: list[Match] = []
    for v in cands:
        m = Match(video=v.to_dict(), found_via=found.get(v.id, []))
        m.metadata = textsim.metadata_score(original, v)
        if opts.use_thumbnail and orig_img is not None:
            m.thumbnail = thumbs.similarity(orig_img, deps.load_image(v.thumbnail))
        matches.append(m)
    def prelim(m: Match) -> int:
        return max(m.metadata or 0, m.thumbnail or 0)
    # Keep anything found through a spoken phrase: a copy with a new title and thumbnail scores low here.
    keep = [m for m in matches if prelim(m) >= 35 or any(w != "title" for w in m.found_via)]
    keep.sort(key=prelim, reverse=True)
    keep = keep[: opts.keep_after_filter]
    subs = deps.yt.subscriber_counts([m.video["channel_id"] for m in keep]) if keep else {}
    for m in keep:
        m.video["subscribers"] = subs.get(m.video["channel_id"])

    # 3. Transcripts: only the most promising candidates, spaced out, and stop early if YouTube blocks us
    say(4, STEPS[4])
    cand_text: dict[str, str] = {}
    counts = {OK: 0, NONE: 0, BLOCKED: 0, ERROR: 0}
    tried = 0
    if opts.use_transcript and tr:
        def promise(m: Match) -> int:
            # Spoken-phrase hits and short videos (likely clips) are where a transcript matters most.
            short = 0 < (m.video.get("duration_s") or 0) < max(120, original.duration_s // 2)
            return prelim(m) + (30 if any(w != "title" for w in m.found_via) else 0) + (15 if short else 0)
        order = sorted(keep, key=promise, reverse=True)
        blocked_streak = 0
        top_ids = [m.id for m in order[: opts.transcript_top]]
        deadline = time.monotonic() + opts.compare_wait_s
        for n, m in enumerate(order):
            left = deadline - time.monotonic()
            if n >= opts.transcript_top or left <= 0:
                m.transcript_status = SKIPPED
                continue
            say(4, f"{STEPS[4]} ({n + 1} of {len(top_ids)})")
            if blocked_streak >= 2:
                ct, status = None, BLOCKED  # YouTube is refusing this server: don't keep knocking
            else:
                if tried and opts.transcript_delay:
                    deps.sleep(opts.transcript_delay)
                tried += 1
                ct, status = fetch(m.id, min(opts.youtube_wait_s, left))
                blocked_streak = blocked_streak + 1 if status == BLOCKED else 0
            via = "youtube" if ct else ""
            if status in (BLOCKED, ERROR):
                st = via_service(top_ids).get(m.id)  # first time: one request for all top candidates
                if st is not None:
                    ct, status, via = st, (OK if st.segments else NONE), "service"
            if status in (BLOCKED, ERROR) and gem["used"] - gem["owner"] < opts.gemini_top:
                dur = int(m.video.get("duration_s") or opts.gemini_candidate_max_s)
                gt = via_gemini(m.id, min(dur, opts.gemini_candidate_max_s), deadline - time.monotonic())
                if gt is not None:
                    ct, status, via = gt, (OK if gt.segments else NONE), "gemini"
            m.transcript_status, m.transcript_via = status, via
            counts[status] = counts.get(status, 0) + 1
            if ct and ct.segments:
                cand_text[m.id] = ct.text
                tm = textsim.transcript_match(tr, ct)
                m.transcript, m.share_of_candidate, m.share_of_original = tm.score, tm.share_of_candidate, tm.share_of_original
                m.overlaps = [o.to_dict() for o in sorted(tm.overlaps[:5], key=lambda o: o.orig_start)]  # 5 biggest, in time order
    else:
        for m in keep:
            m.transcript_status = SKIPPED if not opts.use_transcript else owner_status
    n_tr = counts[OK]

    # 4. AI judgement on the top few
    say(5, STEPS[5])
    for m in keep:
        m.combined = combine(m, opts)
    keep.sort(key=lambda m: m.combined, reverse=True)
    top = keep[: opts.judge_top]
    judged = 0
    if deps.ai_client is not None and top:
        payload = [{"cid": f"k{i}", "title": m.video["title"], "channel": m.video["channel"],
                    "description": m.video["description"][:500], "duration_s": m.video["duration_s"],
                    "transcript": cand_text.get(m.id), "transcript_status": m.transcript_status,
                    "scores": {"metadata": m.metadata, "thumbnail": m.thumbnail, "transcript_words": m.transcript}}
                   for i, m in enumerate(top)]
        verdicts, u = ai.judge(original, tr.text if tr else "", payload, deps.ai_client)
        add_usage(u)
        for i, m in enumerate(top):
            v = verdicts.get(f"k{i}")
            if v:
                judged += 1
                m.copy_type, m.explanation = v.copy_type, v.explanation
                m.transcript_ai = v.transcript_similarity if (v.transcript_similarity >= 0 and m.id in cand_text) else None
                m.ai_likelihood = max(0, min(100, v.copy_likelihood))

    # 5. Final scores. Dates are informational only.
    say(6, STEPS[6])
    yt_day, first_day = _day(original.published_at), _day(opts.first_date)
    for m in keep:
        m.combined = combine(m, opts)
        m.band = band(m.combined)
        d = _day(m.video["published_at"])
        if d and yt_day:
            m.days_vs_youtube = (d - yt_day).days
        if d and first_day:
            m.days_vs_first = (d - first_day).days
    keep.sort(key=lambda m: m.combined, reverse=True)

    return ScanResult(
        original=original.to_dict(),
        transcript_source=tr.source if tr else "none",
        first_platform=opts.first_platform,
        first_date=opts.first_date or (original.published_at or "")[:10],
        matches=keep,
        stats={"queries": [q for q, _, _ in queries], "candidates_found": len(cands), "after_filter": len(keep),
               "transcripts_found": n_tr, "judged": judged, "excluded": n_excluded,
               "gemini": {"used": gem["used"], "owner": gem["owner"], "errors": gem["errors"][:3]},
               "service": {"used": svc["used"], "owner": svc["owner"], "errors": svc["errors"][:3]},
               "transcripts": {"owner": owner_status, "tried": tried,
                               **counts, "limit": opts.transcript_top}, "quota_units": deps.yt.units, "ai_usage": usage},
        created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )
