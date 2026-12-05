"""Command line entry point.

    python -m reupload_finder "https://www.youtube.com/watch?v=VIDEO_ID"
    python -m reupload_finder VIDEO_ID --first-platform Instagram --first-date 2026-10-12 --json scan.json
    python -m reupload_finder --demo        # prints the bundled example scan, needs no keys
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import pipeline
from .ai import COPY_LABEL
from .textsim import fmt_time
from .youtube import YouTubeClient, YouTubeError

HERE = Path(__file__).resolve().parent.parent


def _load_env() -> None:
    try:
        from dotenv import load_dotenv
        load_dotenv(HERE / ".env")
    except ImportError:
        pass


def print_result(res: pipeline.ScanResult) -> None:
    o = res.original
    print(f"\nOriginal: {o['title']}  ({o['channel']}, YouTube {o['published_at'][:10]})")
    print(f"Checked {res.stats.get('candidates_found', 0)} videos, {len(res.matches)} kept, "
          f"{res.stats.get('quota_units', 0)} YouTube units used.")
    t = res.stats.get("transcripts") or {}
    if t:
        print(f"Transcripts: yours {t.get('owner')}; compared {t.get('ok', 0)} of {t.get('tried', 0)} tried"
              + (f", {t['blocked']} BLOCKED by YouTube" if t.get("blocked") else "") + "\n")
    for m in res.matches:
        v = m.video
        when = "" if m.days_vs_youtube is None else (f"{-m.days_vs_youtube}d BEFORE your YouTube upload"
                                                     if m.days_vs_youtube < 0 else f"{m.days_vs_youtube}d after your YouTube upload")
        print(f"{m.combined:3d}% {m.band.upper():8s} {COPY_LABEL.get(m.copy_type, ''):20s} {v['title'][:60]}")
        print(f"      {v['channel']} · https://www.youtube.com/watch?v={v['id']} · {when}")
        sig = [f"{k} {x}%" for k, x in (("transcript", m.transcript), ("ai-transcript", m.transcript_ai),
                                         ("ai-check", m.ai_likelihood),
                                         ("thumbnail", m.thumbnail), ("details", m.metadata)) if x is not None]
        print("      " + ", ".join(sig))
        for ov in m.overlaps[:3]:
            print(f"      yours {fmt_time(ov['orig_start'])}-{fmt_time(ov['orig_end'])} = "
                  f"theirs {fmt_time(ov['cand_start'])}-{fmt_time(ov['cand_end'])}")
        if m.explanation:
            print(f"      {m.explanation}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="reupload_finder", description="Find reuploads of a YouTube video.")
    ap.add_argument("video", nargs="?", help="YouTube URL or 11-character video id")
    ap.add_argument("--first-platform", default="YouTube")
    ap.add_argument("--first-date", default="", help="YYYY-MM-DD you first published it anywhere")
    ap.add_argument("--no-transcript", action="store_true")
    ap.add_argument("--no-thumbnail", action="store_true")
    ap.add_argument("--no-metadata", action="store_true")
    ap.add_argument("--queries", type=int, default=6, help="Search queries besides the title (100 units each)")
    ap.add_argument("--languages", default="Hindi and English", help="Languages to search in")
    ap.add_argument("--exclude", default="", help="Your other channels to skip, comma separated")
    ap.add_argument("--json", help="Save the full scan as JSON to this path")
    ap.add_argument("--demo", action="store_true", help="Show the bundled example scan (no API calls)")
    args = ap.parse_args(argv)
    _load_env()

    if args.demo:
        res = pipeline.ScanResult.from_dict(json.loads((HERE / "sample" / "demo_scan.json").read_text(encoding="utf-8")))
        print("Example only: invented video and invented copies.")
        print_result(res)
        return 0
    if not args.video:
        ap.error("give a video URL, or use --demo")
    yt_key = os.environ.get("YOUTUBE_API_KEY")
    if not yt_key:
        print("YOUTUBE_API_KEY is not set. Add it to .env (see README).", file=sys.stderr)
        return 2
    ai_client = None
    if os.environ.get("ANTHROPIC_API_KEY"):
        import anthropic
        ai_client = anthropic.Anthropic()
    else:
        print("No ANTHROPIC_API_KEY: title search only, no AI verdicts.", file=sys.stderr)
    opts = pipeline.ScanOptions(not args.no_transcript, not args.no_thumbnail, not args.no_metadata,
                                args.first_platform, args.first_date, max_queries=args.queries,
                                search_languages=args.languages,
                                exclude_channels=[x for x in args.exclude.split(",") if x.strip()])
    try:
        res = pipeline.scan(args.video, pipeline.Deps(yt=YouTubeClient(yt_key), ai_client=ai_client), opts,
                            progress=lambda i, msg: print(f"[{i + 1}/{len(pipeline.STEPS)}] {msg}",
                                                                                     file=sys.stderr))
    except (ValueError, YouTubeError, RuntimeError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    print_result(res)
    if args.json:
        Path(args.json).write_text(json.dumps(res.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nSaved {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
