"""Look and feel for the Streamlit app: Ping brand CSS and HTML blocks for the header, stats and match cards.

Every piece of text that comes from YouTube is passed through esc() before it goes into HTML.
"""
from __future__ import annotations

import base64
import html
from functools import lru_cache
from pathlib import Path

from .ai import COPY_LABEL
from .textsim import fmt_time

HERE = Path(__file__).resolve().parent.parent

BLUE, CORAL, INK = "#0296FF", "#FF5C41", "#0F1B2D"
BAND = {"strong": ("Strong match", CORAL, "#FFEDE9"), "possible": ("Possible match", "#B76E00", "#FFF4DC"),
        "weak": ("Weak match", "#5B6776", "#EEF1F5")}


def esc(s) -> str:
    return html.escape(str(s if s is not None else ""), quote=True)


@lru_cache(maxsize=64)
def data_uri(rel_path: str) -> str:
    p = HERE / rel_path
    if not p.exists():
        return ""
    mime = "image/png" if p.suffix.lower() == ".png" else "image/jpeg"
    return f"data:{mime};base64," + base64.b64encode(p.read_bytes()).decode()


def img_src(url: str) -> str:
    return esc(url) if (url or "").startswith("https://") else data_uri(url or "")


def num(n) -> str:
    if n is None:
        return "hidden"
    return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.0f}K" if n >= 1e3 else str(n)


def days(n: int) -> str:
    return f"{n} day" if n == 1 else f"{n} days"


CSS = f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&display=swap');
html, body, .stApp, .stApp p, .stApp label, .stApp input, .stApp textarea, .stApp button, .stApp li,
.stApp h1, .stApp h2, .stApp h3, .stApp summary p {{ font-family: 'Plus Jakarta Sans', system-ui, sans-serif !important; }}
.rf-hero, .rf-orig, .rf-stats, .rf-card, .rf-bars, .rf-why, .rf-tl, .rf-head, .rf-hint, .rf-review, .rf-section, .rf-sub, .rf-done {{
  font-family: 'Plus Jakarta Sans', system-ui, sans-serif; }}
[data-testid="stIconMaterial"] {{ font-family: 'Material Symbols Rounded' !important; }}
#MainMenu, footer, [data-testid="stToolbar"] {{ visibility: hidden; }}
.block-container {{ max-width: 1240px; padding-top: 3rem; }}
.stApp {{ background: #F6F8FB; }}
h1, h2, h3 {{ color: {INK}; letter-spacing: -0.01em; }}
/* cards */
[data-testid="stVerticalBlockBorderWrapper"] {{ background: #fff; border-radius: 18px !important;
  border: 1px solid #E3E8EF !important; box-shadow: 0 1px 2px rgba(15,27,45,.04), 0 8px 24px rgba(15,27,45,.05); }}
[data-testid="stForm"] {{ background: #fff; border-radius: 18px; border: 1px solid #E3E8EF;
  box-shadow: 0 8px 24px rgba(15,27,45,.05); padding: 1.4rem 1.4rem 1rem; }}
/* buttons and inputs */
.stButton > button, .stFormSubmitButton > button, .stDownloadButton > button {{ border-radius: 12px; font-weight: 700;
  min-height: 44px; padding: 0 18px; border: 1px solid #D5DCE5; }}
.stButton > button[kind="primary"], .stFormSubmitButton > button[kind="primaryFormSubmit"] {{
  background: {BLUE}; border-color: {BLUE}; box-shadow: 0 4px 14px rgba(2,150,255,.28); }}
.stButton > button[kind="primary"]:hover, .stFormSubmitButton > button[kind="primaryFormSubmit"]:hover {{
  background: #0084E6; border-color: #0084E6; }}
.stTextInput input, .stTextArea textarea, .stDateInput input {{ border-radius: 12px !important; }}
[data-baseweb="select"] > div {{ border-radius: 12px !important; }}
[data-testid="stExpander"] details {{ border-radius: 12px; border-color: #E3E8EF; }}
/* hero */
.rf-hero {{ background: linear-gradient(135deg, #0A1F3C 0%, #0B3B73 55%, {BLUE} 130%); color: #fff;
  border-radius: 22px; padding: 26px 28px 22px; margin: 0 0 18px; position: relative; overflow: hidden; }}
.rf-hero::after {{ content: ""; position: absolute; width: 220px; height: 220px; right: -60px; top: -70px;
  border-radius: 50%; background: radial-gradient(circle, rgba(255,92,65,.55), rgba(255,92,65,0) 70%); }}
.rf-brand {{ display: flex; align-items: center; gap: 12px; margin-bottom: 14px; }}
.rf-brand img {{ height: 34px; background: #fff; border-radius: 10px; padding: 5px 9px; }}
.rf-tag {{ font-size: 13px; font-weight: 700; background: rgba(255,255,255,.14); border: 1px solid rgba(255,255,255,.25);
  padding: 3px 10px; border-radius: 99px; }}
.rf-hero h1 {{ color: #fff; font-size: clamp(30px, 5vw, 42px); line-height: 1.05; margin: 0 0 8px; padding: 0; font-weight: 800; }}
.rf-hero p {{ color: #CFE3FA; margin: 0 0 16px; font-size: 16px; max-width: 560px; }}
.rf-steps {{ display: flex; flex-wrap: wrap; gap: 8px; position: relative; z-index: 1; }}
.rf-steps span {{ font-size: 13px; font-weight: 600; background: rgba(255,255,255,.1); border-radius: 10px; padding: 6px 10px; }}
.rf-steps b {{ color: {CORAL}; margin-right: 4px; }}
/* original + stats */
.rf-orig {{ display: grid; grid-template-columns: 180px minmax(0,1fr); gap: 16px; align-items: center; background: #fff;
  border-radius: 18px; border: 1px solid #E3E8EF; padding: 14px; margin: 8px 0 12px; }}
.rf-orig img, .rf-card img.rf-th {{ width: 100%; aspect-ratio: 16/9; object-fit: cover; border-radius: 12px; display: block; }}
.rf-lbl {{ font-size: 12px; font-weight: 800; color: {BLUE}; letter-spacing: .04em; }}
.rf-title {{ font-weight: 700; color: {INK}; font-size: 17px; line-height: 1.3; margin: 2px 0 4px; }}
.rf-meta {{ color: #5B6776; font-size: 13.5px; }}
.rf-stats {{ display: grid; grid-template-columns: repeat(3, minmax(0,1fr)); gap: 10px; margin: 0 0 14px; }}
.rf-stat {{ background: #fff; border: 1px solid #E3E8EF; border-radius: 16px; padding: 14px 16px; }}
.rf-stat b {{ display: block; font-size: 30px; line-height: 1.1; color: {INK}; font-weight: 800; }}
.rf-stat span {{ font-size: 13px; color: #5B6776; }}
.rf-stat.hot {{ background: #FFF1EE; border-color: #FFD3C9; }} .rf-stat.hot b {{ color: {CORAL}; }}
/* match card */
.rf-card {{ display: grid; grid-template-columns: 200px minmax(0,1fr); gap: 18px; }}
.rf-score {{ display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin: 8px 0 4px; }}
.rf-pct {{ font-size: 30px; font-weight: 800; line-height: 1; }}
.rf-chip {{ font-size: 12.5px; font-weight: 700; border-radius: 99px; padding: 4px 10px; }}
.rf-chip.type {{ background: #E8F4FF; color: #0062B0; }}
.rf-when {{ font-size: 13.5px; color: #3D4A5C; margin-top: 4px; }} .rf-when b {{ color: {CORAL}; }}
.rf-bars {{ display: grid; gap: 8px; margin: 14px 0 4px; }}
.rf-bar {{ display: grid; grid-template-columns: 150px minmax(0,1fr) 92px; gap: 10px; align-items: center; font-size: 13.5px; color: #3D4A5C; }}
.rf-bar i {{ height: 8px; border-radius: 9px; background: #EDF1F6; overflow: hidden; display: block; }}
.rf-bar i span {{ display: block; height: 100%; border-radius: 9px; background: {BLUE}; }}
.rf-bar em {{ font-style: normal; font-weight: 700; text-align: right; color: {INK}; }}
.rf-bar.na em {{ color: #8792A2; font-weight: 600; }}
.rf-why {{ background: #F2F8FF; border-left: 3px solid {BLUE}; border-radius: 10px; padding: 10px 14px; margin: 12px 0 4px;
  color: #1D3557; font-size: 14.5px; }}
.rf-tl {{ margin: 14px 0 2px; }}
.rf-tl-head {{ font-size: 13px; font-weight: 700; color: #3D4A5C; margin-bottom: 6px; }}
.rf-track {{ position: relative; height: 12px; border-radius: 9px; background: #EDF1F6; }}
.rf-track span {{ position: absolute; top: 0; bottom: 0; border-radius: 9px; background: {CORAL}; min-width: 4px; }}
.rf-ends {{ display: flex; justify-content: space-between; font-size: 12px; color: #8792A2; margin-top: 3px; }}
.rf-parts {{ display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }}
.rf-parts span {{ font-size: 12.5px; background: #F4F6F9; border: 1px solid #E3E8EF; border-radius: 8px; padding: 3px 8px; color: #3D4A5C; }}
.rf-done {{ font-weight: 700; padding-top: 10px; }} .rf-done.yes {{ color: {CORAL}; }} .rf-done.no {{ color: #5B6776; }}
.rf-section {{ font-size: 22px; font-weight: 800; color: {INK}; margin: 18px 0 2px; }}
.rf-sub {{ color: #5B6776; margin: 0 0 10px; }}
[data-testid="stDataFrame"] {{ border-radius: 14px; overflow: hidden; border: 1px solid #E3E8EF; background: #fff; }}
.rf-head {{ display: flex; align-items: baseline; justify-content: space-between; gap: 10px; flex-wrap: wrap; margin: 18px 0 6px; }}
.rf-head b {{ font-size: 22px; font-weight: 800; color: {INK}; }}
.rf-head span {{ color: #5B6776; font-size: 14px; }}
.rf-hint {{ background: #FFF6E5; border: 1px solid #FFE2A8; color: #6B4A00; border-radius: 12px; padding: 10px 14px; font-size: 14px; margin: 8px 0; }}
.rf-review {{ font-size: 12px; font-weight: 800; color: {CORAL}; letter-spacing: .04em; margin-bottom: 8px; }}
@media (max-width: 640px) {{
  .rf-card, .rf-orig {{ grid-template-columns: minmax(0,1fr); }}
  .rf-stats {{ grid-template-columns: minmax(0,1fr) minmax(0,1fr); }}
  .rf-bar {{ grid-template-columns: 100px minmax(0,1fr) 80px; }}
}}
</style>
"""


def card_state_css(decisions: dict[str, str]) -> str:
    """Colour the border of cards the owner has decided on (containers are keyed card_<video id>)."""
    rules = []
    for vid, d in decisions.items():
        sel = f".st-key-card_{vid.replace('-', '_')}"
        if d == "yes":
            rules.append(f"{sel} {{ border: 2px solid {CORAL} !important; box-shadow: 0 8px 24px rgba(255,92,65,.15) !important; }}")
        elif d == "no":
            rules.append(f"{sel} {{ opacity: .55; }}")
    return f"<style>{''.join(rules)}</style>" if rules else ""


def hero() -> str:
    logo = data_uri("assets/ping-logo.png")
    return f"""<div class="rf-hero">
<div class="rf-brand">{f'<img src="{logo}" alt="Ping Network">' if logo else ''}<span class="rf-tag">Ping Shield</span></div>
<h1>Reupload Finder</h1>
<p>Find who reuploaded your video, even with a new title, a new thumbnail or a Hindi dub. You check every match before anything is reported.</p>
<div class="rf-steps"><span><b>1</b>Paste your link</span><span><b>2</b>We scan YouTube</span><span><b>3</b>You confirm copies</span><span><b>4</b>Ping takes them down</span></div>
</div>"""


def original_block(o: dict, first_platform: str, first_date: str) -> str:
    return f"""<div class="rf-orig"><img src="{img_src(o.get('thumbnail', ''))}" alt="">
<div><div class="rf-lbl">YOUR ORIGINAL</div><div class="rf-title">{esc(o['title'])}</div>
<div class="rf-meta">{esc(o['channel'])} · YouTube {esc(o['published_at'][:10])} · first published on {esc(first_platform)}, {esc(first_date)}</div></div></div>"""


def stats_block(matches: list, checked: int) -> str:
    strong = sum(m.band == "strong" for m in matches)
    likely = [m for m in matches if m.band in ("strong", "possible")]
    views = sum(m.video.get("views", 0) for m in likely)
    return f"""<div class="rf-stats">
<div class="rf-stat hot"><b>{strong}</b><span>strong {'match' if strong == 1 else 'matches'}</span></div>
<div class="rf-stat"><b>{num(views)}</b><span>views on likely copies</span></div>
<div class="rf-stat"><b>{checked}</b><span>videos checked</span></div></div>"""


def _when(m, first_platform: str) -> str:
    d = m.days_vs_youtube
    if d is None:
        return ""
    s = (f"<b>{days(-d)} before</b> your YouTube upload" if d < 0 else
         "Same day as your YouTube upload" if d == 0 else f"{days(d)} after your YouTube upload")
    if d < 0 and m.days_vs_first is not None:
        s += f" · {'after' if m.days_vs_first >= 0 else 'also before'} your {esc(first_platform)} post"
    return s


def _bar(name: str, val, note_if_none: str = "not available") -> str:
    if val is None:
        return f'<div class="rf-bar na"><span>{name}</span><i></i><em>{note_if_none}</em></div>'
    val = max(0, min(100, int(val)))
    shown = f"different · {val}%" if name == "Thumbnail" and val < 15 else f"{val}%"
    return f'<div class="rf-bar"><span>{name}</span><i><span style="width:{val}%"></span></i><em>{shown}</em></div>'


def _timeline(m, orig_duration: int) -> str:
    if not m.overlaps:
        return ""
    parts = sorted(m.overlaps, key=lambda o: o["orig_start"])
    total = max(orig_duration, max(o["orig_end"] for o in parts), 1)
    segs = "".join(f'<span style="left:{100 * o["orig_start"] / total:.2f}%;width:{100 * (o["orig_end"] - o["orig_start"]) / total:.2f}%"></span>'
                   for o in parts)
    chips = "".join(f"<span>Your {fmt_time(o['orig_start'])}–{fmt_time(o['orig_end'])} → their "
                    f"{fmt_time(o['cand_start'])}–{fmt_time(o['cand_end'])}</span>" for o in parts)
    return f"""<div class="rf-tl"><div class="rf-tl-head">Where it comes from in your video</div>
<div class="rf-track">{segs}</div><div class="rf-ends"><span>0:00</span><span>{fmt_time(total)}</span></div>
<div class="rf-parts">{chips}</div></div>"""


def match_block(m, first_platform: str, orig_duration: int, use: dict) -> str:
    v = m.video
    label, color, bg = BAND[m.band]
    t = m.transcript_ai if (m.transcript or 0) < (m.transcript_ai or 0) else m.transcript
    bars = ""
    if use.get("transcript", True):
        why_missing = {"blocked": "blocked by YouTube", "none": "no captions", "skipped": "not checked",
                       "error": "couldn't load"}.get(getattr(m, "transcript_status", ""), "not available")
        label = {"gemini": "Transcript (Gemini)", "service": "Transcript (backup)"}.get(
            getattr(m, "transcript_via", ""), "Transcript")
        bars += _bar(label, t, why_missing)
        if t is None and getattr(m, "ai_likelihood", None) is not None:
            bars += _bar("AI check", m.ai_likelihood)
    if use.get("thumbnail", True):
        bars += _bar("Thumbnail", m.thumbnail)
    if use.get("metadata", True):
        bars += _bar("Title and details", m.metadata)
    ctype = f'<span class="rf-chip type">{esc(COPY_LABEL.get(m.copy_type, ""))}</span>' if m.copy_type else ""
    why = f'<div class="rf-why">{esc(m.explanation)}</div>' if m.explanation else ""
    return f"""<div class="rf-card"><img class="rf-th" src="{img_src(v.get('thumbnail', ''))}" alt="">
<div><div class="rf-title">{esc(v['title'])}</div>
<div class="rf-meta">{esc(v['channel'])} · {num(v.get('subscribers'))} subs · {num(v.get('views'))} views · {fmt_time(v.get('duration_s', 0))} · uploaded {esc(v['published_at'][:10])}</div>
<div class="rf-score"><span class="rf-pct" style="color:{color}">{m.combined}%</span>
<span class="rf-chip" style="background:{bg};color:{color}">{label}</span>{ctype}</div>
<div class="rf-when">{_when(m, first_platform)}</div></div></div>
<div class="rf-bars">{bars}</div>{why}{_timeline(m, orig_duration)}"""
