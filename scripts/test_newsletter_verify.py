#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Regression tests for the newsletter draft verifier (#117).

Both cases below are real drafts this pipeline produced and a human caught by
reading them. They are the reason verify_draft exists, so they are pinned here:

  2026-08-22  "China's July CPI sat at 0.5%, unchanged" — CN had just moved
              1.0 -> 0.5, the largest change in the data. The old snapshot diff
              compared against a snapshot that already carried 0.5.
  2026-08-23  "Korea ... up from 2.2% in March — a 0.59pp gain and the only
              change this period clearing the materiality threshold." The 0.59pp
              was the KR source migration (#58) backfilling 30 months, not an
              inflation move. July was actually DOWN 0.37pp from June.

Self-contained: no network, no API key, no git history. To replay the full
original drafts against the data they were generated from:

    git show 04c9875:docs/drafts/newsletter_2026-08-22.md
    git show 8dae064:docs/drafts/newsletter_2026-08-23.md

Run: python3 scripts/test_newsletter_verify.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from generate_newsletter import (build_prompt, cb_entry_summary, compare_periods,
                                 forecast_gaps, is_headline_metric, verify_draft)

FAILURES = []


def check(name: str, condition: bool, detail: str = ""):
    print(f"  {'PASS' if condition else 'FAIL'}  {name}")
    if not condition:
        FAILURES.append(f"{name}{': ' + detail if detail else ''}")


def fixture():
    """Minimal dataset in the shape of historical_cpi.json."""
    data = {
        "metadata": {"last_updated": "2026-08-23"},
        "CN": {
            "name": "China", "frequency": "monthly",
            "latest": {"date": "2026-07", "value": 0.5},
            "previous": {"date": "2026-06", "value": 1.0},
            "history": [{"date": "2026-05", "value": 1.2},
                        {"date": "2026-06", "value": 1.0},
                        {"date": "2026-07", "value": 0.5}],
        },
        "KR": {
            "name": "South Korea", "frequency": "monthly",
            "latest": {"date": "2026-07", "value": 2.79},
            "previous": {"date": "2026-06", "value": 3.16},
            "history": [{"date": "2026-05", "value": 3.14},
                        {"date": "2026-06", "value": 3.16},
                        {"date": "2026-07", "value": 2.79}],
        },
        "US": {
            "name": "United States", "frequency": "monthly",
            "latest": {"date": "2026-07", "value": 3.36},
            "previous": {"date": "2026-06", "value": 3.53},
            "history": [{"date": "2026-05", "value": 3.4},
                        {"date": "2026-06", "value": 3.53},
                        {"date": "2026-07", "value": 3.36}],
        },
    }
    changes = compare_periods(data)
    cb = {"forecasts": {"UK": {
        "source": "BoE", "publication_date": "April 2026",
        "projections": {"2026": 3.35}, "policy_rate": {"rate": "3.75%"},
        # En-dash on purpose: escaped as – this used to be read as the
        # number 20133.6, losing 3.6 and flagging a sourced figure as invented.
        "note": "CPI inflation spans 3.1–3.6% in 2026 across scenarios.",
    }}}
    imf = {"version": "April 2026", "retrieved": "2026-08-17",
           "note": "Broad upside revisions (US +0.8pp, AU/NZ +1.0pp).",
           "countries": {"CN": {"name": "China", "forecasts": {"2026": 1.2}}}}
    return changes, build_prompt(changes, cb, imf)


def main() -> int:
    changes, prompt = fixture()
    by_code = {c.code: c for c in changes}

    print("\ncompare_periods — adjacent reference periods, not snapshots")
    check("CN reports the real -0.50pp move",
          by_code["CN"].delta_pp == -0.5 and by_code["CN"].is_material,
          f"got {by_code['CN'].delta_pp}")
    check("KR falls 0.37pp rather than rising 0.59pp",
          by_code["KR"].delta_pp == -0.37, f"got {by_code['KR'].delta_pp}")
    check("KR compares 2026-06 -> 2026-07",
          (by_code["KR"].previous_period, by_code["KR"].current_period) == ("2026-06", "2026-07"))

    print("\nverify_draft — the two drafts that shipped wrong")
    check("2026-08-22: 'unchanged' on a country that moved is caught",
          bool(verify_draft("China's July CPI sat at 0.5%, unchanged, against "
                            "an IMF 2026 forecast of 1.2%.", prompt, changes)))
    check("2026-08-23: a delta from a period we never supplied is caught",
          bool(verify_draft("Korea rose to 2.79% in July, up from 2.2% in "
                            "March — a 0.59pp gain.", prompt, changes)))

    print("\nverify_draft — must stay quiet on correct copy")
    check("real delta passes",
          not verify_draft("US CPI eased to 3.36% in July from 3.53% "
                           "(-0.17pp).", prompt, changes))
    check("'unchanged' about a different number nearby passes",
          not verify_draft("China was 0.5% in July, with the 1Y LPR unchanged "
                           "at 3.00% for ten months.", prompt, changes))
    check("pp figure sourced from the IMF note passes",
          not verify_draft("The WEO revised the US up 0.8pp.", prompt, changes))
    check("BoE scenario figure behind an en-dash passes",
          not verify_draft("BoE scenarios span 3.1-3.6% this year.", prompt, changes))
    check("correct description of KR passes",
          not verify_draft("Korea eased to 2.79% in July, down 0.37pp from "
                           "June's 3.16%.", prompt, changes))

    print("\nverify_draft — CPI vs the country's own forecast (2026-12-01)")
    au = {"metadata": {}, "AU": {
        "name": "Australia", "frequency": "monthly",
        "latest": {"date": "2026-10", "value": 4.9},
        "previous": {"date": "2026-09", "value": 4.3},
        "history": [{"date": "2026-08", "value": 4.0},
                    {"date": "2026-09", "value": 4.3},
                    {"date": "2026-10", "value": 4.9}]}}
    au_changes = compare_periods(au)
    au_cb = {"forecasts": {"AU": {"source": "RBA", "publication_date": "August 2026",
                                  "projections": {"2026": 3.3}}}}
    au_imf = {"countries": {"AU": {"name": "Australia", "forecasts": {"2026": 3.9}}}}
    au_prompt = build_prompt(au_changes, au_cb, au_imf)
    check("forecast_gaps lists CPI-CB, CPI-IMF and CB-IMF for one country",
          forecast_gaps(au_changes, au_cb, au_imf) == {"AU": [0.6, 1.0, 1.6]},
          f"got {forecast_gaps(au_changes, au_cb, au_imf)}")
    check("rejected 12-01 line: a 1.6pp overshoot of the RBA's 3.3% passes",
          not verify_draft("First, whether the RBA treats a 1.6pp overshoot of its "
                           "own August forecast as a hiking trigger.",
                           au_prompt, au_changes, au_cb, au_imf))
    check("without the forecasts, the same 1.6pp is still flagged",
          bool(verify_draft("A 1.6pp overshoot.", au_prompt, au_changes)))
    check("a pp figure matching no delta and no gap is still flagged",
          bool(verify_draft("Australia rose 1.45pp.", au_prompt, au_changes, au_cb, au_imf)))

    print("\nverify_draft — a forecast gap belongs to its own country's sentence")
    two = {"metadata": {}, "AU": au["AU"], "KR": {
        "name": "South Korea", "frequency": "monthly",
        "latest": {"date": "2026-10", "value": 2.1},
        "previous": {"date": "2026-09", "value": 2.0},
        "history": [{"date": "2026-08", "value": 2.2},
                    {"date": "2026-09", "value": 2.0},
                    {"date": "2026-10", "value": 2.1}]}}
    two_changes = compare_periods(two)
    two_cb = {"forecasts": {"AU": au_cb["forecasts"]["AU"],
                            "KR": {"source": "BOK", "publication_date": "November 2026",
                                   "projections": {"2026": 2.0}}}}
    two_imf = {"countries": {"AU": au_imf["countries"]["AU"],
                             "KR": {"name": "Korea", "forecasts": {"2026": 2.1}}}}
    two_prompt = build_prompt(two_changes, two_cb, two_imf)
    check("AU's 1.6pp gap passes in a sentence naming Australia",
          not verify_draft("Australia's 4.9% overshoots the RBA's 3.3% by 1.6pp.",
                           two_prompt, two_changes, two_cb, two_imf))
    check("the same 1.6pp in a Korea-only sentence is flagged",
          bool(verify_draft("Korea's CPI rose 1.6pp in October.",
                            two_prompt, two_changes, two_cb, two_imf)))
    check("a sentence-level tie doesn't leak to the next sentence",
          bool(verify_draft("The RBA held. Korea's CPI rose 1.6pp in October.",
                            two_prompt, two_changes, two_cb, two_imf)))
    check("'IMF' alone ties a gap to no country",
          bool(verify_draft("The IMF sees a 1.6pp gap.",
                            two_prompt, two_changes, two_cb, two_imf)))
    check("a decimal point doesn't end the sentence",
          not verify_draft("At 4.9% Australia is 1.6pp above the RBA.",
                           two_prompt, two_changes, two_cb, two_imf))

    print()
    print("CB commentary older than the forecast stays out of the prompt (#145)")
    za = {"source": "SARB", "forecast_type": "MPC QPM projection (headline CPI, annual avg)",
          "publication_date": "November 2026", "commentary_date": "May 2026",
          "projections": {"2026": 4.3, "2027": 4.0},
          "note": "The May QPM projects headline CPI averaging 4.4% in 2026 and 3.7% in 2027.",
          "policy_rate": {"rate": "7.00%"}}
    za_sum = cb_entry_summary(za)
    check("old note is left out", "note" not in za_sum)
    check("old policy rate is left out", "rate" not in za_sum)
    check("projection is kept", za_sum["2026"] == 4.3)
    check("omission names the commentary's month",
          "May 2026" in za_sum.get("commentary_omitted", ""))
    check("metric is passed", za_sum.get("metric", "").startswith("MPC QPM"))
    ea = {"source": "ECB", "forecast_type": "Staff projection (HICP)",
          "publication_date": "September 2026", "projections": {"2026": 3.0},
          "note": "ECB revised 2026 inflation up.", "policy_rate": {"rate": "2.00%"}}
    ea_sum = cb_entry_summary(ea)
    check("current note is kept", ea_sum.get("note") == "ECB revised 2026 inflation up.")
    check("current policy rate is kept", ea_sum.get("rate") == "2.00%")
    check("rate keeps its own last_change",
          cb_entry_summary({**ea, "policy_rate": {"rate": "2.00%", "last_change": "Mar 2026"}})
          .get("rate_last_change") == "Mar 2026")
    check("no omission marker without commentary_date", "commentary_omitted" not in ea_sum)
    check("entry with no projections or rate doesn't crash",
          cb_entry_summary({"source": "X"})["2026"] is None)
    stale_prompt = build_prompt(two_changes, {"forecasts": {"ZA": za, "EA": ea}}, two_imf)
    check("the old note's text never reaches the prompt", "May QPM" not in stale_prompt)
    check("the old 7.00% rate never reaches the prompt", "7.00%" not in stale_prompt)
    check("so the verifier now flags the old path as unsourced",
          bool(verify_draft("SARB's November path has 3.7% in 2027.", stale_prompt,
                            two_changes, {"forecasts": {"ZA": za}}, two_imf)))
    check("prompt carries the metric rule", "`metric` field" in stale_prompt)

    print()
    print("No CPI-vs-CB gap when the CB metric isn't headline CPI (#145)")
    for metric, want in (("Median FOMC projection (PCE)", False),
                         ("Staff projection (trimmed mean)", False),
                         ("Median Policy Board forecast (core CPI ex-fresh food)", False),
                         ("Staff projection (HICP)", True),
                         ("Staff projection (CPI)", True),
                         ("CPI inflation, Q4 four-quarter rate (MPC central projection)", True),
                         ("MPC QPM projection (headline CPI, annual avg)", True),
                         (None, True)):
        check(f"headline? {metric!r} -> {want}", is_headline_metric(metric) is want)
    tm_cb = {"forecasts": {"AU": {"source": "RBA", "projections": {"2026": 3.3},
                                  "forecast_type": "Staff projection (trimmed mean)"},
                           "KR": {"source": "BOK", "projections": {"2026": 2.1},
                                  "forecast_type": "BOK projection (CPI)"}}}
    tm_prompt = build_prompt(two_changes, tm_cb, two_imf)
    check("headline vs trimmed-mean gap is flagged",
          bool(verify_draft("Australia's 4.9% overshoots the RBA's 3.3% by 1.6pp.",
                            tm_prompt, two_changes, tm_cb, two_imf)))
    check("the trimmed-mean figure itself can still be cited",
          not verify_draft("The RBA projects trimmed mean inflation of 3.3%.",
                           tm_prompt, two_changes, tm_cb, two_imf))
    check("prompt marks the RBA entry not headline-comparable",
          '"headline_comparable": false' in tm_prompt)

    print()
    if FAILURES:
        print(f"{len(FAILURES)} FAILED:")
        for f in FAILURES:
            print(f"  - {f}")
        return 1
    print("All newsletter verifier checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
