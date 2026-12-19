# -*- coding: utf-8 -*-
"""
Newsletter Draft Generator
===========================

Uses change detection from send_weekly_alert.py and the Claude API
to generate a factual inflation newsletter draft.

Usage:
    python scripts/generate_newsletter.py
    python scripts/generate_newsletter.py --dry-run
    python scripts/generate_newsletter.py --output docs/drafts/custom.md
"""

import argparse
import json
import os
import re
import sys
from dataclasses import asdict
from datetime import datetime

# Allow imports from scripts/
sys.path.insert(0, os.path.dirname(__file__))

from send_weekly_alert import (
    load_current_data,
    ChangeRules,
    CountryChange,
    DASHBOARD_URL,
)

DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "docs", "data")
DRAFTS_DIR = os.path.join(os.path.dirname(__file__), "..", "docs", "drafts")
CB_FORECASTS_FILE = os.path.join(DATA_DIR, "cb_forecasts.json")
IMF_FORECASTS_FILE = os.path.join(DATA_DIR, "imf_forecasts.json")

# Model IDs get retired. Keep this overridable from the workflow env so a
# retirement can be patched without a code change (see 2026-07/08 outage:
# claude-sonnet-4-20250514 started 404ing and the monthly cron failed twice).
MODEL = os.environ.get("NEWSLETTER_MODEL") or "claude-opus-5"
# Thinking is on by default on this model tier and its tokens count against
# max_tokens, so this ceiling is much higher than the ~550-token draft needs.
# It is a cap, not a spend — only what is generated is billed.
MAX_TOKENS = 16000


def compare_periods(data: dict) -> list:
    """Period-over-period change per country, read from the dataset itself.

    This deliberately does NOT use send_weekly_alert.compare_snapshots (#117).
    That helper diffs the current weekly snapshot against the previous weekly
    snapshot, which is the right semantics for a weekly alert and the wrong
    semantics for a monthly newsletter — the comparison window becomes whatever
    the last snapshot happened to be, so a real month-over-month move lands
    inside or outside it by luck of fetch timing.

    Two observed failures, both published-quality wrong:

      2026-08-22  China 1.0 -> 0.5 (-0.5pp, the largest move in the data) was
                  reported as "unchanged", because the 08-17 snapshot already
                  carried 0.5.
      2026-08-23  Korea was reported as "up 0.59pp, the one real move", because
                  the previous snapshot held 2.2 (2026-03) — the last value the
                  dead FRED relay ever produced — while the dataset had just
                  been backfilled to 2026-07. July was actually DOWN 0.37pp from
                  June. A source repair read as an inflation move.

    Each country's `latest` and `previous` are adjacent reference periods
    maintained by the fetchers, so they give the true period-over-period change
    regardless of when we fetched or how much history was backfilled.
    """
    changes = []

    for code, record in data.items():
        if code == "metadata" or not isinstance(record, dict):
            continue
        latest = record.get("latest") or {}
        previous = record.get("previous") or {}
        if latest.get("value") is None or previous.get("value") is None:
            continue

        current_yoy = latest["value"]
        previous_yoy = previous["value"]
        delta = round(current_yoy - previous_yoy, 2)
        current_direction = ChangeRules.get_direction(delta)

        # Prior direction, for the reversal rule: the step into `previous`.
        # Looked up in history by date. AU stores a monthly latest/previous over
        # a quarterly history, so the lookup misses and the reversal rule is a
        # no-op there — same as compare_snapshots without two weeks of history.
        previous_direction = "stable"
        history = record.get("history") or []
        dates = [h.get("date") for h in history]
        if previous.get("date") in dates:
            i = dates.index(previous["date"])
            if i > 0 and isinstance(history[i - 1].get("value"), (int, float)):
                prior_delta = round(previous_yoy - history[i - 1]["value"], 2)
                previous_direction = ChangeRules.get_direction(prior_delta)

        changes.append(CountryChange(
            code=code,
            name=record.get("name", code),
            current_yoy=current_yoy,
            previous_yoy=previous_yoy,
            delta_pp=delta,
            direction=current_direction,
            direction_symbol=ChangeRules.get_direction_symbol(current_direction),
            is_material=ChangeRules.is_material_change(
                current_yoy, previous_yoy, current_direction, previous_direction),
            current_period=latest.get("date", "?"),
            previous_period=previous.get("date", "?"),
        ))

    changes.sort(key=lambda c: -abs(c.delta_pp))
    return changes


def load_json_safe(path: str) -> dict:
    """Load a JSON file, returning empty dict on failure."""
    try:
        with open(path, "r") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError) as e:
        print(f"Warning: Could not load {path}: {e}")
        return {}


def cb_entry_summary(fc: dict) -> dict:
    """The fields of one CB forecast entry that go into the prompt.

    `commentary_date` marks hand-written commentary (`note`, `policy_rate`)
    that predates the forecast beside it (#129). The model can't keep two
    vintages apart: the 2026-12-17 draft called SARB's May path "its November
    projection". So when the field is set, the old text and rate stay out and
    only the projection goes in (#145). `metric` names what the projection
    measures (PCE, trimmed mean, core ...), so it isn't read as headline CPI.
    """
    entry = {
        "source": fc.get("source"),
        "metric": fc.get("forecast_type"),
        "publication_date": fc.get("publication_date"),
        "2026": (fc.get("projections") or {}).get("2026"),
    }
    entry["headline_comparable"] = is_headline_metric(fc.get("forecast_type"))
    commentary_date = fc.get("commentary_date")
    if commentary_date:
        entry["commentary_omitted"] = (
            f"hand-written note and policy rate were last reviewed {commentary_date}, "
            f"before this forecast; not provided")
    else:
        rate = fc.get("policy_rate") or {}
        entry["rate"] = rate.get("rate")
        entry["rate_last_change"] = rate.get("last_change")
        entry["note"] = fc.get("note")
    return entry


def build_prompt(changes: list, cb_forecasts: dict, imf_forecasts: dict) -> str:
    """Build the prompt for the Claude API."""
    material = [c for c in changes if c.is_material]
    all_changes = [asdict(c) for c in changes]

    # IMF metadata — pass to the model so it knows which WEO vintage these numbers are from
    imf_meta = {
        "version": imf_forecasts.get("version"),
        "retrieved": imf_forecasts.get("retrieved"),
        "note": imf_forecasts.get("note"),
        # The WEO edition the curated note was written for; when it differs
        # from "version", the note is older context, not this edition's (#135).
        "note_edition": imf_forecasts.get("note_edition"),
    }

    # Compact forecast summaries
    cb_summary = {code: cb_entry_summary(fc)
                  for code, fc in cb_forecasts.get("forecasts", {}).items()}

    imf_summary = {}
    for code, entry in imf_forecasts.get("countries", {}).items():
        imf_summary[code] = {
            "name": entry.get("name"),
            "2026": entry.get("forecasts", {}).get("2026"),
        }

    return f"""You are writing a short, sharp, Substack-style inflation newsletter — the kind a policy-literate reader would forward. Target 300–400 words of polished publication-ready English. A reader should grasp the whole piece in under 2 minutes.

## Data provided

### Current CPI changes (each country's latest reference period vs. the one before it)
{json.dumps(all_changes, indent=2, ensure_ascii=False)}

### Material changes (>= 0.3pp or direction reversal)
{json.dumps([asdict(c) for c in material], indent=2, ensure_ascii=False)}

### Central bank forecasts (selected fields)
{json.dumps(cb_summary, indent=2, ensure_ascii=False)}

### IMF WEO forecasts — vintage metadata
{json.dumps(imf_meta, indent=2, ensure_ascii=False)}

### IMF WEO 2026 forecasts (per country)
{json.dumps(imf_summary, indent=2, ensure_ascii=False)}

## Editorial voice
- Open with a punchy, high-signal lead — a little narrative tension, professional and source-first, no hype.
- Anchor the piece around the 3–4 moves that matter most this period. Default anchors are **Euro Area, Japan, South Korea, and China** unless the data clearly demands different ones. Do NOT try to cover every country in equal detail.
- Treat the IMF WEO revisions as ONE clean paragraph, not a data dump.
- Close with a tight "what to watch" — only the 1–3 most decision-relevant divergences or upcoming releases.
- Keep section headings light. Use a heading only if it materially helps scan-ability; otherwise flow prose. Do not use rigid "Key Changes / Trend Summary / What to Watch" labels.
- Short paragraphs. Avoid bullet overload.
- No filler, no generic macro commentary, no AI-slop phrasing. Cut on sight: "provided relief", "apparent comfort zone", "the standout remains", "warrants continued attention", "exactly matching", "first full WEO reflecting", and similar.
- Do not overclaim. Avoid causal language ("driven by X", "due to Y", "reflecting Z") unless the causation is directly and unambiguously stated in the data notes above.
- Describe older CPI readings by their specific period (e.g. "Japan's 1.3% in February") — never "held steady" or "current" when the data isn't the most recent month.
- Every change you describe MUST come from the change list above, which compares each country's latest reference period against the immediately preceding one. Do not construct your own comparison against some other period and present it as the current move: if a country's `current_period` is 2026-07 and its `previous_period` is 2026-06, the move is that one. Quote `delta_pp` as given; do not compute a different delta.
- Match direction to the sign of `delta_pp`. A negative delta fell, a positive delta rose, and a delta the change list marks non-material did not "move".

## CRITICAL data rules (these override style)
- Do not cite any IMF figures other than the numbers in the "IMF WEO 2026 forecasts" block above. Do not recall figures from prior WEO editions, news articles, or pre-training. When you attribute an IMF number, it MUST come from the provided data.
- Do not cite CB forecasts other than the numbers in the "Central bank forecasts" block above. Any "CB vs IMF" comparison must be computed from the provided numbers only.
- When citing CB forecasts, prefer the `publication_date` field as the vintage; do not assume a forecast is current if its publication_date is older than 3 months.
- Each CB projection is in the measure named in its `metric` field (e.g. PCE, trimmed mean, core CPI ex-fresh food, HICP). Where `headline_comparable` is false, name that measure when you cite the projection, do not call it a CPI forecast, and do not compute or state a gap between it and headline CPI or the IMF figure. Where it is true (CPI, HICP, headline CPI), a comparison with headline CPI is fine.
- A `rate` is as of its `rate_last_change`; say "held since …" or similar rather than presenting it as a fresh decision.
- Where a CB entry has `commentary_omitted`, say nothing about that bank's policy rate, guidance or past path beyond the projection itself.

## Output
- Valid Markdown, 300–400 words (prefer the lower end).
- Do NOT add a title — the caller prepends one.
- End with a compact pointer to the dashboard: {DASHBOARD_URL}"""


# Words that assert a level did not move. Checked only in a tight window right
# after a country's own headline figure — see check_no_change_claims.
NO_CHANGE_WORDS = (
    "unchanged", "flat", "steady", "stable", "held", "holding", "no change",
)

# Short forms the model actually writes, beyond the dataset's `name` field.
COUNTRY_ALIASES = {
    "US": ("US", "U.S.", "United States", "America"),
    "EA": ("Euro Area", "Eurozone", "euro area"),
    "UK": ("UK", "U.K.", "Britain", "United Kingdom"),
    "KR": ("Korea", "South Korea"),
    "CN": ("China",),
    "JP": ("Japan",),
    "IN": ("India",),
    "CA": ("Canada",),
    "AU": ("Australia",),
    "NZ": ("New Zealand",),
    "ZA": ("South Africa",),
    "SG": ("Singapore",),
}


def _matches_at_precision(value: float, candidates) -> bool:
    """True if any candidate rounds to `value` at `value`'s own precision.

    Lets the model write 2.8 for a stored 2.79 without letting it write 2.9.
    """
    text = f"{value}"
    decimals = len(text.split(".")[1]) if "." in text else 0
    return any(round(c, decimals) == value for c in candidates)


def check_figures(draft: str, prompt: str, changes: list, gaps=None) -> list:
    """Every % and pp figure in the draft must trace back to the input.

    Two separate rules, because they fail differently:

    - `%` levels are checked against every number in the prompt. Loose by
      construction (the prompt holds hundreds of numbers) — this is a
      hallucination guard, not a precision instrument.
    - `pp` deltas are checked against the computed change list ONLY. This is the
      sharp one: it is exactly what caught 2026-08-23's invented "0.59pp gain",
      a delta measured against a period the change list never offered.

    `gaps` maps a country code to (names, values): the distances between that
    country's latest print and its own 2026 forecasts (see forecast_gaps), and
    the words that tie a sentence to it. A gap counts only in a sentence that
    names its country or central bank. The prompt asks for
    CB/IMF comparisons computed from the data, so "4.9% is 1.6pp above the
    RBA's 3.3%" is a sourced figure, not an invented period-over-period move
    (2026-12-01 draft, rejected for exactly that).
    """
    problems = []
    # build_prompt emits with ensure_ascii=False on purpose: escaped source text
    # ("3.1\\u20133.6%") makes this extraction read 20133.6 as one number and lose
    # the 3.6, which flagged a correctly-sourced BoE scenario figure as invented.
    prompt_numbers = [float(m) for m in re.findall(r"-?\d+(?:\.\d+)?", prompt)]
    deltas = [round(abs(c.delta_pp), 2) for c in changes]

    for raw in re.findall(r"(\d+(?:\.\d+)?)\s*%", draft):
        if not _matches_at_precision(float(raw), prompt_numbers):
            problems.append(f"figure {raw}% appears in the draft but in none of the source data")

    for match in re.finditer(r"(\d+(?:\.\d+)?)\s*pp", draft):
        raw = match.group(1)
        # A pp figure is legitimate if it is one of our computed CPI deltas, or
        # if it came from the source data — the IMF note quotes its own revision
        # magnitudes in pp ("US +0.8pp"), which are not period-over-period CPI
        # changes and must not be flagged as invented.
        if _matches_at_precision(float(raw), deltas):
            continue
        if _matches_at_precision(float(raw), prompt_numbers):
            continue
        if gaps:
            sentence = _sentence_at(draft, match.start())
            if any(_matches_at_precision(float(raw), vals)
                   and any(re.search(rf"\b{re.escape(n)}\b", sentence) for n in words)
                   for words, vals in gaps.values()):
                continue
        allowed = ", ".join(f"{d:.2f}" for d in sorted(set(deltas), reverse=True))
        problems.append(
            f"delta {raw}pp is neither a period-over-period change we computed "
            f"(allowed: {allowed}) nor a figure in the source data — it is "
            f"measured against some period we never handed the model"
        )
    return problems


def check_no_change_claims(draft: str, changes: list) -> list:
    """Flag "unchanged" asserted about a country whose latest print did move.

    Scoped tightly on purpose: the no-change word must follow the country's own
    headline figure within a short window with no other figure in between. That
    catches 2026-08-22's "China's July CPI sat at 0.5%, unchanged" without
    firing on a legitimate line like "China was 0.5% in July, with the 1Y LPR
    unchanged at 3.00%", where the word belongs to a different number.
    """
    problems = []
    window = 25

    for change in changes:
        if not change.is_material:
            continue
        names = set(COUNTRY_ALIASES.get(change.code, ())) | {change.name}
        if not any(n in draft for n in names):
            continue

        value = f"{change.current_yoy:g}"
        for match in re.finditer(re.escape(value) + r"\s*%", draft):
            tail = draft[match.end():match.end() + window].lower()
            # Another figure inside the window means the word is about that one.
            if re.search(r"\d", tail):
                continue
            hit = next((w for w in NO_CHANGE_WORDS if w in tail), None)
            if hit:
                problems.append(
                    f"{change.code} described as '{hit}' right after its {value}% "
                    f"headline, but {change.previous_period} -> {change.current_period} "
                    f"moved {change.delta_pp:+.2f}pp"
                )
    return problems


def _num(x):
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


# Metrics that are not the headline index the dashboard tracks. A projection
# in one of these can be cited, but a gap to headline CPI is not like-for-like.
NON_HEADLINE_METRIC_WORDS = ("pce", "trimmed", "core", "underlying", "ex-fresh", "excluding")


def is_headline_metric(metric) -> bool:
    """True unless the CB metric names a non-headline measure. A missing metric
    counts as headline, the behaviour before metrics were checked."""
    m = (metric or "").lower()
    return not any(w in m for w in NON_HEADLINE_METRIC_WORDS)


def forecast_gaps(changes: list, cb_forecasts: dict, imf_forecasts: dict) -> dict:
    """Gaps (pp, absolute, 2dp) the draft may quote, keyed by country code.

    Per country only: its latest print vs its own central bank's 2026
    projection, vs the IMF's 2026 forecast, and that CB figure vs the IMF one.
    Never a gap between two different countries, and never a gap to any other
    period. check_figures accepts a gap only in a sentence that names its
    country or that country's central bank, so another country's sentence
    can't borrow it (the 2026-08-23 "0.59pp gain" is still caught).
    """
    cb = (cb_forecasts or {}).get("forecasts", {}) or {}
    imf = (imf_forecasts or {}).get("countries", {}) or {}
    gaps = {}
    for c in changes:
        cpi = _num(c.current_yoy)
        cb_entry = cb.get(c.code) or {}
        cb_v = _num((cb_entry.get("projections") or {}).get("2026"))
        if not is_headline_metric(cb_entry.get("forecast_type")):
            cb_v = None  # PCE / trimmed mean / core: no like-for-like gap (#145)
        imf_v = _num(((imf.get(c.code) or {}).get("forecasts") or {}).get("2026"))
        for a, b in ((cpi, cb_v), (cpi, imf_v), (cb_v, imf_v)):
            if a is not None and b is not None:
                gaps.setdefault(c.code, set()).add(round(abs(a - b), 2))
    return {code: sorted(v) for code, v in gaps.items()}


def _gap_names(changes: list, cb_forecasts: dict) -> dict:
    """Words that tie a sentence to a country: its names and its central bank's
    short name ("RBA", "Fed"). The IMF is everyone's, so it ties to no one."""
    cb = (cb_forecasts or {}).get("forecasts", {}) or {}
    names = {}
    for c in changes:
        words = set(COUNTRY_ALIASES.get(c.code, ())) | {c.name}
        bank = (cb.get(c.code) or {}).get("source")
        if bank and bank.upper() != "IMF":
            words.add(bank)
        names[c.code] = [w for w in words if w]
    return names


def _sentence_at(text: str, pos: int) -> str:
    """The sentence holding text[pos]. A period inside a number (3.3) isn't a
    break because no whitespace follows it."""
    starts = [0] + [m.end() for m in re.finditer(r"[.!?](?=\s)|\n", text)]
    start = max(i for i in starts if i <= pos)
    m = re.compile(r"[.!?](?=\s)|\n|$").search(text, pos)
    return text[start:m.end() if m else len(text)]


def verify_draft(draft: str, prompt: str, changes: list,
                 cb_forecasts: dict = None, imf_forecasts: dict = None) -> list:
    """All mechanical checks. Empty list means the draft is consistent."""
    gaps = forecast_gaps(changes, cb_forecasts, imf_forecasts)
    names = _gap_names(changes, cb_forecasts)
    scoped = {code: (names.get(code, []), vals) for code, vals in gaps.items()}
    return (check_figures(draft, prompt, changes, scoped)
            + check_no_change_claims(draft, changes))


def generate_draft(prompt: str) -> str:
    """Call the Claude API and return the generated text."""
    import anthropic

    client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from env
    message = client.messages.create(
        model=MODEL,
        max_tokens=MAX_TOKENS,
        messages=[{"role": "user", "content": prompt}],
    )

    # A refusal comes back as HTTP 200, not an exception — fail loudly rather
    # than committing an empty draft.
    if message.stop_reason == "refusal":
        detail = getattr(message.stop_details, "explanation", None) or "no explanation"
        raise RuntimeError(f"{MODEL} refused the request: {detail}")
    if message.stop_reason == "max_tokens":
        raise RuntimeError(
            f"Draft truncated at max_tokens={MAX_TOKENS}; raise the ceiling."
        )

    # content is a list of blocks (thinking, text, ...) — take only the text.
    text = "".join(b.text for b in message.content if b.type == "text").strip()
    if not text:
        raise RuntimeError(f"{MODEL} returned no text block (stop_reason={message.stop_reason})")
    return text


def main():
    parser = argparse.ArgumentParser(description="Generate an inflation newsletter draft via Claude API")
    parser.add_argument("--dry-run", action="store_true", help="Print the prompt without calling the API")
    parser.add_argument("--output", type=str, default=None, help="Custom output path for the draft")
    args = parser.parse_args()

    # --- gather data ---
    print("Loading inflation data...")
    current_data = load_current_data()
    changes = compare_periods(current_data)
    for c in changes:
        print(f"  {c.code}: {c.previous_period} {c.previous_yoy} -> "
              f"{c.current_period} {c.current_yoy} ({c.delta_pp:+.2f}pp)"
              f"{' MATERIAL' if c.is_material else ''}")

    cb_forecasts = load_json_safe(CB_FORECASTS_FILE)
    imf_forecasts = load_json_safe(IMF_FORECASTS_FILE)

    prompt = build_prompt(changes, cb_forecasts, imf_forecasts)

    # --- dry run ---
    if args.dry_run:
        print("\n=== PROMPT (dry run) ===\n")
        print(prompt)
        print(f"\nModel: {MODEL} | Max tokens: {MAX_TOKENS}")
        return

    # --- call API ---
    print(f"Calling {MODEL}...")
    body = generate_draft(prompt)

    # --- verify before anything is written or emailed (#117) ---
    # A draft that misstates the data is worse than no draft: it reads as a
    # finished editorial judgement. Fail the run instead of committing it. The
    # rejected text is printed so the failure alert's run log carries it.
    problems = verify_draft(body, prompt, changes, cb_forecasts, imf_forecasts)
    if problems:
        print("\n=== REJECTED DRAFT ===\n" + body + "\n=== END ===\n")
        for problem in problems:
            print(f"  ✗ {problem}")
        raise SystemExit(
            f"Draft failed {len(problems)} consistency check(s) against the source "
            f"data; nothing written. See the rejected text above."
        )
    print("Draft passed consistency checks.")

    # --- assemble output ---
    today = datetime.now().strftime("%Y-%m-%d")
    title = f"# Inflation Newsletter — {today}\n\n"
    disclaimer = (
        "\n\n---\n\n"
        "*Compiled with AI assistance. Verify figures against the original official sources "
        f"(linked at [the dashboard]({DASHBOARD_URL})) before any formal use. Not investment advice.*\n"
    )
    draft = title + body + disclaimer

    # --- write file ---
    output_path = args.output or os.path.join(DRAFTS_DIR, f"newsletter_{today}.md")
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, "w") as f:
        f.write(draft)

    print(f"Draft saved to {output_path}")


if __name__ == "__main__":
    main()
