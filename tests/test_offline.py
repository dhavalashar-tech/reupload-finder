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
    deps = pipeline.Deps(yt=W.fake_youtube(), ai_client=W.fake_claude(), get_transcript=kw.pop("get_transcript", W.get_transcript),
                         load_image=W.load_image, sleep=SLEEPS.append)
    opts = pipeline.ScanOptions(first_platform="Instagram", first_date="2026-10-10", **kw)
    steps = []
    res = pipeline.scan("https://youtu.be/orig0000001", deps, opts, progress=lambda i, m: steps.append(i))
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
    assert steps == list(range(len(pipeline.STEPS)))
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
    test_case_summary()
    if "--write-sample" in sys.argv:
        write_sample(res)
    print("ALL OK")
