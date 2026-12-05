"""Turn the matches an owner confirmed into a Ping Shield case: summary text, JSON file, optional email."""
from __future__ import annotations

import csv
import io
import json
import os
import secrets
import smtplib
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path

from .ai import COPY_LABEL
from .pipeline import ScanResult
from .textsim import fmt_time


@dataclass
class Contact:
    name: str
    email: str
    phone: str = ""
    channel: str = ""
    note: str = ""
    owns_rights: bool = False


def new_case_id() -> str:
    return "PS-" + datetime.now(timezone.utc).strftime("%y%m%d") + "-" + secrets.token_hex(3).upper()


def summary(case_id: str, result: ScanResult, confirmed: list[str], contact: Contact) -> str:
    o = result.original
    lines = [
        f"Ping Shield case {case_id}",
        f"Owner: {contact.name} ({contact.channel or 'channel not given'})",
        f"Email: {contact.email}   Phone: {contact.phone or '-'}",
        f"Rights confirmed by owner: {'yes' if contact.owns_rights else 'NO'}",
        "",
        f"Original: {o['title']}",
        f"https://www.youtube.com/watch?v={o['id']}  (YouTube {o['published_at'][:10]})",
        f"First published: {result.first_platform}, {result.first_date}",
        "",
        "Confirmed copies:",
    ]
    by_id = {m.id: m for m in result.matches}
    for i, mid in enumerate(confirmed, 1):
        m = by_id.get(mid)
        if not m:
            continue
        v = m.video
        sig = ", ".join(f"{k} {val}%" for k, val in
                        (("transcript", m.transcript if m.transcript is not None else m.transcript_ai),
                         ("thumbnail", m.thumbnail), ("details", m.metadata)) if val is not None)
        lines.append(f"{i}. [{COPY_LABEL.get(m.copy_type, 'Match')}] {v['title']} — {v['channel']}")
        lines.append(f"   https://www.youtube.com/watch?v={v['id']}  uploaded {v['published_at'][:10]}, "
                     f"{v['views']:,} views — {m.combined}% match ({sig})")
        for ov in m.overlaps[:3]:
            lines.append(f"   yours {fmt_time(ov['orig_start'])}–{fmt_time(ov['orig_end'])} = "
                         f"theirs {fmt_time(ov['cand_start'])}–{fmt_time(ov['cand_end'])}")
        if m.explanation:
            lines.append(f"   {m.explanation}")
    if contact.note:
        lines += ["", f"Owner's note: {contact.note}"]
    return "\n".join(lines)


def save(case_id: str, result: ScanResult, confirmed: list[str], contact: Contact,
         folder: str | Path = "cases") -> Path:
    path = Path(folder)
    path.mkdir(parents=True, exist_ok=True)
    out = path / f"{case_id}.json"
    out.write_text(json.dumps({
        "case_id": case_id, "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "contact": asdict(contact), "confirmed": confirmed, "scan": result.to_dict(),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def _copied(m) -> str:
    return "; ".join(f"{fmt_time(o['orig_start'])}-{fmt_time(o['orig_end'])}"
                     for o in sorted(m.overlaps, key=lambda o: o["orig_start"]))


def _transcript(m):
    vals = [v for v in (m.transcript, m.transcript_ai) if v is not None and v >= 0]
    return max(vals) if vals else ""


def results_csv(result: ScanResult, decisions: dict[str, str] | None = None) -> str:
    """Creator download: every match with scores and the creator's decision."""
    decisions = decisions or {}
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Your decision", "Title", "Channel", "Score %", "Strength", "Type", "Transcript %", "Thumbnail %",
                "Details %", "Copied part of your video", "Uploaded", "Views", "Link"])
    for m in result.matches:
        v = m.video
        w.writerow([{"yes": "Copy", "no": "Not a copy"}.get(decisions.get(m.id), "Not reviewed"), v["title"],
                    v["channel"], m.combined, m.band, COPY_LABEL.get(m.copy_type, ""), _transcript(m),
                    "" if m.thumbnail is None else m.thumbnail, "" if m.metadata is None else m.metadata,
                    _copied(m), v["published_at"][:10], v["views"], f"https://www.youtube.com/watch?v={v['id']}"])
    return out.getvalue()


def team_csv(case_id: str, result: ScanResult, confirmed: list[str], contact: Contact,
             opened: list[str] | None = None) -> str:
    """Ping team file: confirmed copies only, with creator details and blank columns for the takedown log."""
    opened = set(opened or [])
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Case ID", "Creator", "Creator email", "Creator phone", "Creator channel", "Rights confirmed",
                "Original video", "Copy title", "Copy channel", "Copy link", "Type", "Score %", "Transcript %",
                "Thumbnail %", "Details %", "Copied part of original", "Uploaded", "Views",
                "Opened by creator before confirming", "Status", "Takedown filed on"])
    by_id = {m.id: m for m in result.matches}
    orig = f"https://www.youtube.com/watch?v={result.original['id']}"
    for mid in confirmed:
        m = by_id.get(mid)
        if not m:
            continue
        v = m.video
        w.writerow([case_id, contact.name, contact.email, contact.phone, contact.channel,
                    "yes" if contact.owns_rights else "no", orig, v["title"], v["channel"],
                    f"https://www.youtube.com/watch?v={v['id']}", COPY_LABEL.get(m.copy_type, ""), m.combined,
                    _transcript(m), "" if m.thumbnail is None else m.thumbnail,
                    "" if m.metadata is None else m.metadata, _copied(m), v["published_at"][:10], v["views"],
                    "yes" if mid in opened else "no", "", ""])
    return out.getvalue()


def email_team(case_id: str, text: str, reply_to: str, env: dict | None = None,
               attachment_csv: str | None = None) -> bool:
    """Email the case to the Ping Shield inbox if SMTP settings exist, with the team CSV attached. True if sent."""
    env = env or os.environ
    host, to = env.get("SMTP_HOST"), env.get("CASE_EMAIL_TO")
    if not host or not to:
        return False
    msg = EmailMessage()
    msg["Subject"] = f"Reupload Finder case {case_id}"
    msg["From"] = env.get("SMTP_FROM") or env.get("SMTP_USER") or to
    msg["To"] = to
    if reply_to:
        msg["Reply-To"] = reply_to
    msg.set_content(text)
    if attachment_csv:
        msg.add_attachment(attachment_csv.encode("utf-8-sig"), maintype="text", subtype="csv",
                           filename=f"{case_id}.csv")
    with smtplib.SMTP(host, int(env.get("SMTP_PORT", 587)), timeout=30) as s:
        s.starttls()
        if env.get("SMTP_USER"):
            s.login(env["SMTP_USER"], env.get("SMTP_PASSWORD", ""))
        s.send_message(msg)
    return True
