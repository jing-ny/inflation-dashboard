#!/usr/bin/env python3
"""Offline checks: after a wholesale history rebuild (JP's move to the 2025
base, #140), the headline latest/previous follow the rebuilt series.

    python3 scripts/test_history_replace_headline.py
"""
import copy
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fetch_historical_cpi as f  # noqa: E402

FAILS = []
N = 0


def check(name, cond):
    global N
    N += 1
    print(("  ✅ " if cond else "  ❌ ") + name)
    if not cond:
        FAILS.append(name)


def months(n, end="2026-10"):
    y, m = map(int, end.split("-"))
    out = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return out[::-1]


OLD = "MIC"
DATES = months(24)
# Stored on the 2020 base: Sep 2.2, Oct 2.4; rebuilt on 2025 base: Sep 2.1, Oct 2.3.
stored_vals = {d: 2.0 for d in DATES} | {"2026-09": 2.2, "2026-10": 2.4}
new_vals = {d: 1.9 for d in DATES} | {"2026-09": 2.1, "2026-10": 2.3}


def pt(d, v, **extra):
    return dict({"date": d, "value": v, "source": OLD,
                 "source_url": "https://www.stat.go.jp/english/data/cpi/",
                 "fetch_date": "2026-11-30"}, **extra)


def existing_jp():
    return {"JP": {"history": [pt(d, stored_vals[d]) for d in DATES],
                   "latest": pt("2026-10", 2.4), "previous": pt("2026-09", 2.2)}}


def fetched(vals, dates, replace=True, extra=None):
    hist = [dict({"date": d, "value": vals[d]}, **((extra or {}).get(d, {}))) for d in dates]
    return {"history": hist, "history_replace": replace,
            "latest": dict(hist[-1]), "previous": dict(hist[-2])}


print("same period, rebuilt")
m = f.merge_country_data(existing_jp(), fetched(new_vals, DATES), "JP")
check("latest follows rebuilt 2.3", m["latest"]["date"] == "2026-10" and m["latest"]["value"] == 2.3)
check("previous follows rebuilt 2.1", m["previous"]["date"] == "2026-09" and m["previous"]["value"] == 2.1)
check("latest keeps provenance", all(m["latest"].get(k) for k in ("source", "source_url", "fetch_date")))

print("new month in the same run as the rebuild")
d2 = DATES + ["2026-11"]
v2 = dict(new_vals, **{"2026-11": 2.2})
m = f.merge_country_data(existing_jp(), fetched(v2, d2), "JP")
check("latest is November", m["latest"]["date"] == "2026-11")
check("previous October is the rebuilt 2.3, not the old 2.4",
      m["previous"]["date"] == "2026-10" and m["previous"]["value"] == 2.3)
hist = {h["date"]: h["value"] for h in m["history"]}
check("previous matches history", hist["2026-10"] == m["previous"]["value"])
check("previous carries provenance", all(m["previous"].get(k) for k in ("source", "source_url", "fetch_date")))

print("extra keys on a rebuilt point survive")
m = f.merge_country_data(existing_jp(), fetched(new_vals, DATES, extra={"2026-10": {"provisional": True}}), "JP")
check("provisional kept on latest", m["latest"].get("provisional") is True)

print("append fallback (rebuild doesn't cover stored history): headline untouched")
short = DATES[-6:]
m = f.merge_country_data(existing_jp(), fetched(new_vals, short), "JP")
check("latest stays 2.4", m["latest"]["value"] == 2.4)
check("previous stays 2.2", m["previous"]["value"] == 2.2)

print("no history_replace: same-period headline never overwritten")
m = f.merge_country_data(existing_jp(), fetched(new_vals, DATES, replace=False), "JP")
check("latest stays 2.4", m["latest"]["value"] == 2.4)

print("AU: monthly headline isn't in its quarterly history")
qs = [f"{y}-Q{q}" for y in range(2021, 2027) for q in (1, 2, 3, 4)][:-1]  # to 2026-Q3
au_exist = {"AU": {"history": [{"date": q, "value": 3.0, "source": "ABS", "source_url": "x", "fetch_date": "2026-12-07"} for q in qs],
                   "latest": {"date": "2026-10", "value": 4.9, "source": "ABS", "source_url": "x", "fetch_date": "2026-11-30"},
                   "previous": {"date": "2026-09", "value": 4.5, "source": "ABS", "source_url": "x", "fetch_date": "2026-11-30"}}}
au_fetch = {"history": [{"date": q, "value": 3.1} for q in qs], "history_replace": True,
            "latest": {"date": "2026-10", "value": 4.9}, "previous": {"date": "2026-09", "value": 4.5}}
m = f.merge_country_data(copy.deepcopy(au_exist), au_fetch, "AU")
check("AU latest unchanged", m["latest"] == au_exist["AU"]["latest"])
check("AU previous unchanged", m["previous"] == au_exist["AU"]["previous"])

print(f"\n{N - len(FAILS)}/{N} passed")
sys.exit(1 if FAILS else 0)
