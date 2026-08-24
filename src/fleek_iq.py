"""Fleek IQ — an AM-facing conversational explanation layer over the app's
real, deterministic scoring/segmentation logic.

Critical design principle: Claude never computes a tag or a health score.
`get_account`/`score_account` below call the *existing* logic in
`scoring.py`/`segmentation.py` unchanged and return its already-computed
result; `explain()`'s only job is to hand that result (plus the real rule
thresholds, pulled from the same modules' constants so they can't drift) to
Claude and ask it to put the result into plain language.

Callable independent of Streamlit: every function takes `df` explicitly.
Inside the running app, `df` can be omitted and is read from
`st.session_state.df` instead, so app.py's chat widget can call
`explain(account_id, question)` exactly as a caller would expect.
"""

from __future__ import annotations

import os

import pandas as pd

from .scoring import (
    CRITICAL_HEALTH_SCORE_THRESHOLD,
    APP_ACTIVE_DAYS_CAP,
    WEIGHT_ACTIVITY,
    WEIGHT_OWNERSHIP,
    WEIGHT_TREND,
    compute_health_score,
    score_breakdown,
)
from .segmentation import (
    ACCOUNT_MANAGED,
    ALREADY_GONE_TREND,
    BROKER_RELIANCE_THRESHOLD,
    DECLINE_THRESHOLD,
    HEADROOM_GMV_THRESHOLD,
    HEADROOM_PDP_VIEWS_THRESHOLD,
    SELF_SERVE,
    account_tags,
)

DEFAULT_MODEL = "claude-sonnet-4-6"
DEFAULT_MAX_TOKENS = 400

RAW_VALUE_FIELDS = [
    "broker_reliance_pct",
    "app_active_days_6m",
    "gmv_trend_pct",
    "pdp_views_6m",
    "gmv_total_6m",
]


class AccountNotFoundError(KeyError):
    """Raised by get_account/score_account when account_id isn't in df."""


def _resolve_df(df: pd.DataFrame | None) -> pd.DataFrame | None:
    """`df` if given; otherwise the portfolio currently loaded in the
    running Streamlit app (None outside of a Streamlit session, e.g. in
    tests -- callers there should just pass `df` explicitly)."""
    if df is not None:
        return df
    try:
        import streamlit as st
    except ImportError:
        return None
    return st.session_state.get("df")


def get_account(account_id: str, df: pd.DataFrame | None = None) -> dict:
    """The raw account row for `account_id`, as a plain dict. Generic over
    portfolio size -- a single indexed lookup by account_id, no row-count
    assumptions."""
    df = _resolve_df(df)
    if df is None:
        raise RuntimeError(
            "No portfolio loaded -- pass `df` explicitly, or call from "
            "within the running Streamlit app."
        )
    match = df[df["account_id"] == account_id]
    if match.empty:
        raise AccountNotFoundError(account_id)
    return match.iloc[0].to_dict()


def _clean(value):
    """None for a NaN/missing raw value, else a plain python scalar (not a
    numpy one) -- so downstream JSON/prompt formatting doesn't choke on it."""
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return value.item() if hasattr(value, "item") else value


def score_account(account_id: str, df: pd.DataFrame | None = None) -> dict:
    """The already-computed tag(s) and health score for one account, in the
    shape Fleek IQ's explanation layer consumes. Every number here comes
    straight from `compute_health_score`/`account_tags` (scoring.py /
    segmentation.py) -- nothing is recomputed or reinterpreted here."""
    row = get_account(account_id, df)
    score, _factors = compute_health_score(row)
    breakdown = score_breakdown(row)
    tags = account_tags(row)

    return {
        "account_id": account_id,
        "health_score": score,
        "tags": tags,
        "ownership": row.get("ownership"),
        "breakdown": breakdown,
        "raw_values": {field: _clean(row.get(field)) for field in RAW_VALUE_FIELDS},
    }


# ---------------------------------------------------------------------
# Rules reference: built from the real threshold/weight constants in
# segmentation.py and scoring.py, not hardcoded strings -- so if those
# constants ever change, the explanation grounding changes with them
# instead of silently drifting out of sync.
# ---------------------------------------------------------------------
def _rules_reference() -> str:
    return f"""Real, deterministic rules this app applies (already computed --
never recompute or second-guess these; only explain them):

Segment/tag rules:
- "Broker-Reliant" (AM-owned accounts only): broker_reliance_pct > {BROKER_RELIANCE_THRESHOLD}.
  This threshold was derived from the data: no AM-owned account sits between
  21-45% broker reliance, so {BROKER_RELIANCE_THRESHOLD}% sits in that natural gap in the
  distribution. Its next-best action is a "Self-Serve Nudge".
- "Growth Headroom" (Self-Serve accounts only): pdp_views_6m > {HEADROOM_PDP_VIEWS_THRESHOLD}
  (the self-serve median) AND gmv_total_6m < ${HEADROOM_GMV_THRESHOLD} (the self-serve
  median) -- high product interest that hasn't converted to spend yet.
- "Already Gone" (at-risk detail): gmv_trend_pct == {ALREADY_GONE_TREND} -- spend has
  dropped fully to zero from a real baseline.
- "Declining" (at-risk detail): gmv_trend_pct < {DECLINE_THRESHOLD} but not exactly
  {ALREADY_GONE_TREND} -- a real drop from baseline, short of total loss.
- An account with a flat or positive trend, healthy reliance/engagement, and
  no headroom signal carries no risk tag ("Steady" / "Healthy AM" /
  "Self-Serve, No Headroom") -- there's nothing wrong to flag.
- is_at_risk/at_risk_detail (Already Gone / Declining) is independent of the
  primary segment -- an account can be both e.g. Broker-Reliant AND at-risk.

Health score (0-100, higher = healthier):
- {WEIGHT_OWNERSHIP:.0%} ownership-specific signal: for {ACCOUNT_MANAGED} accounts,
  100 - broker_reliance_pct (lower human-broker reliance is healthier); for
  {SELF_SERVE} accounts, an engagement score from pdp_views_6m and
  make_an_offer_6m (more product usage is healthier).
- {WEIGHT_ACTIVITY:.0%} app activity: app_active_days_6m, capped at {APP_ACTIVE_DAYS_CAP:.0f} days
  (full credit at or above that many active days in the 6-month window).
- {WEIGHT_TREND:.0%} GMV trend: gmv_trend_pct, scaled -100%..+50%. Only counted when the
  account has a trend baseline to compare against (some accounts are too new,
  or had zero GMV in the baseline period) -- when there's no baseline, that
  {WEIGHT_TREND:.0%} is redistributed proportionally across the other two components
  instead of just vanishing, so they still sum to 100%.
- A health score at or below {CRITICAL_HEALTH_SCORE_THRESHOLD} is flagged as a general
  health concern even without an explicit at-risk tag, if each individual
  component is merely middling rather than clearly failing.
"""


SYSTEM_PROMPT = """You are Fleek IQ, an internal assistant embedded in the Fleek \
Account Manager retention dashboard. You explain, in plain language, why an \
account carries the tag(s) and health score it already has.

Ground rule, non-negotiable: you never compute, estimate, or override a tag \
or health score. Every number and tag you are given below was already \
computed by the app's own deterministic logic. Your only job is to explain \
that result clearly -- citing the actual numbers and the actual rule that \
produced it -- to an Account Manager who needs to act on it, not to a \
customer.

Style: 2-5 short sentences, plain language, no jargon, no markdown headers. \
Always cite the real number(s) behind your explanation when account data is \
given. If asked a general question about how a rule works, answer from the \
rules reference alone -- you don't need account data for that. If no \
account data is available (an unknown account_id, or no account_id given at \
all) and the question needs one, say so plainly and answer only the general \
part of the question, if any."""


def _format_account_context(account_data: dict | None, account_id: str | None) -> str:
    if account_data is None:
        if account_id:
            return (
                f"No account data available: '{account_id}' was not found in "
                "the currently loaded portfolio."
            )
        return "No account_id was given -- no account-specific data available."

    raw = account_data["raw_values"]
    breakdown = account_data["breakdown"]
    lines = [
        f"Account: {account_data['account_id']} ({account_data['ownership']})",
        f"Tag(s): {', '.join(account_data['tags'])}",
        f"Health score: {account_data['health_score']}/100",
        "Score breakdown (points contributed toward the 100, real weighted values):",
    ]
    for key, points in breakdown.items():
        lines.append(f"  - {key}: {points}")
    lines.append("Raw values behind the above:")
    for field, value in raw.items():
        lines.append(f"  - {field}: {value}")
    return "\n".join(lines)


def build_prompt(
    account_id: str | None,
    question: str,
    df: pd.DataFrame | None = None,
) -> tuple[str, str, dict | None]:
    """Assemble the (system, user, account_data) Claude will see. Exposed
    separately from `explain` so the prompt can be inspected/tested without
    an API key."""
    account_data = None
    if account_id:
        try:
            account_data = score_account(account_id, df)
        except AccountNotFoundError:
            account_data = None

    user_prompt = (
        f"{_rules_reference()}\n"
        f"---\n"
        f"{_format_account_context(account_data, account_id)}\n"
        f"---\n"
        f"Account Manager's question: {question}"
    )
    return SYSTEM_PROMPT, user_prompt, account_data


def _load_api_key_from_streamlit_secrets() -> None:
    """If ANTHROPIC_API_KEY isn't already in the environment, pull it from
    .streamlit/secrets.toml (`ANTHROPIC_API_KEY = "..."`) when running
    inside Streamlit and that secret is configured. No-op otherwise --
    os.environ always wins, matching the Anthropic SDK's own precedence."""
    if os.environ.get("ANTHROPIC_API_KEY"):
        return
    try:
        import streamlit as st

        key = st.secrets.get("ANTHROPIC_API_KEY")
    except Exception:
        return
    if key:
        os.environ["ANTHROPIC_API_KEY"] = key


def explain(
    account_id: str | None,
    question: str,
    df: pd.DataFrame | None = None,
    *,
    history: list[dict] | None = None,
    model: str = DEFAULT_MODEL,
    max_tokens: int = DEFAULT_MAX_TOKENS,
) -> str:
    """Plain-language explanation of `account_id`'s already-computed tag(s)
    and health score, answering `question`. `history` (optional) is prior
    [{"role": "user"|"assistant", "content": str}] turns for in-thread
    follow-ups (e.g. "what would fix it?") -- the caller is responsible for
    tracking which account_id a follow-up should still refer to.

    Raises RuntimeError if no Anthropic credentials are configured.
    """
    import anthropic

    _load_api_key_from_streamlit_secrets()
    if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
        raise RuntimeError(
            "Fleek IQ needs Claude API credentials: set ANTHROPIC_API_KEY "
            "(or ANTHROPIC_AUTH_TOKEN) in the environment or in "
            ".streamlit/secrets.toml."
        )

    system_prompt, user_prompt, _account_data = build_prompt(account_id, question, df)

    messages = list(history or [])
    messages.append({"role": "user", "content": user_prompt})

    client = anthropic.Anthropic()
    response = client.messages.create(
        model=model,
        max_tokens=max_tokens,
        system=system_prompt,
        messages=messages,
    )
    return next((block.text for block in response.content if block.type == "text"), "")
