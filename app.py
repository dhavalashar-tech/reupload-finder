"""Web page: paste your video link, see who reuploaded it, review each match, send the case to Ping Shield.

Run locally:   streamlit run app.py
Hosted:        Streamlit Community Cloud (see README)
"""
from __future__ import annotations

import hmac
import json
import os
import re
from datetime import date, datetime
from pathlib import Path

import anthropic
import pandas as pd
import streamlit as st

from reupload_finder import captions, cases, gemini, pipeline, transcript_service, ui
from reupload_finder.ai import COPY_LABEL
from reupload_finder.textsim import fmt_time
from reupload_finder.youtube import YouTubeClient, YouTubeError, extract_video_id

HERE = Path(__file__).resolve().parent
SAMPLE = HERE / "sample" / "demo_scan.json"

st.set_page_config(page_title="Reupload Finder · Ping Shield", page_icon="🛡️", layout="wide")


def secret(name: str) -> str:
    try:
        v = st.secrets.get(name)
        if v:
            return str(v)
    except Exception:
        pass
    return os.environ.get(name, "")


for k in ("ANTHROPIC_API_KEY", "SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM",
          "CASE_EMAIL_TO", "REUPLOAD_MODEL", "GEMINI_API_KEY", "GEMINI_MODEL", "GEMINI_BACKUP_MODELS", "YT_TRANSCRIPT_IO_TOKEN"):
    if secret(k):
        os.environ[k] = secret(k)

st.markdown(ui.CSS, unsafe_allow_html=True)


def password_ok() -> bool:
    pw = secret("APP_PASSWORD")
    if not pw or st.session_state.get("authed"):
        return True
    st.markdown(ui.hero(), unsafe_allow_html=True)
    entered = st.text_input("Password", type="password")
    if entered:
        if hmac.compare_digest(entered, pw):
            st.session_state.authed = True
            st.rerun()
        st.error("That password is not right.")
    return False


def run_scan(url, opts, owner_transcript=None) -> pipeline.ScanResult | None:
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
    bar = st.progress(0.0, text="Starting…")
    try:
        gusage: dict = {}
        gem = gemini.make_fallback(os.environ.get("GEMINI_API_KEY"), usage=gusage) if os.environ.get("GEMINI_API_KEY") else None
        tok = os.environ.get("YT_TRANSCRIPT_IO_TOKEN")
        svc = transcript_service.make_service(tok) if tok else None
        deps = pipeline.Deps(yt=YouTubeClient(yt_key), ai_client=ai_client, gemini=gem, transcript_service=svc)
        n = len(pipeline.STEPS)
        res = pipeline.scan(url, deps, opts, owner_transcript=owner_transcript, progress=lambda i, msg: bar.progress((i + 1) / n, text=msg + "…"))
        if gusage:
            res.stats.setdefault("gemini", {})["usage"] = gusage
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


def status_of(mid: str) -> str:
    d = st.session_state.decisions.get(mid)
    if d == "yes":
        return "✓ Copy"
    if d == "no":
        return "✗ Not copy"
    return "Opened" if mid in st.session_state.opened else "To review"


def results_table(matches: list[pipeline.Match], use: dict) -> pd.DataFrame:
    rows = []
    for m in matches:
        v = m.video
        t = [x for x in (m.transcript, m.transcript_ai) if x is not None and x >= 0]
        rows.append({
            "✓ Copy?": status_of(m.id),
            "Thumbnail": ui.img_src(v.get("thumbnail", "")) or None,
            "Title & channel": f"{v['title']}  ·  {v['channel']}",
            "Score": m.combined,
            "Type": SHORT_TYPE.get(m.copy_type, "—"),
            "Transcript": max(t) if (t and use["transcript"]) else None,
            "Thumb.": m.thumbnail if use["thumbnail"] else None,
            "Details": m.metadata if use["metadata"] else None,
            "Copied part": ", ".join(f"{fmt_time(o['orig_start'])}–{fmt_time(o['orig_end'])}"
                                     for o in sorted(m.overlaps, key=lambda o: o["orig_start"])[:3]) or "—",
            "Uploaded": datetime.fromisoformat(v["published_at"][:10]) if v.get("published_at") else None,
            "Views": v.get("views", 0),
            "Link": f"https://www.youtube.com/watch?v={v['id']}",
        })
    return pd.DataFrame(rows)


SHORT_TYPE = {"full_reupload": "Full reupload", "translated_or_dubbed": "Dub", "clip": "Clip",
              "compilation": "Compilation", "reaction_or_commentary": "Reaction", "same_topic_not_copy": "Same topic",
              "unclear": "Unclear"}
PCT = dict(min_value=0, max_value=100, format="%d%%")
COLUMNS = {
    "✓ Copy?": st.column_config.TextColumn("✓ Copy?", width=80, help="Open a row to review it. You decide only after opening the video."),
    "Thumbnail": st.column_config.ImageColumn("Thumbnail", width=88),
    "Title & channel": st.column_config.TextColumn("Title & channel", width=220),
    "Score": st.column_config.ProgressColumn("Score", width=70, **PCT),
    "Type": st.column_config.TextColumn("Type", width=88),
    "Transcript": st.column_config.ProgressColumn("Transcript", width=70, **PCT),
    "Thumb.": st.column_config.ProgressColumn("Thumbnail ", width=70, **PCT),
    "Details": st.column_config.ProgressColumn("Details", width=70, **PCT),
    "Copied part": st.column_config.TextColumn("Copied part", width=100, help="Which minutes of your video appear in this one"),
    "Uploaded": st.column_config.DateColumn("Uploaded", format="D MMM YY", width=86),
    "Views": st.column_config.NumberColumn("Views", format="compact", width=62),
    "Link": st.column_config.LinkColumn("Link", display_text="Open ↗", width=66),
}


def review_panel(m: pipeline.Match, res: pipeline.ScanResult, demo: bool, use: dict):
    ss = st.session_state
    ss.opened.add(m.id)
    dec = ss.decisions.get(m.id)
    with st.container(border=True, key=f"card_{m.id.replace('-', '_')}"):
        st.markdown('<div class="rf-review">REVIEWING THIS MATCH</div>' +
                    ui.match_block(m, res.first_platform, int(res.original.get("duration_s", 0)), use),
                    unsafe_allow_html=True)
        start = int(min(o["cand_start"] for o in m.overlaps)) if m.overlaps else 0
        if demo:
            st.caption("Demo video: nothing to play. In a real scan the matched video plays here, "
                       "starting at the copied part.")
        else:
            st.video(f"https://www.youtube.com/watch?v={m.id}", start_time=start)
        c1, c2, c3 = st.columns([1, 1, 2])
        if dec is None:
            if c1.button("✓ Matching", key=f"y{m.id}", type="primary", width="stretch"):
                ss.decisions[m.id] = "yes"
                st.rerun()
            if c2.button("✗ Not matching", key=f"n{m.id}", width="stretch"):
                ss.decisions[m.id] = "no"
                st.rerun()
            c3.caption("Watch the copied part, then decide. A score is a signal, not proof: "
                       "fair use, reactions and licensed reposts are possible.")
        else:
            c1.markdown(f'<div class="rf-done {dec}">{"✓ Marked as a copy" if dec == "yes" else "✗ Marked not a copy"}</div>',
                        unsafe_allow_html=True)
            if c2.button("Undo", key=f"u{m.id}", width="stretch"):
                ss.decisions.pop(m.id, None)
                st.rerun()


def contact_form(res: pipeline.ScanResult, confirmed: list[str], demo: bool):
    st.markdown('<div class="rf-section">Ask Ping Shield to remove these copies</div>'
                f'<p class="rf-sub">{len(confirmed)} confirmed {"copy" if len(confirmed) == 1 else "copies"}. '
                'Our team checks the rights and files the removal requests for you.</p>', unsafe_allow_html=True)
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
    opened = [m for m in confirmed if m in st.session_state.opened]
    text = cases.summary(cid, res, confirmed, contact)
    team = cases.team_csv(cid, res, confirmed, contact, opened)
    emailed = False
    if not demo:
        cases.save(cid, res, confirmed, contact, HERE / "cases")
        try:
            emailed = cases.email_team(cid, text, contact.email, attachment_csv=team)
        except Exception as e:
            st.warning(f"The case was saved but the email didn't go out ({e}).")
    st.success(f"Case {cid} created." + (" The Ping Shield team has it and will reply by email." if emailed else ""))
    if not emailed:
        to = secret("CASE_EMAIL_TO") or "the Ping Shield team"
        st.info(f"Email isn't set up on this app yet{' (demo)' if demo else ''}: download the case below and send it to {to}.")
        st.download_button("Download case file for Ping (.csv)", team, file_name=f"{cid}.csv", mime="text/csv")
    st.code(text, language=None)


if password_ok():
    ss = st.session_state
    ss.setdefault("decisions", {})
    ss.setdefault("opened", set())
    ss.setdefault("current", None)
    st.markdown(ui.hero(), unsafe_allow_html=True)

    with st.form("scan"):
        url = st.text_input("Your video link", placeholder="https://www.youtube.com/watch?v=...")
        c1, c2 = st.columns(2)
        first_platform = c1.selectbox("Where did you publish it first?",
                                      ["YouTube", "Instagram", "Facebook", "TikTok", "My website", "Other"])
        first_date = c2.date_input("First published on", value=None, max_value=date.today())
        st.caption("Copies uploaded before your YouTube video are still shown. Dates are there for you to judge.")
        skip = st.text_input("Your other channels to skip (optional)",
                             placeholder="e.g. Raj Shamani Clips, Raj Shamani Shorts",
                             help="Channel names exactly as shown on YouTube, separated by commas. "
                                  "Their videos won't be listed as copies.")
        s1, s2, s3 = st.columns(3)
        use_t = s1.checkbox("Match transcript", value=True)
        use_th = s2.checkbox("Match thumbnail", value=True)
        use_m = s3.checkbox("Match title and details", value=True)
        with st.expander("Your video's transcript (optional, makes transcript matching always work)"):
            st.caption("YouTube sometimes blocks this server from reading captions. Add your own and transcript "
                       "matching works every time: YouTube Studio → Subtitles → your video → ⋮ → Download (.srt). "
                       "Or paste the words below.")
            cap_file = st.file_uploader("Captions file", type=["srt", "vtt", "sbv", "txt"])
            cap_text = st.text_area("…or paste the transcript", height=100)
        with st.expander("Advanced"):
            langs = st.text_input("Also search in", value="Hindi and English")
            max_q = st.slider("Search queries (each costs 100 of your 10,000 daily YouTube units)", 2, 10, 6)
        go = st.form_submit_button("Scan for copies", type="primary")
    if st.button("See an example (no keys needed)"):
        ss.result, ss.demo, ss.decisions, ss.opened, ss.current = (json.loads(SAMPLE.read_text(encoding="utf-8")),
                                                                    True, {}, set(), None)
        ss.use = {"transcript": True, "thumbnail": True, "metadata": True}

    if go:
        if not (use_t or use_th or use_m):
            st.error("Pick at least one way to match.")
        else:
            opts = pipeline.ScanOptions(use_transcript=use_t, use_thumbnail=use_th, use_metadata=use_m,
                                        first_platform=first_platform,
                                        first_date=first_date.isoformat() if first_date else "",
                                        max_queries=max_q, search_languages=langs or "Hindi and English",
                                        exclude_channels=[x for x in skip.split(",") if x.strip()])
            own = None
            if use_t and cap_file is not None:
                own = captions.read_upload(cap_file.getvalue())
                if own is None:
                    st.warning("Couldn't read words from that captions file, so it was ignored.")
            if use_t and own is None and cap_text.strip():
                own = captions.parse(cap_text)
            res = run_scan(url, opts, owner_transcript=own)
            if res:
                ss.result, ss.demo, ss.decisions, ss.opened, ss.current = res.to_dict(), False, {}, set(), None
                ss.use = {"transcript": use_t, "thumbnail": use_th, "metadata": use_m}

    if ss.get("result"):
        res = pipeline.ScanResult.from_dict(ss.result)
        demo, use = bool(ss.get("demo")), ss.get("use", {"transcript": True, "thumbnail": True, "metadata": True})
        if demo:
            st.info("Example only: an invented video and invented copies.")
        st.markdown(ui.original_block(res.original, res.first_platform, res.first_date) +
                    ui.stats_block(res.matches, res.stats.get("candidates_found", 0)), unsafe_allow_html=True)
        tstat = res.stats.get("transcripts") or {}
        owner = tstat.get("owner", "ok" if res.transcript_source != "none" else "none")
        transcript_problem = False
        gstat, sstat = res.stats.get("gemini") or {}, res.stats.get("service") or {}
        def _backup_status(name, key, stat):
            if not os.environ.get(key):
                return f"{name}: not switched on ({key} is missing in Secrets)"
            e = (stat.get("errors") or [""])[0]
            return f"{name}: {e}" if e else ""

        errs = [x for x in (_backup_status("youtube-transcript.io", "YT_TRANSCRIPT_IO_TOKEN", sstat),
                            _backup_status("Gemini", "GEMINI_API_KEY", gstat)) if x]
        backup_note = (" Backups: " + " · ".join(errs) + ".") if errs else ""
        upload_tip = ("\n\n**Fix that always works:** download your video's captions from YouTube Studio "
                      "(Subtitles → your video → ⋮ → Download .srt), add the file under *Your video's transcript* "
                      "above, and scan again.")
        if not demo and use["transcript"]:
            if owner == "blocked":
                transcript_problem = True
                st.warning("**YouTube is blocking transcript requests from this server**, so transcript matching "
                           "couldn't run. Scores below use the thumbnail, title/details and the AI check." + backup_note
                           + upload_tip)
            elif owner in ("none", "error"):
                transcript_problem = True
                st.warning("Your video has no captions we could read yet, so transcript matching was skipped. "
                           "New uploads usually get captions within a day: try again tomorrow." + backup_note
                           + upload_tip)
            elif tstat.get("tried") or gstat.get("used") or sstat.get("used"):
                got, blocked = tstat.get("ok", 0), tstat.get("blocked", 0)
                total = got + blocked + tstat.get("none", 0) + tstat.get("error", 0)
                n_svc = sum(m.transcript_via == "service" for m in res.matches)
                n_gem = sum(m.transcript_via == "gemini" for m in res.matches)
                if sstat.get("used") or gstat.get("used"):
                    parts = []
                    if sstat.get("used"):
                        parts.append(f"youtube-transcript.io fetched {'your video and ' if sstat.get('owner') else ''}"
                                     f"{n_svc} {'match' if n_svc == 1 else 'matches'}")
                    if gstat.get("used"):
                        parts.append(f"Gemini watched {'your video and ' if gstat.get('owner') else ''}{n_gem} "
                                     f"{'match' if n_gem == 1 else 'matches'}")
                    st.info("YouTube blocked this server's transcript requests, so the backups stepped in: "
                            + "; ".join(parts) + f". Transcripts compared for **{got} of {total}** top matches."
                            + backup_note)
                    transcript_problem = got < total / 2
                elif blocked:
                    transcript_problem = got < total / 2
                    st.warning(f"Transcripts compared for **{got} of {total}** top matches. YouTube is blocking "
                               f"this server, so {blocked} rows rely on the thumbnail, title/details and the "
                               "AI check." + backup_note)
                else:
                    st.caption(f"Transcripts compared for {got} of {total} top matches"
                               + (f" ({total - got} had no captions)." if total > got else "."))
        if res.stats.get("excluded"):
            st.caption(f"Skipped {res.stats['excluded']} videos from your other channels.")
        weak = [m for m in res.matches if m.band == "weak"]
        h1, h2, h3 = st.columns([3, 2, 2], vertical_alignment="bottom")
        h1.markdown(f'<div class="rf-head"><b>Possible copies</b><span>{len(res.matches)} found · sorted by score</span></div>',
                    unsafe_allow_html=True)
        show_weak = h2.toggle(f"Show weak matches ({len(weak)})", value=transcript_problem,
                              help="Shown automatically when transcripts couldn't be checked, so real copies "
                                   "aren't hidden.") if weak else False
        h3.download_button("Download results (.csv)", cases.results_csv(res, ss.decisions),
                           file_name=f"reupload-finder-{res.original['id']}.csv", mime="text/csv", width="stretch")
        channels = sorted({m.video["channel"] for m in res.matches})
        hide = st.multiselect("Hide channels (e.g. your own clip channels)", channels, default=[],
                              placeholder="Choose channels to hide") if len(channels) > 1 else []
        shown = [m for m in res.matches if (show_weak or m.band != "weak") and m.video["channel"] not in hide]

        if not res.matches:
            st.success("No likely copies found on YouTube for this video.")
        elif not shown:
            st.caption("Only weak matches were found. Switch on “Show weak matches” to see them.")
        else:
            st.markdown('<div class="rf-hint">Tick the box at the start of a row to open that video and review it. '
                        'You can mark it as a copy only after opening it.</div>', unsafe_allow_html=True)
            event = st.dataframe(results_table(shown, use), column_config=COLUMNS, hide_index=True, row_height=72,
                                 on_select="rerun", selection_mode="single-row", key="tbl")
            rows = event.selection.rows if event and event.selection else []
            if rows and rows[0] < len(shown):
                ss.current = shown[rows[0]].id
            cur = next((m for m in shown if m.id == ss.current), None)
            if cur:
                review_panel(cur, res, demo, use)
                st.markdown(ui.card_state_css(ss.decisions), unsafe_allow_html=True)

        confirmed = [m.id for m in res.matches if ss.decisions.get(m.id) == "yes"]
        reviewed = sum(1 for m in shown if m.id in ss.decisions)
        st.caption(f"Reviewed {reviewed} of {len(shown)} · {len(confirmed)} marked as copies")
        st.divider()
        if confirmed:
            contact_form(res, confirmed, demo)
        else:
            st.caption("Mark at least one copy to send a case to Ping Shield.")
