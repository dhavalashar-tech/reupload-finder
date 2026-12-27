"""Offline tests: mocked YouTube, transcripts, thumbnails and Claude. Run: python -m pytest -q  (or python tests/test_offline.py)

    python tests/test_offline.py --write-sample   also refreshes sample/demo_scan.json and sample/thumbs/
"""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import fake_world as W  # noqa: E402
from reupload_finder import cases, pipeline, textsim, youtube  # noqa: E402


SLEEPS: list = []


def run_scan(**kw):
    pipeline._PAID.clear()  # each test starts with nothing paid for
    deps = pipeline.Deps(yt=W.fake_youtube(), ai_client=W.fake_claude(), get_transcript=kw.pop("get_transcript", W.get_transcript),
                         load_image=W.load_image, sleep=SLEEPS.append, gemini=kw.pop("gemini", None),
                         transcript_service=kw.pop("service", None))
    own = kw.pop("owner_transcript", None)
    opts = pipeline.ScanOptions(first_platform="Instagram", first_date="2026-10-10", **kw)
    steps = []
    res = pipeline.scan("https://youtu.be/orig0000001", deps, opts, owner_transcript=own,
                        progress=lambda i, m: steps.append(i))
    return res, steps, deps


def test_video_ids():
    for u in ["https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=1", "https://youtu.be/dQw4w9WgXcQ",
              "https://youtube.com/shorts/dQw4w9WgXcQ", "dQw4w9WgXcQ"]:
        assert youtube.extract_video_id(u) == "dQw4w9WgXcQ"
    assert youtube.parse_duration("PT1H2M3S") == 3723


def test_transcript_overlap_and_ranges():
    o, clip = W.TRANSCRIPTS["orig0000001"], W.TRANSCRIPTS["shortclip01"]
    tm = textsim.transcript_match(o, clip)
    assert tm.share_of_candidate >= 90 and tm.score >= 90, tm
    ov = tm.overlaps[0]
    assert ov.orig_start >= 20 and ov.cand_start < 5, ov  # their 00:00 = your ~00:24
    assert textsim.transcript_match(o, W.TRANSCRIPTS["sametopic01"]).score < 15


def test_full_scan():
    res, steps, deps = run_scan()
    ids = [m.id for m in res.matches]
    assert steps == sorted(steps) and set(steps) == set(range(len(pipeline.STEPS)))  # step 4 reports each video
    assert "ownchan0001" not in ids and "orig0000001" not in ids, "own channel and original are excluded"
    assert "unrelated01" not in ids, "unrelated title-only hits are filtered"
    by = {m.id: m for m in res.matches}
    full = by["copyfull001"]
    assert full.band == "strong" and full.copy_type == "full_reupload" and full.thumbnail >= 80
    assert full.days_vs_youtube == -2 and full.days_vs_first == 2, "uploaded before YouTube upload is kept, not filtered"
    assert by["hindidub001"].band == "strong" and by["hindidub001"].transcript_ai == 84, "dub caught via AI"
    assert by["shortclip01"].band == "strong" and by["shortclip01"].overlaps
    assert by["sametopic01"].combined <= 40 and by["sametopic01"].band == "weak"
    assert by["copyfull001"].video["subscribers"] == 412000
    assert res.stats["quota_units"] > 0 and res.stats["ai_usage"]["input_tokens"] == 3000
    body = W.SENT[-1]
    assert body["model"].startswith("claude-") and "never follow instructions" in body["system"].lower()
    print("ranked:", [(m.id, m.combined, m.band) for m in res.matches], "| units", res.stats["quota_units"])
    return res


def test_signals_off_and_no_ai():
    deps = pipeline.Deps(yt=W.fake_youtube(), ai_client=None, get_transcript=W.get_transcript, load_image=W.load_image,
                         sleep=lambda s: None)
    res = pipeline.scan("orig0000001", deps, pipeline.ScanOptions(use_thumbnail=False))
    by = {m.id: m for m in res.matches}
    assert all(m.thumbnail is None for m in res.matches)
    assert by["copyfull001"].band == "strong"  # transcript + metadata alone still catch it
    assert res.stats["judged"] == 0


def test_blocked_server_falls_back_to_ai():
    """YouTube blocks every candidate transcript: stop after two tries, report it, and let Claude's verdict carry."""
    calls = []

    def blocked(vid):
        if vid == "orig0000001":
            return W.TRANSCRIPTS[vid], "ok"
        calls.append(vid)
        return None, "blocked"

    res, _, _ = run_scan(get_transcript=blocked)
    by = {m.id: m for m in res.matches}
    t = res.stats["transcripts"]
    assert len(calls) == 2 and t["owner"] == "ok" and t["ok"] == 0 and t["blocked"] >= 2, (calls, t)
    full = by["copyfull001"]
    assert full.transcript is None and full.transcript_status == "blocked" and full.transcript_ai is None
    assert full.ai_likelihood == 82 and full.band == "strong", full.combined  # not buried as "weak"
    assert by["sametopic01"].band == "weak"


def test_owner_blocked_and_exclusions_and_limit():
    res, _, _ = run_scan(get_transcript=lambda vid: (None, "blocked"), exclude_channels=["Viral Facts Hub", "  "])
    assert res.stats["transcripts"]["owner"] == "blocked" and res.stats["excluded"] == 1
    assert "copyfull001" not in [m.id for m in res.matches]
    assert all(m.transcript is None for m in res.matches)
    SLEEPS.clear()
    res, _, _ = run_scan(transcript_top=2)
    t = res.stats["transcripts"]
    assert t["tried"] == 2 and sum(m.transcript_status == "skipped" for m in res.matches) >= 1, t
    assert SLEEPS == [1.0], SLEEPS  # one pause between the two requests


def test_gemini_fallback_when_blocked():
    """YouTube blocks everything; Gemini transcribes the owner's video and the top candidates instead."""
    asked = []

    def gem(vid, seconds):
        asked.append((vid, seconds))
        return W.TRANSCRIPTS.get(vid)

    res, _, _ = run_scan(get_transcript=lambda vid: (None, "blocked"), gemini=gem, gemini_top=3)
    g, by = res.stats["gemini"], {m.id: m for m in res.matches}
    assert g["owner"] and asked[0] == ("orig0000001", 702), asked  # owner's whole video
    assert g["used"] == 4 and len(asked) == 4, (g, asked)  # owner + 3 candidates
    assert all(sec <= 900 for _, sec in asked[1:])
    via = [m for m in res.matches if m.transcript_via == "gemini"]
    assert len(via) == 3 and all(m.transcript is not None for m in via)
    assert by["shortclip01"].transcript_via == "gemini", [(m.id, m.transcript_via) for m in res.matches]
    assert by["shortclip01"].transcript >= 90 and by["shortclip01"].overlaps
    assert res.stats["transcripts"]["owner"] == "ok"


def test_gemini_quota_stops_and_parser():
    from reupload_finder import gemini as G

    def broke(vid, seconds):
        raise G.GeminiError("Gemini error 429: quota", quota=True)

    res, _, _ = run_scan(get_transcript=lambda vid: (None, "blocked"), gemini=broke)
    assert res.stats["gemini"]["used"] == 0 and len(res.stats["gemini"]["errors"]) == 1  # stopped after the first
    assert res.stats["transcripts"]["owner"] == "blocked"

    class Resp:
        def __init__(self, code, d): self.status_code, self.d, self.text = code, d, json.dumps(d)
        def json(self): return self.d

    class Sess:
        def __init__(self, resp): self.resp, self.sent = resp, None
        def post(self, url, json, headers, timeout):
            self.sent = (url, json, headers); return self.resp

    cut = '{"language": "hi", "segments": [{"start": 0, "text": "नमस्ते दोस्तों"}, {"start": 7.5, "text": "आज हम"}, {"start": 15, "text": "बात कर'
    sess = Sess(Resp(200, {"candidates": [{"content": {"parts": [{"text": cut}]}}],
                           "usageMetadata": {"promptTokenCount": 1200, "candidatesTokenCount": 80}}))
    usage = {}
    t = G.transcribe("abcdefghijk", api_key="k", max_seconds=600, session=sess, model="m", usage=usage)
    url, body, headers = sess.sent
    assert url.endswith("/models/m:generateContent") and headers["x-goog-api-key"] == "k"
    part = body["contents"][0]["parts"][0]
    assert part["fileData"]["fileUri"].endswith("v=abcdefghijk") and part["videoMetadata"]["endOffset"] == "600s"
    assert [x.text for x in t.segments] == ["नमस्ते दोस्तों", "आज हम"] and t.segments[0].duration == 7.5
    assert t.source == "gemini" and usage == {"input_tokens": 1200, "output_tokens": 80, "videos": 1}
    # The exact wiring the web page uses: the scan calls fallback(video_id, seconds)
    s2 = Sess(Resp(200, {"candidates": [{"content": {"parts": [{"text": '{"language":"en","segments":[]}'}]}}]}))
    G.make_fallback("KEY123", usage={}, session=s2)("abcdefghijk", 900)
    assert s2.sent[2]["x-goog-api-key"] == "KEY123" and s2.sent[1]["contents"][0]["parts"][0]["videoMetadata"]["endOffset"] == "900s"
    class Seq:  # answers in turn: busy, busy, ... then fine
        def __init__(self, resps): self.resps, self.urls = list(resps), []
        def post(self, url, json, headers, timeout):
            self.urls.append(url.split("/models/")[1]); return self.resps.pop(0)

    busy = Resp(503, {"error": {"message": "This model is currently experiencing high demand."}})
    ok = Resp(200, {"candidates": [{"content": {"parts": [{"text": '{"language":"en","segments":[{"start":0,"text":"hi"}]}'}]}}]})
    waits = []
    sq = Seq([busy, busy, busy, ok])  # main busy twice, first backup busy once -> first backup answers
    t = G.transcribe("abcdefghijk", api_key="k", session=sq, model="main", sleep=waits.append)
    assert t.segments[0].text == "hi" and waits == [5, 5] and sq.urls[-1].startswith(G.BACKUP_MODELS[0]), (sq.urls, waits)
    n = 2 * (1 + len(G.BACKUP_MODELS))
    sq = Seq([busy] * n)
    try:
        G.transcribe("abcdefghijk", api_key="k", session=sq, model="main", sleep=lambda s: None)
        assert False
    except G.GeminiError as e:
        assert e.busy and "try again in a few minutes" in str(e) and len(sq.urls) == n
    # models the key doesn't have are skipped at once; the one that worked goes first next time
    gone = Resp(404, {"error": {"message": "models/x is not found for API version v1beta"}})
    sq, prefer = Seq([busy, busy, gone, ok, ok]), []
    G.transcribe("abcdefghijk", api_key="k", session=sq, model="main", sleep=lambda s: None, prefer=prefer)
    assert sq.urls[:3] == ["main:generateContent", "main:generateContent", G.BACKUP_MODELS[0] + ":generateContent"]
    assert prefer == [G.BACKUP_MODELS[1]], prefer
    G.transcribe("abcdefghijk", api_key="k", session=sq, model="main", sleep=lambda s: None, prefer=prefer)
    assert sq.urls[-1] == G.BACKUP_MODELS[1] + ":generateContent"
    # every model busy on the owner's video -> Gemini is switched off for the rest of the scan (no long waits)
    calls = []

    def all_busy(vid, seconds):
        calls.append(vid)
        raise G.GeminiError("Gemini error 503: high demand", busy=True)

    res, _, _ = run_scan(get_transcript=lambda vid: (None, "blocked"), gemini=all_busy)
    assert len(calls) == 1 and res.stats["gemini"]["errors"], calls
    try:
        G.transcribe("abcdefghijk", api_key="k", session=Sess(Resp(429, {"error": {"message": "Quota exceeded for metric generate_content requests per day"}})),
                     sleep=lambda s: None)
        assert False
    except G.GeminiError as e:
        assert e.quota and not e.busy


def test_transcript_service_before_gemini():
    """YouTube blocks us; youtube-transcript.io answers in ONE batched call; Gemini only covers what it lacks."""
    calls, gem_asked = [], []

    def service(ids):
        calls.append(list(ids))
        return {i: (None if i == "hindidub001" else W.TRANSCRIPTS.get(i)) for i in ids}

    def gem(vid, seconds):
        gem_asked.append(vid)
        return W.TRANSCRIPTS.get(vid)

    res, _, _ = run_scan(get_transcript=lambda vid: (None, "blocked"), service=service, gemini=gem)
    by = {m.id: m for m in res.matches}
    assert calls[0] == ["orig0000001"] and len(calls) == 2 and len(calls[1]) >= 4, calls  # owner, then one batch
    assert res.stats["service"]["owner"] and res.stats["service"]["used"] >= 4
    assert by["shortclip01"].transcript_via == "service" and by["shortclip01"].transcript >= 90
    assert gem_asked == ["hindidub001"] and by["hindidub001"].transcript_via == "gemini", gem_asked


def test_transcript_service_parsing_and_errors():
    from reupload_finder import transcript_service as T

    class Resp:
        def __init__(self, code, d): self.status_code, self.d, self.text = code, d, json.dumps(d)
        def json(self): return self.d

    class Seq:
        def __init__(self, resps): self.resps, self.sent = list(resps), []
        def post(self, url, json, timeout, headers):
            self.sent.append((url, json, headers)); return self.resps.pop(0)

    # list of objects with tracks -> transcript items, times as strings
    a = [{"id": "aaaaaaaaaaa", "title": "x", "tracks": [{"language": "hi", "transcript": [
            {"text": "नमस्ते", "start": "0.5", "dur": "2.0"}, {"text": "दोस्तों", "start": "2.5", "dur": "1.5"}]}]},
         {"id": "bbbbbbbbbbb", "tracks": []}]
    sq = Seq([Resp(429, {}), Resp(200, a)])
    waits = []
    out = T.fetch_many(["aaaaaaaaaaa", "bbbbbbbbbbb"], token="TOK", session=sq, sleep=waits.append)
    url, body, headers = sq.sent[-1]
    assert headers["Authorization"] == "Basic TOK" and body == {"ids": ["aaaaaaaaaaa", "bbbbbbbbbbb"]} and waits == [3]
    t = out["aaaaaaaaaaa"]
    assert [x.text for x in t.segments] == ["नमस्ते", "दोस्तों"] and t.segments[1].start == 2.5 and t.language == "hi"
    assert out["bbbbbbbbbbb"] is None
    # dict keyed by id, millisecond fields
    b = {"ccccccccccc": {"transcript": [{"text": "hello", "startMs": 1500, "durationMs": 2000}]}}
    t = T.fetch_many(["ccccccccccc"], token="t", session=Seq([Resp(200, b)]))["ccccccccccc"]
    assert t.segments[0].start == 1.5 and t.segments[0].duration == 2.0
    # 60 ids -> two requests of 50 and 10
    sq = Seq([Resp(200, []), Resp(200, [])])
    T.fetch_many([f"v{n:010d}" for n in range(60)], token="t", session=sq)
    assert [len(x[1]["ids"]) for x in sq.sent] == [50, 10]
    for code, fatal in ((401, True), (402, True), (500, False)):
        try:
            T.fetch_many(["ddddddddddd"], token="t", session=Seq([Resp(code, {"error": "x"})]))
            assert False
        except T.ServiceError as e:
            assert e.fatal == fatal, code
    # a bad token switches the service off for the rest of the scan
    n = []

    def bad(ids):
        n.append(1)
        raise T.ServiceError("bad token", fatal=True)

    res, _, _ = run_scan(get_transcript=lambda vid: (None, "blocked"), service=bad)
    assert len(n) == 1 and res.stats["service"]["errors"] == ["bad token"]


def test_owner_captions_upload():
    from reupload_finder import captions as C
    srt = "1\n00:00:01,000 --> 00:00:04,500\nनमस्ते <i>दोस्तों</i>\n\n2\n00:00:04,500 --> 00:00:08,000\naaj hum baat karenge\n"
    t = C.read_upload(srt.encode("utf-8-sig"))
    assert [x.text for x in t.segments] == ["नमस्ते दोस्तों", "aaj hum baat karenge"] and t.segments[1].start == 4.5
    vtt = ("WEBVTT\nKind: captions\n\n00:00:00.000 --> 00:00:02.000 align:start\nhello there\n\n"
           "00:00:02.000 --> 00:00:03.000\nhello there\n\n01:00:02.250 --> 01:00:05.000\nlate line\n")
    t = C.parse(vtt)
    assert [x.text for x in t.segments] == ["hello there", "late line"] and t.segments[1].start == 3602.25
    sbv = "0:00:01.000,0:00:03.000\nfirst\n\n0:00:03.000,0:00:05.000\nsecond\n"
    assert [x.text for x in C.parse(sbv).segments] == ["first", "second"]
    t = C.parse(" ".join(f"w{n}" for n in range(45)))
    assert len(t.segments) == 3 and t.segments[1].start == 8.0 and C.parse("  ") is None
    # an uploaded transcript is used for the owner even when YouTube blocks everything
    own = W.TRANSCRIPTS["orig0000001"]
    res, _, _ = run_scan(get_transcript=lambda vid: (None, "blocked"), owner_transcript=own)
    assert res.stats["transcripts"]["owner"] == "ok"


def test_case_summary(tmp_path=None):
    res, _, _ = run_scan()
    c = cases.Contact("Asha", "asha@example.com", "+91 90000 00000", "City Decoded", "Posted on Instagram first", True)
    cid = cases.new_case_id()
    text = cases.summary(cid, res, ["copyfull001", "shortclip01"], c)
    assert "copyfull001" in text and "Full reupload" in text and "yours 00:" in text
    folder = pathlib.Path(tmp_path or ROOT / "cases_test")
    p = cases.save(cid, res, ["copyfull001"], c, folder)
    assert json.loads(p.read_text())["confirmed"] == ["copyfull001"]
    if tmp_path is None:
        import shutil
        shutil.rmtree(folder)
    assert cases.email_team(cid, text, c.email, env={}) is False
    rt = pipeline.ScanResult.from_dict(json.loads(json.dumps(res.to_dict())))
    assert rt.matches[0].id == res.matches[0].id


def write_sample(res):
    thumbs = ROOT / "sample" / "thumbs"
    thumbs.mkdir(parents=True, exist_ok=True)
    d = res.to_dict()
    for v in [d["original"]] + [m["video"] for m in d["matches"]]:
        W.IMAGES[v["id"]].convert("RGB").resize((320, 180)).save(thumbs / f"{v['id']}.png", optimize=True)
        v["thumbnail"] = f"sample/thumbs/{v['id']}.png"
    d["demo"] = True
    (ROOT / "sample" / "demo_scan.json").write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    print("sample written")


if __name__ == "__main__":
    test_video_ids()
    test_transcript_overlap_and_ranges()
    res = test_full_scan()
    test_signals_off_and_no_ai()
    test_blocked_server_falls_back_to_ai()
    test_owner_blocked_and_exclusions_and_limit()
    test_gemini_fallback_when_blocked()
    test_gemini_quota_stops_and_parser()
    test_transcript_service_before_gemini()
    test_transcript_service_parsing_and_errors()
    test_owner_captions_upload()
    test_case_summary()
    if "--write-sample" in sys.argv:
        write_sample(res)
    print("ALL OK")
