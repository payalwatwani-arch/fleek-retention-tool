"""Streamlit dashboard for the Fleek retention pipeline.

Presentation layer only — all pipeline logic lives in src/pipeline.py and
src/state.py; this file just calls those functions and renders the result.

Run with:

    streamlit run app.py
"""

from __future__ import annotations

import html
import re
from datetime import date
from pathlib import Path

import pandas as pd
import streamlit as st

from src.briefing import generate_briefing_text
from src.nba import (
    GROWTH_LEVER_ACTIONS,
    draft_growth_lever_stage,
    draft_self_serve_nudge_stage,
    explain_growth_lever_default,
)
from src.pipeline import run_batch_pipeline, run_pipeline
from src.fleek_iq import build_prompt, explain
from src.scoring import compute_health_score, internal_recommendation
from src.segmentation import ACCOUNT_MANAGED, SELF_SERVE, account_tags
from src.state import (
    DEFAULT_DB_PATH,
    STAGE_ACTIONED,
    STAGE_FOLLOW_UP,
    STAGE_NEW,
    add_note,
    add_task,
    complete_task,
    get_by_stage,
    get_notes,
    get_task_summary,
    get_tasks,
    mark_actioned,
    undo_action,
)

WORKBOOK_PATH = Path("data/raw/portfolio.xlsx")
BATCH_UPLOAD_PATH = Path("data/raw/batch_upload.xlsx")
BRIEFINGS_DIR = Path("data/briefings")
LOGO_PATH = Path(__file__).parent / "static" / "fleek_logo.png"

st.set_page_config(page_title="Fleek Retention Dashboard", layout="wide")

# ---------------------------------------------------------------------
# Brand theme: fonts + the sage/mustard/rust semantic colors used by the
# tag/badge/stepper helpers below. Base widget colors (background, primary
# accent, text) come from .streamlit/config.toml instead, since Streamlit
# picks those up natively.
# ---------------------------------------------------------------------
THEME_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap');

html, body, [class*="css"] {
    font-family: 'Inter', sans-serif;
    font-weight: 400;
}
h1 {
    font-family: 'Inter', sans-serif !important;
    font-weight: 800 !important;
    letter-spacing: 0.01em;
}
h2, h3 {
    font-family: 'Inter', sans-serif !important;
    font-weight: 600 !important;
    letter-spacing: 0.01em;
}

/* Segment tags */
.tag {
    display: inline-block;
    padding: 2px 10px;
    border-radius: 12px;
    font-size: 0.75rem;
    font-weight: 500;
    margin-right: 4px;
}
.tag-sage    { background: #E4EDE5; color: #3F5B43; border: 1px solid #6B8F71; }
.tag-mustard { background: #FBEFC2; color: #7A5C00; border: 1px solid #D9A800; }
.tag-rust    { background: #F6DCD2; color: #7A2F16; border: 1px solid #C1502E; }
.tag-neutral { background: #EFEAE0; color: #4A4640; border: 1px solid #B9B2A6; }

/* Health score badge */
.badge {
    display: inline-block;
    padding: 2px 10px;
    border-radius: 12px;
    font-size: 0.75rem;
    font-weight: 500;
}
.badge-sage    { background: #6B8F71; color: #FDFBF6; }
.badge-mustard { background: #D9A800; color: #FDFBF6; }
.badge-rust    { background: #C1502E; color: #FDFBF6; }

/* Pipeline card hierarchy: line 1 (account + score) is the loudest
   element, tags are secondary, status/meta lines step down in size and
   drop pill styling entirely so nothing below line 1 competes with it. */
.card-line1 {
    font-size: 1.05rem;
    font-weight: 700;
    color: #1C1A17;
}
.card-line1 .badge {
    font-size: 0.85rem;
    padding: 2px 12px;
    vertical-align: middle;
}
.card-tags {
    margin-top: 4px;
}
.card-status {
    margin-top: 4px;
    font-size: 0.8rem;
    font-weight: 400;
    color: #6A655C;
}
.card-meta {
    margin-top: 2px;
    font-size: 0.72rem;
    font-weight: 400;
    color: #9A948A;
}
.card-meta-rust { color: #C1502E; }

/* Health score factor breakdown */
.badge-inline {
    display: inline-block;
    font-weight: 700;
}
.badge-inline-sage { color: #6B8F71; }
.badge-inline-rust { color: #C1502E; }

/* Internal-only AM recommendation -- deliberately distinct from the
   customer-facing draft below it (Drafted outreach), so there's no chance
   of mistaking internal account-health guidance for something that gets
   sent. */
.internal-note-box {
    background: #F6DCD2;
    border: 1px solid #C1502E;
    border-left: 4px solid #C1502E;
    border-radius: 8px;
    padding: 10px 14px;
    margin: 12px 0;
}
.internal-note-label {
    font-size: 0.72rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.03em;
    color: #7A2F16;
    margin-bottom: 4px;
}
.internal-note-body {
    font-size: 0.88rem;
    color: #4A4640;
}

/* Stage stepper */
.stepper-step {
    font-weight: 600;
    padding: 2px 8px;
    border-radius: 6px;
}
.stepper-current   { color: #1C1A17; background: rgba(245, 196, 0, 0.30); }
.stepper-completed { color: #4A4640; }
.stepper-upcoming  { color: #B9B2A6; }

/* Card / notes containers, matching the Paper card background */
div[data-testid="stVerticalBlockBorderWrapper"] {
    background-color: #F6F1E7;
    border-color: #D9A800 !important;
    border-radius: 10px;
}

/* Overview: section headers above the custom-HTML widgets below */
.ov-section-title {
    font-size: 1.1rem;
    font-weight: 700;
    color: #1C1A17;
    margin-bottom: 2px;
}
.ov-section-sub {
    font-size: 0.82rem;
    color: #6A655C;
    margin-bottom: 14px;
}

/* Overview: Portfolio at a glance -- horizontal stacked bar */
.ov-stackbar {
    display: flex;
    width: 100%;
    height: 30px;
    border-radius: 8px;
    overflow: hidden;
    background: #EFEAE0;
}
.ov-stackbar-seg {
    height: 100%;
    box-sizing: border-box;
    border-right: 2px solid #F6F1E7;
}
.ov-stackbar-seg:last-child {
    border-right: none;
}
.ov-legend {
    display: flex;
    flex-wrap: wrap;
    gap: 8px 20px;
    margin-top: 12px;
}
.ov-legend-item {
    display: flex;
    align-items: center;
    gap: 7px;
    font-size: 0.83rem;
    color: #4A4640;
}
.ov-legend-swatch {
    width: 11px;
    height: 11px;
    border-radius: 3px;
    flex-shrink: 0;
}
.ov-legend-count {
    color: #9A948A;
}

/* Overview: GMV by region -- horizontal bar list */
.ov-region-row {
    display: flex;
    align-items: center;
    gap: 12px;
    margin-bottom: 9px;
}
.ov-region-label {
    width: 60px;
    flex-shrink: 0;
    font-size: 0.85rem;
    font-weight: 600;
    color: #1C1A17;
}
.ov-region-track {
    flex: 1;
    background: #EFEAE0;
    border-radius: 6px;
    height: 20px;
    overflow: hidden;
}
.ov-region-fill {
    height: 100%;
    border-radius: 6px;
}
.ov-region-value {
    width: 100px;
    flex-shrink: 0;
    text-align: right;
    font-size: 0.82rem;
    font-weight: 500;
    color: #4A4640;
}

/* Overview: Needs attention first -- ranked list rows */
.ov-attn-rank {
    font-size: 0.95rem;
    font-weight: 700;
    color: #B9B2A6;
    width: 22px;
    flex-shrink: 0;
}
.ov-attn-account {
    font-weight: 700;
    color: #1C1A17;
}
.ov-attn-action {
    font-size: 0.8rem;
    color: #6A655C;
    margin-top: 1px;
}

/* Pipeline cards only (identified by their st.container(key=f"card_...")):
   a fixed min-height so every card in a column lines up regardless of
   content. Sized to comfortably fit the max realistic case -- 2 tags +
   status line + task line + note line + button -- so short-content cards
   just get extra whitespace below the button instead of a ragged column.
   Targets the bordered block itself directly (this Streamlit version
   doesn't emit a separate stVerticalBlockBorderWrapper testid), scoped by
   its own container key so it doesn't affect other bordered containers
   (Account Overview boxes, notes/tasks lists). */
div[data-testid="stVerticalBlock"][class*="st-key-card_"] {
    min-height: 230px;
}

/* Spacer above the card's "View details ->" button. Anchored to the
   button itself (not to whatever content happens to precede it) so the
   gap is unconditional -- present whether the card's last line above the
   button is tags alone, tags + task line, tags + note line, or both. */
div[data-testid="stVerticalBlockBorderWrapper"] div[data-testid="stButton"] {
    margin-top: 12px;
}

/* Sidebar nav: plain-text items, no radio dot, active item gets a
   rounded mustard pill behind just its own label (Zoho-style). */
section[data-testid="stSidebar"] div[data-testid="stRadioGroup"] label[data-testid="stRadioOption"] > div > div > *:not([data-testid="stMarkdownContainer"]) {
    display: none;
}
section[data-testid="stSidebar"] div[data-testid="stRadioGroup"] label[data-testid="stRadioOption"] {
    border-radius: 999px;
    padding: 6px 16px;
    margin-bottom: 2px;
    background: transparent;
}
section[data-testid="stSidebar"] div[data-testid="stRadioGroup"] label[data-testid="stRadioOption"] p {
    color: #4A4640;
    font-weight: 500;
}
section[data-testid="stSidebar"] div[data-testid="stRadioGroup"] label[data-testid="stRadioOption"][data-selected="true"] {
    background: #F5C400;
}
section[data-testid="stSidebar"] div[data-testid="stRadioGroup"] label[data-testid="stRadioOption"][data-selected="true"] p {
    color: #1C1A17;
    font-weight: 700;
}

/* ---------------------------------------------------------------------
   Fleek IQ: floating chat widget, pinned bottom-right above the rest of
   the dashboard. Both the collapsed launcher and the expanded panel are
   ordinary Streamlit containers (st.container(key=...)) lifted out of
   document flow via position: fixed on their key-scoped wrapper div --
   the same "st-key-*" targeting already used above for pipeline cards
   and the sidebar nav, so it follows an already-proven pattern in this
   app rather than a new/untested CSS trick. --------------------------- */
div[data-testid="stVerticalBlock"][class*="st-key-fleek_iq_launcher"] {
    position: fixed !important;
    bottom: 22px;
    right: 22px;
    z-index: 9999;
    width: 60px !important;
    min-width: 60px !important;
}
div[data-testid="stVerticalBlock"][class*="st-key-fleek_iq_launcher"] button {
    width: 60px;
    height: 60px;
    border-radius: 50%;
    background: #1C1A17;
    border: 3px solid #F5C400;
    color: #F5C400;
    font-weight: 700;
    font-size: 0.95rem;
    box-shadow: 0 6px 18px rgba(28, 26, 23, 0.35);
    padding: 0;
}
div[data-testid="stVerticalBlock"][class*="st-key-fleek_iq_launcher"] button:hover {
    border-color: #FBEFC2;
}

div[data-testid="stVerticalBlock"][class*="st-key-fleek_iq_panel"] {
    position: fixed !important;
    bottom: 22px;
    right: 22px;
    z-index: 9999;
    width: 380px !important;
    max-width: calc(100vw - 32px) !important;
    background: #FDFBF6;
    border: 1px solid #D9A800;
    border-radius: 16px;
    box-shadow: 0 16px 44px rgba(28, 26, 23, 0.35);
    padding: 0 !important;
    overflow: hidden;
}
div[data-testid="stVerticalBlock"][class*="st-key-fleek_iq_panel"] div[data-testid="stForm"] {
    border: none;
    padding: 4px 14px 14px 14px;
}
div[data-testid="stVerticalBlock"][class*="st-key-fleek_iq_panel"] div[data-testid="stHorizontalBlock"] {
    align-items: center;
}

.fiq-header {
    background: #F5C400;
    padding: 10px 12px 10px 16px;
    display: flex;
    align-items: center;
    gap: 10px;
}
.fiq-wordmark { font-weight: 500; font-size: 1.05rem; color: #1C1A17; }
.fiq-close-btn button {
    background: transparent;
    border: none;
    color: #1C1A17;
    font-weight: 700;
}
.fiq-body {
    max-height: 360px;
    overflow-y: auto;
    padding: 14px 14px 4px 14px;
    display: flex;
    flex-direction: column;
    gap: 10px;
}
.fiq-empty {
    color: #9A948A;
    font-size: 0.82rem;
    text-align: center;
    padding: 18px 10px;
}
.fiq-bubble-user {
    align-self: flex-end;
    background: #F6F1E7;
    color: #1C1A17;
    border-radius: 12px 12px 2px 12px;
    padding: 8px 12px;
    max-width: 85%;
    font-size: 0.86rem;
    white-space: pre-wrap;
}
.fiq-bubble-assistant {
    align-self: flex-start;
    background: #FFFFFF;
    border: 1px solid #EFEAE0;
    color: #1C1A17;
    border-radius: 12px 12px 12px 2px;
    padding: 8px 12px;
    max-width: 92%;
    font-size: 0.86rem;
    white-space: pre-wrap;
}
.fiq-chips {
    margin-top: 6px;
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
}
.fiq-chip {
    background: #F6F1E7;
    border: 1px solid #D9A800;
    color: #7A5C00;
    border-radius: 10px;
    padding: 1px 8px;
    font-size: 0.68rem;
    font-weight: 600;
    white-space: nowrap;
}
</style>
"""
st.markdown(THEME_CSS, unsafe_allow_html=True)

# Matches a trailing email sign-off paragraph like "Best,\nThe Fleek Team" or
# "Regards,\nThe Fleek Team" so it can be dropped from the Text tab — text
# messages don't carry email-style sign-offs.
_SIGNOFF_RE = re.compile(r"^\w+,\s*The Fleek Team$", re.IGNORECASE)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.?!])\s+")
# Roughly the point a message stops reading like a text and starts reading
# like a forwarded email; past this, the Text tab trims to opening + ask.
_TEXT_LENGTH_THRESHOLD = 280


def _strip_signoff(message: str) -> list[str]:
    """Paragraphs of a drafted email-style message with the trailing
    sign-off paragraph dropped."""
    paragraphs = [p.strip() for p in message.strip().split("\n\n") if p.strip()]
    return [p for p in paragraphs if not _SIGNOFF_RE.match(re.sub(r"\s+", " ", p))]


def _format_for_text(message: str) -> str:
    """Reformat a drafted email-style message into a short, casual text:
    sign-off dropped, and if what's left still runs long for a text,
    trimmed to its opening line plus its closing ask."""
    paragraphs = _strip_signoff(message)
    normalized = re.sub(r"\s+", " ", " ".join(paragraphs)).strip()

    if len(normalized) <= _TEXT_LENGTH_THRESHOLD:
        return normalized

    sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(normalized) if s.strip()]
    if len(sentences) <= 2:
        return normalized
    return " ".join([sentences[0], sentences[-1]])


def _pct(value, decimals: int = 0) -> str:
    if value is None or pd.isna(value):
        return "an unclear amount"
    return f"{value:.{decimals}f}%"


def _call_script_migration_play(row) -> dict[str, str]:
    broker_pct = _pct(row.get("broker_reliance_pct"))
    return {
        "opening": f"Mention: {broker_pct} of their orders still go through their AM.",
        "key_point": (
            "Ordering directly in the product is faster for routine orders — no waiting on a "
            "reply. Their AM is still there for anything that needs a human."
        ),
        "pushback": (
            "If they worry about losing support, reassure them their AM relationship doesn't "
            "change — this just adds a faster option for routine reorders."
        ),
        "close": "Offer a two-minute walkthrough of self-serve ordering.",
    }


def _call_script_win_back(row) -> dict[str, str]:
    return {
        "opening": "Mention: their spend has dropped to $0 over the past few months.",
        "key_point": (
            "We want to know if something changed, or if we made ordering harder than it "
            "should be — happy to fix it."
        ),
        "pushback": (
            "If they raise a specific frustration, acknowledge it directly and offer to loop "
            "in the right person to resolve it."
        ),
        "close": "Ask what it would take to get them ordering again, and offer a follow-up call.",
    }


def _call_script_retention_checkin(row) -> dict[str, str]:
    trend = row.get("gmv_trend_pct")
    drop_pct = _pct(abs(trend)) if trend is not None and not pd.isna(trend) else "a noticeable amount"
    return {
        "opening": f"Mention: order volume is down about {drop_pct} over the past few months.",
        "key_point": (
            "Wanted to flag it early — ask if anything's changed: pricing, product fit, "
            "point of contact."
        ),
        "pushback": (
            "If they say everything's fine, gently probe for a specific reason — early "
            "signals like this are usually explainable."
        ),
        "close": "Offer a quick follow-up call to talk it through.",
    }


def _call_script_bundle_nudge(row) -> dict[str, str]:
    bundle_pct = _pct(row.get("bundle_gmv_share_pct"))
    return {
        "opening": f"Mention: only {bundle_pct} of their GMV has gone through bundles.",
        "key_point": "Bundling their frequently-ordered items saves time on their next order.",
        "pushback": "If they're unsure how it works, offer to walk them through it right now.",
        "close": "Ask if they want to set up their first bundle together on the call.",
    }


def _call_script_offer_tool_nudge(row) -> dict[str, str]:
    return {
        "opening": "Mention: they've been ordering at list price without trying the make-an-offer tool.",
        "key_point": "They can negotiate pricing directly in the product on items they're already browsing.",
        "pushback": (
            "If they think it sounds too good to be true, reassure them it's a standard "
            "pricing tool on the platform."
        ),
        "close": "Ask if they want to try it live on an item during the call.",
    }


def _call_script_build_a_bundle_nudge(row) -> dict[str, str]:
    handpick = row.get("handpick_orders")
    bundled = row.get("bundle_orders")
    handpick_str = "an unclear number of" if handpick is None or pd.isna(handpick) else f"{handpick:.0f}"
    bundled_str = "an unclear number of" if bundled is None or pd.isna(bundled) else f"{bundled:.0f}"
    return {
        "opening": (
            f"Mention: {handpick_str} handpicked orders in the last 6 months vs. "
            f"{bundled_str} through pre-made bundles."
        ),
        "key_point": (
            "The build-a-bundle tool lets them save their own selections as a reusable "
            "bundle for one-click reordering."
        ),
        "pushback": (
            "If they say their picks vary too much to bundle, point out it's editable any "
            "time — not a fixed list."
        ),
        "close": "Offer to set up their first custom bundle together on the call.",
    }


def _call_script_chat_nudge(row) -> dict[str, str]:
    return {
        "opening": "Mention: they've been ordering steadily but haven't used chat with us yet.",
        "key_point": "Chat is there for quick questions on sizing, availability, or anything else.",
        "pushback": "If they say they'd rather call, let them know chat is just another option, not a replacement.",
        "close": "Ask them to try it on their next question, big or small.",
    }


def _call_script_video_call_nudge(row) -> dict[str, str]:
    return {
        "opening": (
            "Mention: they've been ordering steadily but haven't done a video call with us "
            "yet (0 so far)."
        ),
        "key_point": (
            "A quick 15-minute video call is a chance for a live walkthrough or to talk "
            "through their account."
        ),
        "pushback": "If they're pressed for time, offer to keep it to 15 minutes or less.",
        "close": "Offer to grab 15 minutes on video this week.",
    }


CALL_SCRIPTS = {
    "Self-Serve Nudge": _call_script_migration_play,
    "Win-back play": _call_script_win_back,
    "Retention check-in": _call_script_retention_checkin,
    "Build-a-Bundle nudge": _call_script_build_a_bundle_nudge,
    "Bundle nudge": _call_script_bundle_nudge,
    "Offer tool nudge": _call_script_offer_tool_nudge,
    "Chat nudge": _call_script_chat_nudge,
    "Video call nudge": _call_script_video_call_nudge,
}

CALL_SCRIPT_LABELS = [
    ("opening", "Opening line"),
    ("key_point", "Key point to make"),
    ("pushback", "If they push back"),
    ("close", "Close with"),
]


def _render_call_script(row, action: str) -> None:
    """Talking-points script for the AM to use on an actual phone call —
    not a message to send, so no copy button."""
    builder = CALL_SCRIPTS.get(action)
    if builder is None:
        st.caption("No call script available for this action yet.")
        return
    script = builder(row)
    for field_key, label in CALL_SCRIPT_LABELS:
        with st.container(border=True):
            st.markdown(f"**{label}**")
            st.write(script[field_key])


def _run_and_store(filepath) -> None:
    drafted_df, summary = run_pipeline(filepath, db_path=DEFAULT_DB_PATH)
    st.session_state.df = drafted_df
    st.session_state.sync_summary = summary


def _run_batch_and_store(filepath) -> None:
    """Batch-uploader counterpart to `_run_and_store`: merges a new-accounts
    batch into the already-loaded portfolio (`st.session_state.df`) instead
    of requiring the uploaded file to be a full two-sheet workbook."""
    drafted_df, summary = run_batch_pipeline(
        st.session_state.df, filepath, db_path=DEFAULT_DB_PATH
    )
    st.session_state.df = drafted_df
    st.session_state.sync_summary = summary


# ---------------------------------------------------------------------
# Pipeline board (Kanban) — columns are contact stage (New / Actioned /
# Follow-up), not segment. Segment (plus an at-risk detail, when it adds
# information) shows as tag(s) on each card instead.
# ---------------------------------------------------------------------
STAGES = [STAGE_NEW, STAGE_ACTIONED, STAGE_FOLLOW_UP]

NO_ACTION = "None"


def _score_color(score: int) -> str:
    """Brand color tier for a health score: sage (healthy), mustard
    (watch), rust (at-risk)."""
    if score >= 70:
        return "sage"
    if score >= 40:
        return "mustard"
    return "rust"


def _score_badge_html(score: int, arrow: str) -> str:
    color = _score_color(score)
    return f'<span class="badge badge-{color}">[{score}] {arrow}</span>'


def _tag_category(tag: str) -> str:
    """Brand color tier for a segment/at-risk-detail tag: rust for the
    fully-churned "Gone Cold" signal, mustard for the still-recoverable
    "At Risk" caution signal or a growth opportunity, sage for everything
    else (healthy or a routine nudge)."""
    if tag == "Already Gone":
        return "rust"
    if tag in ("Declining", "Growth Headroom"):
        return "mustard"
    return "sage"


SEGMENT_DISPLAY_NAMES = {
    "Declining": "At Risk",
    "Already Gone": "Gone Cold",
    "Growth Headroom": "Opportunity",
    "Self-Serve, No Headroom": "Steady",
}

# Solid brand fills for tags and badges elsewhere (Pipeline board cards),
# keyed by the tier _tag_category assigns each segment/at-risk-detail tag.
_TAG_CATEGORY_FILL = {
    "sage": "#6B8F71",
    "mustard": "#D9A800",
    "rust": "#C1502E",
}


def _overview_bucket(row) -> str:
    """Overview "Portfolio at a glance" bucket for one account: the
    is_at_risk/at_risk_detail flag takes priority over the primary segment,
    so an account flagged at-risk is bucketed as such regardless of which
    primary segment (e.g. Broker-Reliant, Growth Headroom) it's in --
    matching the Segment filter's treatment of the same flag (the filter
    reuses this same function). Each account lands in exactly one of the
    5 buyer-facing groups."""
    if row.get("is_at_risk") and row.get("at_risk_detail") == "Already Gone":
        return "Gone Cold"
    if row.get("is_at_risk") and row.get("at_risk_detail") == "Declining":
        return "At Risk"
    segment = row["segment"]
    if segment == "Broker-Reliant":
        return "Self-Serve Nudge"
    if segment == "Growth Headroom":
        return "Opportunity"
    return "Steady"


# Distinct fills for the "Portfolio at a glance" stacked bar / legend,
# forming a health-to-risk gradient (sage -> mustard -> amber -> rust).
# Kept separate from _TAG_CATEGORY_FILL's 3-tier scheme, which stays as-is
# for Pipeline board tags/badges.
OVERVIEW_BUCKET_COLORS = {
    "Steady": "#6B8F71",
    "Opportunity": "#F5C400",
    "Self-Serve Nudge": "#D9A800",
    "At Risk": "#E0791E",
    "Gone Cold": "#C1502E",
}

OVERVIEW_BUCKET_ORDER = [
    "Steady",
    "Opportunity",
    "Self-Serve Nudge",
    "At Risk",
    "Gone Cold",
]


def _tag_html(tag: str) -> str:
    category = _tag_category(tag)
    display_tag = SEGMENT_DISPLAY_NAMES.get(tag, tag)
    return f'<span class="tag tag-{category}">{html.escape(str(display_tag))}</span>'


_segment_tags = account_tags


def _note_count_text(count: int) -> str:
    return f"{count} note{'s' if count != 1 else ''}"


def _task_status_text(summary: dict) -> str:
    """Plain-text status for the single most urgent incomplete task, or ""
    if the account has no open tasks. Overdue reads in rust (text color
    only, no pill); anything upcoming (including due today) reads neutral."""
    if summary["next_due_date"] is None:
        return ""
    due = date.fromisoformat(summary["next_due_date"])
    delta_days = (due - date.today()).days
    if delta_days < 0:
        days = abs(delta_days)
        label = f"Overdue by {days} day{'s' if days != 1 else ''}"
        return f'<span class="card-meta-rust">{label}</span>'
    if delta_days == 0:
        return "Due today"
    return f"Due in {delta_days} day{'s' if delta_days != 1 else ''}"


def _status_line(row) -> str:
    """Card status text: stage-driven, except "New" always reads as the
    "not yet actioned" placeholder (so every card fills this line, whether
    with real status or a placeholder) and a resolved ("None") action
    always reads as no-action-needed regardless of which post-New stage it
    settled in."""
    if row["status"] == STAGE_NEW:
        return "Not yet actioned"
    if row["action"] == NO_ACTION:
        return "No action needed"
    if row["status"] == STAGE_ACTIONED:
        return f"Actioned {row['actioned_date']}"
    return f"Follow-up needed (touch {row['touch_count']})"


SEGMENT_FILTER_OPTIONS = [
    "All",
    "Steady",
    "Opportunity",
    "Gone Cold",
    "At Risk",
    "Self-Serve Nudge",
]


def _segment_filter_mask(df, segment: str):
    """Boolean mask for the Segment dropdown. Reuses _overview_bucket --
    the exact same categorization already built and tested for the
    Portfolio at a glance bar -- so an account lands in the same one of
    the 5 buyer-facing buckets everywhere in the app."""
    return df.apply(_overview_bucket, axis=1) == segment


def _apply_filters(
    df, region: str, persona: str, ownership: str, segment: str, account_id_search: str = ""
):
    filtered = df
    if region != "All":
        filtered = filtered[filtered["region"] == region]
    if persona != "All":
        filtered = filtered[filtered["buyer_persona"] == persona]
    if ownership != "All":
        filtered = filtered[filtered["ownership"] == ownership]
    if segment != "All":
        filtered = filtered[_segment_filter_mask(filtered, segment)]
    if account_id_search.strip():
        filtered = filtered[
            filtered["account_id"].str.contains(account_id_search.strip(), case=False, na=False)
        ]
    return filtered


def _stage_accounts(df, stage: str):
    """Accounts from the (already filtered) dataframe currently at `stage`,
    joined with their stage bookkeeping (status/touch_count/actioned_date)."""
    state_df = get_by_stage(stage, db_path=DEFAULT_DB_PATH)
    return df.merge(
        state_df[["account_id", "status", "touch_count", "actioned_date"]],
        on="account_id",
        how="inner",
    )


def _render_card(row) -> None:
    """One Kanban card: a compact summary that navigates to the account's
    dedicated Account Overview page when clicked, rather than expanding
    inline (accounts_details() is what used to live here). Also carries a
    selection checkbox so the card can be included in a bulk action."""
    account_id = row["account_id"]
    score, factors = compute_health_score(row)
    arrow = "↑" if (factors[0]["direction"] == "up" if factors else True) else "↓"

    tags = " ".join(_tag_html(tag) for tag in _segment_tags(row))
    status_line = _status_line(row)

    note_count = len(get_notes(account_id, db_path=DEFAULT_DB_PATH))
    task_summary = get_task_summary(account_id, db_path=DEFAULT_DB_PATH)
    task_text = _task_status_text(task_summary)
    task_label = task_text if task_text else "Add task"
    note_label = _note_count_text(note_count) if note_count > 0 else "Add note"

    # Line 1 (loudest): account_id + health score badge only.
    label = f'<div class="card-line1">{html.escape(account_id)}  ·  {_score_badge_html(score, arrow)}</div>'
    # Line 2 (secondary): segment / at-risk tags.
    if tags:
        label += f'<div class="card-tags">{tags}</div>'
    # Line 3 (tertiary): plain status text, always labeled -- no bare dates.
    # "New" cards get the "Not yet actioned" placeholder here instead of
    # nothing, so every card has the same number of lines.
    label += f'<div class="card-status">{html.escape(status_line)}</div>'
    # Line 4 (quietest): task due, above the note count -- plain text, no pills.
    label += f'<div class="card-meta">{task_label}</div>'
    label += f'<div class="card-meta">{html.escape(note_label)}</div>'

    selected_ids = st.session_state.selected_account_ids

    with st.container(border=True, key=f"card_{account_id}"):
        checkbox_col, label_col = st.columns([1, 9])
        with checkbox_col:
            checked = st.checkbox(
                "Select",
                value=account_id in selected_ids,
                key=f"select_{account_id}",
                label_visibility="collapsed",
            )
        with label_col:
            st.markdown(label, unsafe_allow_html=True)

        if checked:
            selected_ids.add(account_id)
        else:
            selected_ids.discard(account_id)

        if st.button("View details →", key=f"view_{account_id}", use_container_width=True):
            st.session_state.selected_account = account_id
            _clear_selection()
            st.session_state.show_bulk_preview = False
            st.rerun()


def _clear_selection() -> None:
    """Clear selected_account_ids and queue the underlying checkbox widgets
    to be unchecked on the *next* run. A keyed checkbox's own session_state
    value persists across reruns regardless of the `value=` argument, so
    clearing the tracking set alone would leave the boxes checked and have
    them silently repopulate the set on the next render. Their widget state
    can't be overwritten this run either, since they're already instantiated
    by the time a bulk-action button click is handled — so the actual reset
    happens in `_apply_pending_checkbox_clear`, called before any checkboxes
    are created on the next run."""
    st.session_state.pending_checkbox_clear = set(st.session_state.selected_account_ids)
    st.session_state.selected_account_ids = set()


def _apply_pending_checkbox_clear() -> None:
    """Uncheck any checkboxes queued by `_clear_selection` on a prior run.
    Must run before the board (re)creates its checkbox widgets."""
    for account_id in st.session_state.get("pending_checkbox_clear", ()):
        st.session_state[f"select_{account_id}"] = False
    st.session_state.pending_checkbox_clear = set()


def _selected_rows(df: pd.DataFrame, account_ids: set):
    """Rows (joined with stage bookkeeping) for a set of selected account
    ids, regardless of stage or the board's current filters."""
    all_state = pd.concat(
        [get_by_stage(stage, db_path=DEFAULT_DB_PATH) for stage in STAGES],
        ignore_index=True,
    )
    merged = df.merge(
        all_state[["account_id", "status", "touch_count", "actioned_date"]],
        on="account_id",
        how="inner",
    )
    return merged[merged["account_id"].isin(account_ids)]


def _render_bulk_actions(df: pd.DataFrame, placeholder) -> None:
    """Toolbar for the accounts currently selected via card checkboxes:
    an instant bulk mark-as-actioned, and a preview-then-mark flow that
    shows each selected account's own drafted message first.

    Drawn into a caller-provided `st.empty()` placeholder rather than
    just `return`-ing when there's nothing selected. Relying on a bare
    `return` to make Streamlit drop a previously-drawn block depends on
    it correctly pruning trailing deltas for a container that isn't
    recreated on a later run — `placeholder.empty()` clears it directly
    instead, so the toolbar's disappearance doesn't depend on that."""
    selected_ids = st.session_state.selected_account_ids
    if not selected_ids:
        placeholder.empty()
        return

    with placeholder.container():
        st.divider()
        count = len(selected_ids)
        mark_col, preview_col = st.columns(2)

        if mark_col.button(f"Mark {count} as Actioned", key="bulk_mark_actioned"):
            for account_id in list(selected_ids):
                mark_actioned(account_id, db_path=DEFAULT_DB_PATH)
            st.success(f"{count} accounts marked as actioned")
            _clear_selection()
            st.rerun()

        if preview_col.button(f"Generate messages for {count} selected", key="bulk_generate_messages"):
            st.session_state.show_bulk_preview = True

        if st.session_state.get("show_bulk_preview"):
            st.subheader("Drafted messages for selected accounts")
            preview_rows = _selected_rows(df, selected_ids)
            for _, row in preview_rows.iterrows():
                with st.container(border=True):
                    st.markdown(f"**{row['account_id']}**")
                    if row["action"] == NO_ACTION:
                        st.caption("No action needed.")
                        continue
                    variants_by_tone = {variant["tone"]: variant for variant in row["draft_variants"]}
                    variant = variants_by_tone.get("Direct", row["draft_variants"][0])
                    st.write(f"**Action:** {row['action']}")
                    st.text_input(
                        "Subject",
                        value=variant["subject"],
                        key=f"bulk_subject_{row['account_id']}",
                        disabled=True,
                    )
                    st.text_area(
                        "Message",
                        value=variant["message"],
                        height=150,
                        key=f"bulk_message_{row['account_id']}",
                        disabled=True,
                    )

            if st.button(f"Mark all {count} as actioned", key="bulk_mark_actioned_after_preview"):
                for account_id in list(selected_ids):
                    mark_actioned(account_id, db_path=DEFAULT_DB_PATH)
                st.success(f"{count} accounts marked as actioned")
                _clear_selection()
                st.session_state.show_bulk_preview = False
                st.rerun()


def _account_with_state(df: pd.DataFrame, account_id: str):
    """Look up one account by id, joined with its stage bookkeeping,
    regardless of the Kanban board's current filters — used by the Account
    Overview page, which should stay reachable even if a filter would have
    hidden the card that linked to it. Returns None if not found."""
    all_state = pd.concat(
        [get_by_stage(stage, db_path=DEFAULT_DB_PATH) for stage in STAGES],
        ignore_index=True,
    )
    merged = df.merge(
        all_state[["account_id", "status", "touch_count", "actioned_date"]],
        on="account_id",
        how="inner",
    )
    match = merged[merged["account_id"] == account_id]
    if match.empty:
        return None
    return match.iloc[0]


def _render_stage_stepper(current_stage: str) -> None:
    current_index = STAGES.index(current_stage)
    steps = []
    for i, stage in enumerate(STAGES):
        if i < current_index:
            css_class, dot = "stepper-completed", "●"
        elif i == current_index:
            css_class, dot = "stepper-current", "●"
        else:
            css_class, dot = "stepper-upcoming", "○"
        steps.append(f'<span class="stepper-step {css_class}">{dot} {stage}</span>')
    st.markdown(
        "&nbsp;&nbsp;→&nbsp;&nbsp;".join(steps), unsafe_allow_html=True
    )


def _render_account_overview(row) -> None:
    """The dedicated Account Overview page a Kanban card navigates to."""
    account_id = row["account_id"]
    score, factors = compute_health_score(row)
    arrow = "↑" if (factors[0]["direction"] == "up" if factors else True) else "↓"

    if st.button("← Back to Pipeline", key="back_to_pipeline"):
        st.session_state.selected_account = None
        st.rerun()

    st.title(account_id)
    st.markdown(
        f"## {_score_badge_html(score, arrow)}  Health Score", unsafe_allow_html=True
    )
    st.caption(f"{row['ownership']} · {row['region']} · {row['buyer_persona']}")

    _render_stage_stepper(row["status"])

    st.markdown(
        " ".join(_tag_html(tag) for tag in _segment_tags(row)), unsafe_allow_html=True
    )
    status_line = _status_line(row)
    if status_line:
        st.caption(status_line)

    if row["is_at_risk"]:
        detail = row["at_risk_detail"]
        st.warning(f"At risk: {SEGMENT_DISPLAY_NAMES.get(detail, detail)}")

    st.divider()
    st.subheader("Account numbers")
    trend_display = (
        f"{row['gmv_trend_pct']:.0f}%" if row["has_trend_baseline"] else "No baseline"
    )
    account_numbers = [
        ("Region", f"{row['region']}"),
        ("Ownership", f"{row['ownership']}"),
        ("GMV (6m)", f"${row['gmv_total_6m']:,.0f}"),
        ("Orders (6m)", f"{row['orders_6m']:,.0f}"),
        ("App active days", f"{row['app_active_days_6m']:.0f}"),
        ("Broker reliance", f"{row['broker_reliance_pct']:.0f}%"),
        ("PDP views (6m)", f"{row['pdp_views_6m']:.0f}"),
        ("Bundle share", f"{row['bundle_gmv_share_pct']:.0f}%"),
        ("GMV trend", trend_display),
        ("Make an offer (6m)", f"{row['make_an_offer_6m']:.0f}"),
    ]
    left_col, right_col = st.columns(2)
    for i, (num_label, num_value) in enumerate(account_numbers):
        target_col = left_col if i % 2 == 0 else right_col
        target_col.markdown(f"{num_label}: **{num_value}**")

    st.divider()
    st.subheader("Health score breakdown")
    for factor in factors:
        factor_arrow = "↑" if factor["direction"] == "up" else "↓"
        factor_color = "sage" if factor["impact"] == "positive" else "rust"
        st.markdown(
            f'<span class="badge-inline badge-inline-{factor_color}">{factor_arrow}</span> '
            f'{html.escape(factor["label"])}',
            unsafe_allow_html=True,
        )

    internal_note = internal_recommendation(row, score)
    if internal_note:
        st.markdown(
            '<div class="internal-note-box">'
            '<div class="internal-note-label">Internal only — not sent to customer</div>'
            f'<div class="internal-note-body">{html.escape(internal_note)}</div>'
            '</div>',
            unsafe_allow_html=True,
        )

    st.divider()
    if row["action"] == NO_ACTION:
        st.caption("No action needed.")
    else:
        st.subheader("Drafted outreach")

        touch_stage = None
        selected_action = row["action"]
        # Empty for every action except an overridable growth lever, where it
        # namespaces the subject/message widget keys by the currently
        # selected lever — otherwise Streamlit would keep showing the
        # previously selected lever's text after the dropdown changes, since
        # a widget key that doesn't change keeps its old value across reruns.
        widget_key_suffix = ""

        if row["segment"] == "Growth Headroom" and row["action"] in GROWTH_LEVER_ACTIONS:
            st.caption(explain_growth_lever_default(row))
            selected_action = st.selectbox(
                "Growth lever",
                GROWTH_LEVER_ACTIONS,
                index=GROWTH_LEVER_ACTIONS.index(row["action"]),
                key=f"lever_{account_id}",
            )
            widget_key_suffix = f"_{selected_action}"
            st.write(f"**Action:** {selected_action}")
            # Overriding to a different lever than the auto-selected one is
            # a genuinely new conversation (e.g. never having mentioned
            # bundles before), so it starts at Touch 1 regardless of the
            # auto-selected lever's real touch_count from the state DB.
            touch_count = row.get("touch_count") if selected_action == row["action"] else 0
            touch_stage, variants = draft_growth_lever_stage(row, selected_action, touch_count)
        elif row["action"] == "Self-Serve Nudge":
            st.write(f"**Action:** {row['action']}")
            touch_stage, variants = draft_self_serve_nudge_stage(
                row, row.get("touch_count")
            )
        else:
            st.write(f"**Action:** {row['action']}")
            variants = row["draft_variants"]

        variants_by_tone = {variant["tone"]: variant for variant in variants}
        tone = st.radio(
            "Tone",
            list(variants_by_tone),
            key=f"tone_{account_id}",
            horizontal=True,
        )
        variant = variants_by_tone[tone]

        if touch_stage is not None:
            st.markdown(
                f'<span class="badge badge-mustard">Touch {touch_stage}</span>',
                unsafe_allow_html=True,
            )

        email_tab, text_tab, call_tab = st.tabs(["Email", "Text", "Call"])

        with email_tab:
            st.text_input(
                "Subject",
                value=variant["subject"],
                key=f"subject_{account_id}{widget_key_suffix}_{tone}",
            )
            st.text_area(
                "Message",
                value=variant["message"],
                height=250,
                key=f"message_{account_id}{widget_key_suffix}_{tone}",
            )

        with text_tab:
            st.caption("Copy for Text:")
            st.code(_format_for_text(variant["message"]), language=None)

        with call_tab:
            _render_call_script(row, selected_action)

    st.divider()
    st.subheader("Notes")
    with st.container(border=True):
        with st.form(key=f"note_form_{account_id}", clear_on_submit=True):
            new_note = st.text_area("Add a note", key=f"new_note_{account_id}")
            submitted = st.form_submit_button("Add note", key=f"submit_note_{account_id}")
            if submitted and new_note.strip():
                add_note(account_id, new_note, db_path=DEFAULT_DB_PATH)
                st.rerun()

        notes = get_notes(account_id, db_path=DEFAULT_DB_PATH)
        if notes:
            for note in notes:
                st.markdown(f"**{note['timestamp']}**")
                st.write(note["text"])
        else:
            st.caption("No notes yet.")

    st.divider()
    st.subheader("Tasks")
    with st.container(border=True):
        with st.form(key=f"task_form_{account_id}", clear_on_submit=True):
            text_col, due_col = st.columns([3, 1])
            new_task_text = text_col.text_input("Add a task", key=f"new_task_{account_id}")
            new_task_due = due_col.date_input(
                "Due date", value=date.today(), key=f"new_task_due_{account_id}"
            )
            submitted_task = st.form_submit_button("Add task", key=f"submit_task_{account_id}")
            if submitted_task and new_task_text.strip():
                add_task(account_id, new_task_text, new_task_due, db_path=DEFAULT_DB_PATH)
                st.rerun()

        tasks = get_tasks(account_id, db_path=DEFAULT_DB_PATH)
        incomplete_tasks = [t for t in tasks if not t["completed"]]
        completed_tasks = [t for t in tasks if t["completed"]]

        if incomplete_tasks:
            today = date.today()
            for task in incomplete_tasks:
                due = date.fromisoformat(task["due_date"])
                overdue = due < today
                check_col, task_col = st.columns([1, 9])
                with check_col:
                    done = st.checkbox(
                        "Done",
                        value=False,
                        key=f"complete_task_{task['task_id']}",
                        label_visibility="collapsed",
                    )
                with task_col:
                    due_class = "tag-rust" if overdue else "tag-neutral"
                    due_label = f"{'Overdue' if overdue else 'Due'}: {task['due_date']}"
                    st.markdown(
                        f"{html.escape(task['text'])} "
                        f'<span class="tag {due_class}">{due_label}</span>',
                        unsafe_allow_html=True,
                    )
                if done:
                    complete_task(task["task_id"], db_path=DEFAULT_DB_PATH)
                    st.rerun()
        else:
            st.caption("No open tasks.")

        if completed_tasks:
            st.caption("Completed")
            for task in completed_tasks:
                st.markdown(
                    f'<span style="color: #B9B2A6; text-decoration: line-through;">'
                    f'{html.escape(task["text"])} — {task["due_date"]}</span>',
                    unsafe_allow_html=True,
                )

    # "No action needed" accounts are driven purely by the pipeline's own
    # resolution (segment/action moving them to a neutral state) -- same as
    # the old inline card, there's no manual Mark as Actioned/Undo for them.
    if row["action"] != NO_ACTION:
        st.divider()
        stage = row["status"]
        button_col1, button_col2 = st.columns(2)
        if stage in (STAGE_NEW, STAGE_FOLLOW_UP):
            if button_col1.button("Mark as Actioned", key=f"mark_actioned_{account_id}"):
                mark_actioned(account_id, db_path=DEFAULT_DB_PATH)
                st.rerun()
        if stage in (STAGE_ACTIONED, STAGE_FOLLOW_UP):
            if button_col2.button("Undo", key=f"undo_{account_id}"):
                undo_action(account_id, db_path=DEFAULT_DB_PATH)
                st.rerun()


# ---------------------------------------------------------------------
# Overview page widgets: a stacked-bar segment distribution, a GMV-by-region
# bar list, and a "needs attention first" ranked list -- all custom
# HTML/CSS using the brand palette above, not a chart library.
# ---------------------------------------------------------------------

# GMV-by-region bar fill: a mustard-family gradient, darkest for the
# top region down to a pale mustard for the smallest, so rank reads at a
# glance without needing the value label.
_REGION_FILL_DARK = (0xD9, 0xA8, 0x00)
_REGION_FILL_LIGHT = (0xFB, 0xEF, 0xC2)


def _lerp_hex(dark: tuple, light: tuple, t: float) -> str:
    r = round(dark[0] + (light[0] - dark[0]) * t)
    g = round(dark[1] + (light[1] - dark[1]) * t)
    b = round(dark[2] + (light[2] - dark[2]) * t)
    return f"#{r:02X}{g:02X}{b:02X}"


def _render_segment_distribution(df: pd.DataFrame) -> None:
    """Horizontal stacked bar + legend showing the real proportion of
    accounts across the 5 buyer-facing segment buckets. Each account is
    bucketed by _overview_bucket (is_at_risk/at_risk_detail takes priority
    over primary segment), counted exactly once, and colored with a
    dedicated 5-color health-to-risk gradient (OVERVIEW_BUCKET_COLORS)."""
    total = len(df)
    st.markdown('<div class="ov-section-title">Portfolio at a glance</div>', unsafe_allow_html=True)
    st.markdown(
        '<div class="ov-section-sub">Accounts by segment, across the whole portfolio</div>',
        unsafe_allow_html=True,
    )

    if total == 0:
        st.caption("No accounts loaded.")
        return

    bucket_counts = df.apply(_overview_bucket, axis=1).value_counts()
    buckets = [
        (label, int(bucket_counts.get(label, 0)), OVERVIEW_BUCKET_COLORS[label])
        for label in OVERVIEW_BUCKET_ORDER
    ]

    segments_html = "".join(
        f'<div class="ov-stackbar-seg" style="width:{count / total * 100:.3f}%; '
        f'background:{color};" title="{html.escape(label)}: {count}"></div>'
        for label, count, color in buckets
        if count > 0
    )
    st.markdown(f'<div class="ov-stackbar">{segments_html}</div>', unsafe_allow_html=True)

    legend_html = "".join(
        f'<div class="ov-legend-item"><span class="ov-legend-swatch" style="background:{color};">'
        f'</span>{html.escape(label)} <span class="ov-legend-count">({count})</span></div>'
        for label, count, color in buckets
    )
    st.markdown(f'<div class="ov-legend">{legend_html}</div>', unsafe_allow_html=True)


def _render_gmv_by_region(df: pd.DataFrame) -> None:
    """Horizontal bar list of total gmv_total_6m per region, highest first,
    filled with a mustard-family gradient (rank, not a chart library)."""
    st.markdown('<div class="ov-section-title">GMV by region</div>', unsafe_allow_html=True)
    st.markdown(
        '<div class="ov-section-sub">Total 6-month GMV, summed per region</div>',
        unsafe_allow_html=True,
    )

    region_gmv = (
        df.groupby("region")["gmv_total_6m"].sum().sort_values(ascending=False)
    )
    if region_gmv.empty:
        st.caption("No accounts loaded.")
        return

    max_gmv = region_gmv.iloc[0]
    n_regions = len(region_gmv)
    rows_html = []
    for i, (region, gmv) in enumerate(region_gmv.items()):
        width_pct = (gmv / max_gmv * 100) if max_gmv else 0
        t = i / (n_regions - 1) if n_regions > 1 else 0
        fill = _lerp_hex(_REGION_FILL_DARK, _REGION_FILL_LIGHT, t)
        rows_html.append(
            '<div class="ov-region-row">'
            f'<div class="ov-region-label">{html.escape(str(region))}</div>'
            f'<div class="ov-region-track"><div class="ov-region-fill" '
            f'style="width:{width_pct:.2f}%; background:{fill};"></div></div>'
            f'<div class="ov-region-value">${gmv:,.0f}</div>'
            "</div>"
        )
    st.markdown("".join(rows_html), unsafe_allow_html=True)


def _account_urgency(row) -> float:
    """Urgency ranking for a "New" (not-yet-actioned) account: a lower
    health score is more urgent, and a higher touch_count (repeated
    unresolved contact attempts already logged) makes it more urgent too.
    Formula: health_score - touch_count * 10 -- the lowest resulting value
    is the most urgent account, so callers sort this ascending."""
    score, _ = compute_health_score(row)
    touch_count = row.get("touch_count") or 0
    return score - touch_count * 10


def _render_needs_attention(df: pd.DataFrame) -> None:
    """Top 5 "New" (not-yet-actioned) accounts that have a real action
    attached (action != NO_ACTION), ranked by _account_urgency, each
    clickable straight to that account's Account Overview page."""
    st.markdown('<div class="ov-section-title">Needs attention first</div>', unsafe_allow_html=True)
    st.markdown(
        '<div class="ov-section-sub">Top 5 not-yet-actioned accounts, ranked by urgency</div>',
        unsafe_allow_html=True,
    )

    new_df = _stage_accounts(df, STAGE_NEW)
    new_df = new_df[new_df["action"] != NO_ACTION]
    if new_df.empty:
        st.caption("No accounts awaiting first contact.")
        return

    ranked = sorted(
        (row for _, row in new_df.iterrows()),
        key=_account_urgency,
    )[:5]

    with st.container(border=True):
        for i, row in enumerate(ranked):
            score, factors = compute_health_score(row)
            arrow = "↑" if (factors[0]["direction"] == "up" if factors else True) else "↓"
            account_id = row["account_id"]
            rank_col, info_col, button_col = st.columns([0.5, 6, 2])
            with rank_col:
                st.markdown(f'<div class="ov-attn-rank">{i + 1}</div>', unsafe_allow_html=True)
            with info_col:
                st.markdown(
                    f'<div class="ov-attn-account">{html.escape(account_id)}  '
                    f'{_score_badge_html(score, arrow)}</div>'
                    f'<div class="ov-attn-action">{html.escape(row["action"])}</div>',
                    unsafe_allow_html=True,
                )
            with button_col:
                if st.button("View →", key=f"attn_{account_id}", use_container_width=True):
                    st.session_state.selected_account = account_id
                    # Can't set st.session_state.nav_view directly here: the
                    # sidebar radio (key="nav_view") has already been
                    # instantiated earlier in this same run, and Streamlit
                    # forbids writing a widget's key after that. Queue it
                    # instead -- _apply_pending_nav_view applies it on the
                    # next run, before the radio is (re)created.
                    st.session_state.pending_nav_view = "Pipeline"
                    _clear_selection()
                    st.session_state.show_bulk_preview = False
                    st.rerun()
            if i < len(ranked) - 1:
                st.divider()


# ---------------------------------------------------------------------
# Fleek IQ: floating chat widget. Explanation-only (src/fleek_iq.py) --
# it never computes a tag or score itself, only narrates the app's own
# already-computed result for the account the AM asks about.
# ---------------------------------------------------------------------
_FLEEK_IQ_ACCOUNT_ID_RE = re.compile(r"ACC-[A-Za-z0-9]+", re.IGNORECASE)


def _fleek_iq_logo_svg(size: int = 36) -> str:
    """Inline SVG logo mark: dark circle containing a yellow magnifying
    glass with a small 4-point spark at upper-left. No external asset."""
    return (
        f'<svg width="{size}" height="{size}" viewBox="0 0 44 44" '
        f'xmlns="http://www.w3.org/2000/svg">'
        f'<circle cx="22" cy="22" r="22" fill="#1C1A17"/>'
        f'<path d="M10 5 L11.6 9.4 L16 11 L11.6 12.6 L10 17 L8.4 12.6 L4 11 L8.4 9.4 Z" fill="#F5C400"/>'
        f'<circle cx="23" cy="21" r="7" stroke="#F5C400" stroke-width="2.4" fill="none"/>'
        f'<line x1="28.2" y1="26.2" x2="34" y2="32" stroke="#F5C400" stroke-width="2.6" stroke-linecap="round"/>'
        f'</svg>'
    )


def _fleek_iq_chips(account_data: dict | None) -> list[str]:
    """Small inline tags under a Fleek IQ answer showing the key raw
    numbers behind it (e.g. "Reliance 64%", "Trend -34%", "Score 16")."""
    if not account_data:
        return []
    raw = account_data["raw_values"]
    chips = [f"Score {account_data['health_score']}"]
    if account_data.get("ownership") == ACCOUNT_MANAGED:
        reliance = raw.get("broker_reliance_pct")
        if reliance is not None:
            chips.append(f"Reliance {reliance:.0f}%")
    else:
        pdp_views = raw.get("pdp_views_6m")
        if pdp_views is not None:
            chips.append(f"PDP views {pdp_views:.0f}")
    trend = raw.get("gmv_trend_pct")
    if trend is not None:
        chips.append(f"Trend {trend:.0f}%")
    return chips


def _render_fleek_iq_widget(df: pd.DataFrame) -> None:
    # --- TEMPORARY DIAGNOSTIC INSTRUMENTATION -- remove once the launcher
    # renders correctly. Prints go to the terminal running `streamlit run`;
    # the sidebar caption is a fallback for setups where stdout isn't easily
    # visible (e.g. some hosted deployments). Every checkpoint is logged
    # separately so we can see exactly where execution stops if it does. ---
    import sys
    import traceback

    print(f"[fleek_iq DIAG] _render_fleek_iq_widget() entered, streamlit={st.__version__}", file=sys.stderr)
    st.sidebar.caption(f"🔧 Fleek IQ diag: widget fn entered (streamlit {st.__version__})")

    try:
        if "fleek_iq_open" not in st.session_state:
            st.session_state.fleek_iq_open = False
        if "fleek_iq_messages" not in st.session_state:
            st.session_state.fleek_iq_messages = []
        if "fleek_iq_last_account_id" not in st.session_state:
            st.session_state.fleek_iq_last_account_id = None
        print(f"[fleek_iq DIAG] session_state initialized, fleek_iq_open={st.session_state.fleek_iq_open}", file=sys.stderr)
        st.sidebar.caption(f"🔧 Fleek IQ diag: session_state ok, open={st.session_state.fleek_iq_open}")
    except Exception:
        print("[fleek_iq DIAG] EXCEPTION during session_state init:", file=sys.stderr)
        traceback.print_exc()
        st.sidebar.error(f"Fleek IQ diag: session_state init failed:\n{traceback.format_exc()}")
        return

    if not st.session_state.fleek_iq_open:
        try:
            print("[fleek_iq DIAG] about to open st.container(key='fleek_iq_launcher')", file=sys.stderr)
            with st.container(key="fleek_iq_launcher"):
                print("[fleek_iq DIAG] inside launcher container, about to render st.button", file=sys.stderr)
                st.sidebar.caption("🔧 Fleek IQ diag: launcher container opened successfully")
                if st.button("IQ", key="fleek_iq_open_btn", help="Ask Fleek IQ"):
                    st.session_state.fleek_iq_open = True
                    st.rerun()
            print("[fleek_iq DIAG] launcher container closed without error", file=sys.stderr)
        except Exception:
            print("[fleek_iq DIAG] EXCEPTION while rendering launcher container:", file=sys.stderr)
            traceback.print_exc()
            st.sidebar.error(f"Fleek IQ diag: launcher container failed:\n{traceback.format_exc()}")
        return

    with st.container(key="fleek_iq_panel"):
        header_col, close_col = st.columns([5, 1])
        with header_col:
            st.markdown(
                f'<div class="fiq-header">{_fleek_iq_logo_svg(36)}'
                f'<span class="fiq-wordmark">Fleek IQ</span></div>',
                unsafe_allow_html=True,
            )
        with close_col:
            st.markdown('<div class="fiq-close-btn">', unsafe_allow_html=True)
            if st.button("✕", key="fleek_iq_close_btn"):
                st.session_state.fleek_iq_open = False
                st.rerun()
            st.markdown("</div>", unsafe_allow_html=True)

        messages = st.session_state.fleek_iq_messages
        body_html = ['<div class="fiq-body">']
        if not messages:
            body_html.append(
                '<div class="fiq-empty">Ask about any account, e.g. '
                '&ldquo;ACC-015 why is this account At Risk?&rdquo; or a general '
                'question like &ldquo;what does Gone Cold mean?&rdquo;</div>'
            )
        for msg in messages:
            if msg["role"] == "user":
                body_html.append(
                    f'<div class="fiq-bubble-user">{html.escape(msg["content"])}</div>'
                )
            else:
                chips_html = "".join(
                    f'<span class="fiq-chip">{html.escape(c)}</span>'
                    for c in msg.get("chips", [])
                )
                chips_block = f'<div class="fiq-chips">{chips_html}</div>' if chips_html else ""
                body_html.append(
                    f'<div class="fiq-bubble-assistant">'
                    f'{html.escape(msg["content"])}{chips_block}</div>'
                )
        body_html.append("</div>")
        st.markdown("".join(body_html), unsafe_allow_html=True)

        with st.form(key="fleek_iq_input_form", clear_on_submit=True):
            input_col, send_col = st.columns([5, 1])
            user_text = input_col.text_input(
                "Ask Fleek IQ",
                key="fleek_iq_input",
                label_visibility="collapsed",
                placeholder="ACC-015: why is this account At Risk?",
            )
            submitted = send_col.form_submit_button("→")

        if submitted and user_text.strip():
            question = user_text.strip()
            match = _FLEEK_IQ_ACCOUNT_ID_RE.search(question)
            if match:
                account_id = match.group(0).upper()
                st.session_state.fleek_iq_last_account_id = account_id
            else:
                account_id = st.session_state.fleek_iq_last_account_id

            history = [
                {"role": m["role"], "content": m["content"]} for m in messages[-8:]
            ]
            st.session_state.fleek_iq_messages.append({"role": "user", "content": question})

            try:
                _, _, account_data = build_prompt(account_id, question, df)
                answer = explain(account_id, question, df, history=history)
                chips = _fleek_iq_chips(account_data)
            except Exception as exc:
                answer = f"Fleek IQ couldn't get an answer just now: {exc}"
                chips = []

            st.session_state.fleek_iq_messages.append(
                {"role": "assistant", "content": answer, "chips": chips}
            )
            st.rerun()


# ---------------------------------------------------------------------
# SETUP: load the portfolio workbook once, keep the result in session
# state so we don't re-run the pipeline on every click.
# ---------------------------------------------------------------------
if "df" not in st.session_state:
    if WORKBOOK_PATH.exists():
        _run_and_store(WORKBOOK_PATH)
    else:
        st.title("Fleek Retention Dashboard — Setup")
        st.write(
            "No portfolio workbook is configured yet. Upload the initial "
            "workbook (must contain `Accounts` and `new_accounts` sheets) "
            "to run the pipeline for the first time."
        )
        uploaded = st.file_uploader("Portfolio workbook (.xlsx)", type=["xlsx"])
        if uploaded is not None:
            WORKBOOK_PATH.parent.mkdir(parents=True, exist_ok=True)
            WORKBOOK_PATH.write_bytes(uploaded.getvalue())
            _run_and_store(WORKBOOK_PATH)
            st.rerun()
        st.stop()

df = st.session_state.df

if "selected_account_ids" not in st.session_state:
    st.session_state.selected_account_ids = set()
if "pending_checkbox_clear" not in st.session_state:
    st.session_state.pending_checkbox_clear = set()

st.title("Fleek Retention Engine")
st.sidebar.image(str(LOGO_PATH), width=140)

# Apply any view switch queued by a Needs-attention-first "View ->" click
# before the radio below is (re)created -- see the comment at
# `pending_nav_view`'s write site for why this can't be set directly there.
pending_nav_view = st.session_state.pop("pending_nav_view", None)
if pending_nav_view is not None:
    st.session_state.nav_view = pending_nav_view

view = st.sidebar.radio(
    "View", ["Overview", "Pipeline", "Import"], key="nav_view"
)

# ---------------------------------------------------------------------
# VIEW 1 — Overview
# ---------------------------------------------------------------------
if view == "Overview":
    st.header("Overview")

    col1, col2, col3 = st.columns(3)
    col1.metric("Total accounts", f"{len(df):,}")
    col2.metric("Total GMV (6m)", f"${df['gmv_total_6m'].sum():,.0f}")
    col3.metric("At-risk accounts", f"{int(df['is_at_risk'].sum()):,}")

    briefing_path = BRIEFINGS_DIR / f"briefing_{date.today().isoformat()}.md"
    if briefing_path.exists():
        briefing_text = briefing_path.read_text()
    else:
        briefing_text = generate_briefing_text(df, st.session_state.sync_summary)

    with st.container(border=True):
        st.markdown(briefing_text)

    st.write("")
    with st.container(border=True):
        _render_segment_distribution(df)

    st.write("")
    region_col, attention_col = st.columns(2)
    with region_col:
        with st.container(border=True):
            _render_gmv_by_region(df)
    with attention_col:
        with st.container(border=True):
            _render_needs_attention(df)

# ---------------------------------------------------------------------
# VIEW 2 — Pipeline (Kanban board, by contact stage)
# ---------------------------------------------------------------------
elif view == "Pipeline":
    selected_account = st.session_state.get("selected_account")

    if selected_account:
        account_row = _account_with_state(df, selected_account)
        if account_row is None:
            st.session_state.selected_account = None
            st.rerun()
        else:
            _render_account_overview(account_row)
    else:
        st.header("Pipeline")

        icon_col, region_col, persona_col, ownership_col, status_col, search_col = st.columns(
            [1.1, 2, 2, 2, 1.5, 2]
        )
        with icon_col:
            st.markdown("&nbsp;")
            st.markdown("🔍 **Filter by**")
        with region_col:
            region = st.selectbox(
                "Region", ["All"] + sorted(df["region"].dropna().unique().tolist())
            )
        with persona_col:
            persona = st.selectbox(
                "Buyer persona", ["All"] + sorted(df["buyer_persona"].dropna().unique().tolist())
            )
        with ownership_col:
            ownership = st.selectbox("Ownership", ["All", ACCOUNT_MANAGED, SELF_SERVE])
        with status_col:
            segment = st.selectbox("Segment", SEGMENT_FILTER_OPTIONS)
        with search_col:
            account_id_search = st.text_input("Search")

        filtered_df = _apply_filters(df, region, persona, ownership, segment, account_id_search)

        _apply_pending_checkbox_clear()

        # Reserved here, right after the filters, so the toolbar is visible
        # without scrolling -- the "New" column alone can hold hundreds of
        # unpaginated cards, so a placeholder created after the board would
        # render thousands of pixels below the fold. `_render_bulk_actions`
        # still fills it after the board loop below, once this run's
        # checkbox clicks have been folded into selected_account_ids; a
        # `st.empty()` placeholder keeps the DOM position it was created
        # at even when written to later in the script.
        bulk_actions_placeholder = st.empty()

        board_columns = st.columns(len(STAGES))
        for board_col, stage in zip(board_columns, STAGES):
            with board_col:
                stage_df = _stage_accounts(filtered_df, stage)
                st.markdown(f"**{stage} ({len(stage_df)})**")
                for _, row in stage_df.iterrows():
                    _render_card(row)

        _render_bulk_actions(df, bulk_actions_placeholder)

# ---------------------------------------------------------------------
# VIEW 3 — Import (batch ingestion)
# ---------------------------------------------------------------------
elif view == "Import":
    st.header("Import")
    st.write(
        "Upload a new workbook (e.g. the next `new_accounts` batch) to "
        "re-run the pipeline and reconcile it against the existing state."
    )

    batch_file = st.file_uploader("New workbook (.xlsx)", type=["xlsx"], key="batch_uploader")

    if batch_file is not None:
        previous_summary = st.session_state.sync_summary

        BATCH_UPLOAD_PATH.parent.mkdir(parents=True, exist_ok=True)
        BATCH_UPLOAD_PATH.write_bytes(batch_file.getvalue())
        _run_batch_and_store(BATCH_UPLOAD_PATH)

        new_summary = st.session_state.sync_summary

        st.success(f"Pipeline re-run on {len(st.session_state.df)} accounts.")

        st.subheader("Sync summary — before vs. after this upload")
        before_col, after_col = st.columns(2)
        with before_col:
            st.markdown("**Before this upload**")
            st.metric("New", previous_summary["new_count"])
            st.metric("Moved to follow-up", previous_summary["follow_up_count"])
            st.metric("Resolved", previous_summary["resolved_count"])
            st.metric("Unchanged", previous_summary["unchanged_count"])
        with after_col:
            st.markdown("**After this upload**")
            st.metric("New", new_summary["new_count"])
            st.metric("Moved to follow-up", new_summary["follow_up_count"])
            st.metric("Resolved", new_summary["resolved_count"])
            st.metric("Unchanged", new_summary["unchanged_count"])

# ---------------------------------------------------------------------
# Fleek IQ floating widget -- rendered last, on every view, so it stays
# available (bottom-right, above the dashboard) regardless of nav tab.
# ---------------------------------------------------------------------
_render_fleek_iq_widget(df)
