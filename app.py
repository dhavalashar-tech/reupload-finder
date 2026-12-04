"""Web page: paste your video link, see who reuploaded it, confirm copies, send the case to Ping Shield.

Run locally:   streamlit run app.py
Hosted:        Streamlit Community Cloud (see README)
"""
from __future__ import annotations

import hmac
import json
import os
import re
import tempfile
from datetime import date
from pathlib import Path

import anthropic
import streamlit as st

from reupload_finder import cases, pipeline
from reupload_finder.ai import COPY_LABEL
from reupload_finder.textsim import fmt_time
from reupload_finder.transcripts import whisper_transcript
from reupload_finder.youtube import YouTubeClient, YouTubeError, extract_video_id

HERE = Path(__file__).resolve().parent
SAMPLE = HERE / "sample" / "demo_scan.json"

st.set_page_config(page_title="Reupload Finder", page_icon="🛡️", layout="centered")


def secret(name: str) -> str:
    try:
        v = st.secrets.get(name)
        if v:
            return str(v)
    except Exception:
        pass
    return os.environ.get(name, "")


for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD",
          "SMTP_FROM", "CASE_EMAIL_TO", "REUPLOAD_MODEL"):
    if secret(k):
        os.environ[k] = secret(k)


def md(s) -> str:
    """Escape text from YouTube before it goes into markdown (titles can contain links, images, etc.)."""
    return re.sub(r"([\\`*_{}\[\]()#+\-.!|<>~$])", r"\\\1", str(s or ""))


def password_ok() -> bool:
    pw = secret("APP_PASSWORD")
    if not pw or st.session_state.get("authed"):
        return True
    st.title("Reupload Finder")
    entered = st.text_input("Password", type="password")
    if entered:
        if hmac.compare_digest(entered, pw):
            st.session_state.authed = True
            st.rerun()
        st.error("That password is not right.")
    return False


def num(n) -> str:
    if n is None:
        return "hidden"
    return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.0f}K" if n >= 1e3 else str(n)


def days(n: int) -> str:
    return f"{n} day" if n == 1 else f"{n} days"


def when_text(m: pipeline.Match, first_platform: str) -> str:
    d = m.days_vs_youtube
    if d is None:
        return ""
    s = (f"**{days(-d)} before** your YouTube upload" if d < 0 else
         "same day as your YouTube upload" if d == 0 else f"{days(d)} after your YouTube upload")
    if d < 0 and m.days_vs_first is not None:
        s += f" · {'after' if m.days_vs_first >= 0 else 'also before'} your {md(first_platform)} post"
    return s


def show_thumb(url: str):
    if url.startswith("http"):
        st.image(url, width="stretch")
    elif (HERE / url).exists():
        st.image(str(HERE / url), width="stretch")


def show_match(m: pipeline.Match, res: pipeline.ScanResult, demo: bool):
    v, dec = m.video, st.session_state.decisions.get(m.id)
    with st.container(border=True):
        c1, c2 = st.columns([1, 2])
        with c1:
            show_thumb(v["thumbnail"])
        with c2:
            st.markdown(f"**{md(v['title'])}**")
            st.caption(f"{md(v['channel'])} · {num(v.get('subscribers'))} subs · {num(v['views'])} views · "
                       f"{fmt_time(v['duration_s'])} · uploaded {v['published_at'][:10]}")
            st.markdown(when_text(m, res.first_platform))
            label = {"strong": "Strong match", "possible": "Possible match", "weak": "Weak match"}[m.band]
            st.markdown(f"### {m.combined}% · {label}" + (f" · {COPY_LABEL.get(m.copy_type, '')}" if m.copy_type else ""))
        t = m.transcript_ai if (m.transcript or 0) < (m.transcript_ai or 0) else m.transcript
        for name, val in (("Transcript", t), ("Thumbnail", m.thumbnail), ("Title and details", m.metadata)):
            if val is not None:
                txt = f"{name}: different ({val}%)" if name == "Thumbnail" and val < 15 else f"{name}: {val}%"
                st.progress(max(0, min(100, val)) / 100, text=txt)
            elif name == "Transcript":
                st.caption("Transcript: not available for this video")
        if m.explanation:
            st.info(m.explanation)
        if m.overlaps:
            st.caption("Copied parts, in the order of your video:")
        for ov in sorted(m.overlaps, key=lambda o: o["orig_start"]):
            st.caption(f"Your {fmt_time(ov['orig_start'])}–{fmt_time(ov['orig_end'])} ≈ their "
                       f"{fmt_time(ov['cand_start'])}–{fmt_time(ov['cand_end'])}")
        with st.expander("Watch and compare"):
            start = int(min(o["cand_start"] for o in m.overlaps)) if m.overlaps else 0
            if demo:
                st.caption("Demo video: nothing to play. In a real scan the matched video plays here, "
                           "starting at the copied part.")
            else:
                st.video(f"https://www.youtube.com/watch?v={v['id']}", start_time=start)
                st.markdown(f"[Open on YouTube](https://www.youtube.com/watch?v={v['id']}&t={start}s)")
        b1, b2, _ = st.columns([1, 1, 1])
        if dec is None:
            if b1.button("Yes, it's a copy", key=f"y{m.id}", type="primary"):
                st.session_state.decisions[m.id] = "yes"
                st.rerun()
            if b2.button("Not a copy", key=f"n{m.id}"):
                st.session_state.decisions[m.id] = "no"
                st.rerun()
        else:
            b1.markdown("✅ **Confirmed copy**" if dec == "yes" else "Marked **not a copy**")
            if b2.button("Undo", key=f"u{m.id}"):
                st.session_state.decisions.pop(m.id, None)
                st.rerun()


def run_scan(url, upload, opts) -> pipeline.ScanResult | None:
    yt_key = secret("YOUTUBE_API_KEY")
    if not yt_key:
        st.error("The app is missing its YouTube key. Add YOUTUBE_API_KEY in Secrets (see README).")
        return None
    try:
        extract_video_id(url)
    except ValueError:
        st.error("That doesn't look like a YouTube video link. Copy it from the video's Share button.")
        return None
    ai_client = anthropic.Anthropic() if os.environ.get("ANTHROPIC_API_KEY") else None
    if ai_client is None:
        st.warning("No Anthropic key: searching by title only, and no AI verdicts. Add ANTHROPIC_API_KEY for full scans.")
    owner_tr = None
    bar = st.progress(0.0, text="Starting…")
    try:
        if upload is not None:
            bar.progress(0.05, text="Transcribing your uploaded file…")
            with tempfile.NamedTemporaryFile(suffix=Path(upload.name).suffix) as f:
                f.write(upload.getbuffer())
                f.flush()
                owner_tr = whisper_transcript(f.name)
        deps = pipeline.Deps(yt=YouTubeClient(yt_key), ai_client=ai_client)
        n = len(pipeline.STEPS)
        res = pipeline.scan(url, deps, opts, owner_transcript=owner_tr,
                            progress=lambda i, msg: bar.progress((i + 1) / n, text=msg + "…"))
        bar.empty()
        return res
    except YouTubeError as e:
        st.error(str(e))
    except anthropic.AuthenticationError:
        st.error("The Anthropic key was not accepted. Check it in Secrets.")
    except anthropic.RateLimitError:
        st.error("Claude is busy or your Anthropic account hit its limit. Wait a minute and try again.")
    except (anthropic.APIError, RuntimeError) as e:
        st.error(f"The scan didn't finish: {e}")
    bar.empty()
    return None


def contact_form(res: pipeline.ScanResult, confirmed: list[str], demo: bool):
    st.subheader("Ask Ping Shield to remove these copies")
    st.caption("Our team checks the rights and files the removal requests for you.")
    with st.form("contact"):
        c1, c2 = st.columns(2)
        name, channel = c1.text_input("Your name"), c2.text_input("Channel name")
        email, phone = c1.text_input("Email"), c2.text_input("WhatsApp / phone")
        note = st.text_area("Anything we should know? (optional)",
                            placeholder="e.g. I first posted this on Instagram; raw footage available")
        owns = st.checkbox("I own the rights to this video, or I'm authorised to act for the owner.")
        sent = st.form_submit_button("Send to Ping Shield", type="primary")
    if not sent:
        return
    errs = [x for x, ok in (("your name", name.strip()), ("a valid email", re.match(r"^\S+@\S+\.\S+$", email.strip())),
                            ("the rights confirmation", owns)) if not ok]
    if errs:
        st.error("Please add " + ", ".join(errs) + ".")
        return
    contact = cases.Contact(name.strip(), email.strip(), phone.strip(), channel.strip(), note.strip(), owns)
    cid = cases.new_case_id()
    text = cases.summary(cid, res, confirmed, contact)
    emailed = False
    if not demo:
        cases.save(cid, res, confirmed, contact, HERE / "cases")
        try:
            emailed = cases.email_team(cid, text, contact.email)
        except Exception as e:
            st.warning(f"The case was saved but the email didn't go out ({e}).")
    st.success(f"Case {cid} created." + (" The Ping Shield team has it and will reply by email." if emailed else ""))
    if not emailed:
        to = secret("CASE_EMAIL_TO") or "the Ping Shield team"
        st.info(f"Email isn't set up on this app yet{' (demo)' if demo else ''}: download the case below and send it to {to}.")
    st.code(text, language=None)
    st.download_button("Download case (.txt)", text, file_name=f"{cid}.txt")


if password_ok():
    st.title("Reupload Finder")
    st.caption("Ping Shield · find who reuploaded your video, check each match, and ask us to take copies down.")
    ss = st.session_state
    ss.setdefault("decisions", {})

    with st.form("scan"):
        url = st.text_input("Your video link", placeholder="https://www.youtube.com/watch?v=...")
        upload = st.file_uploader("Or upload the original file for a better transcript (optional)",
                                  type=["mp4", "mov", "mkv", "webm", "mp3", "m4a", "wav"])
        c1, c2 = st.columns(2)
        first_platform = c1.selectbox("Where did you publish it first?",
                                      ["YouTube", "Instagram", "Facebook", "TikTok", "My website", "Other"])
        first_date = c2.date_input("First published on", value=None, max_value=date.today())
        st.caption("Copies uploaded before your YouTube video are still shown. Dates are there for you to judge.")
        s1, s2, s3 = st.columns(3)
        use_t = s1.checkbox("Transcript", value=True)
        use_th = s2.checkbox("Thumbnail", value=True)
        use_m = s3.checkbox("Title and details", value=True)
        with st.expander("Advanced"):
            langs = st.text_input("Also search in", value="Hindi and English")
            max_q = st.slider("Search queries (each costs 100 of your 10,000 daily YouTube units)", 2, 10, 6)
        go = st.form_submit_button("Scan for copies", type="primary")
    if st.button("See an example (no keys needed)"):
        ss.result, ss.demo, ss.decisions = json.loads(SAMPLE.read_text(encoding="utf-8")), True, {}

    if go:
        if not (use_t or use_th or use_m):
            st.error("Pick at least one way to match.")
        else:
            opts = pipeline.ScanOptions(use_transcript=use_t, use_thumbnail=use_th, use_metadata=use_m,
                                        first_platform=first_platform,
                                        first_date=first_date.isoformat() if first_date else "",
                                        max_queries=max_q, search_languages=langs or "Hindi and English")
            res = run_scan(url, upload, opts)
            if res:
                ss.result, ss.demo, ss.decisions = res.to_dict(), False, {}

    if ss.get("result"):
        res = pipeline.ScanResult.from_dict(ss.result)
        demo = bool(ss.get("demo"))
        if demo:
            st.info("Example only: an invented video and invented copies.")
        o = res.original
        st.divider()
        with st.container(border=True):
            c1, c2 = st.columns([1, 2])
            with c1:
                show_thumb(o["thumbnail"])
            with c2:
                st.caption("Your original")
                st.markdown(f"**{md(o['title'])}**")
                st.caption(f"{md(o['channel'])} · YouTube {o['published_at'][:10]} · first published on "
                           f"{md(res.first_platform)}, {res.first_date}")
        strong = sum(m.band == "strong" for m in res.matches)
        m1, m2, m3 = st.columns(3)
        m1.metric("Strong matches", strong)
        m2.metric("Videos checked", res.stats.get("candidates_found", 0))
        m3.metric("YouTube units used", res.stats.get("quota_units", 0))
        if res.transcript_source == "none" and not demo:
            st.warning("Your video has no captions we could read, so transcript matching was skipped. "
                       "Upload the original file to add it.")
        view = st.radio("Show", ["All", "Strong", "Possible", "Confirmed by you"], horizontal=True)
        shown = [m for m in res.matches if view == "All" or (view == "Confirmed by you" and
                 ss.decisions.get(m.id) == "yes") or m.band == view.lower()]
        if not res.matches:
            st.success("No likely copies found on YouTube for this video.")
        elif not shown:
            st.caption("Nothing in this view.")
        for m in shown:
            show_match(m, res, demo)
        st.caption("A match score is a signal, not proof. Fair use, reactions and licensed reposts are possible: "
                   "watch before you confirm.")
        confirmed = [m.id for m in res.matches if ss.decisions.get(m.id) == "yes"]
        st.divider()
        if confirmed:
            contact_form(res, confirmed, demo)
        else:
            st.caption("Confirm at least one copy to send a case to Ping Shield.")
