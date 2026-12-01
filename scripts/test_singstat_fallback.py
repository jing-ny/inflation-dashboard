#!/usr/bin/env python3
"""Offline checks for the SingStat search fallback (2026-11-30 miss).

Run: python3 scripts/test_singstat_fallback.py
"""
import os
import sys
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fetch_historical_cpi as f  # noqa: E402

FAILURES = []
YOY = "Percent Change In Consumer Price Index (CPI) Over Corresponding Period Of Previous Year, 2024 As Base Year, Monthly"


def check(name, cond, detail=""):
    print(f"  {'PASS' if cond else 'FAIL'}  {name}")
    if not cond:
        FAILURES.append(f"{name}: {detail}")


class Resp:
    def __init__(self, payload):
        self._p = payload

    def json(self):
        return self._p


def table(title):
    return {"Data": {"title": title, "row": [{"rowText": "All Items", "columns": [
        {"key": "2026 Sep", "value": "2.2"}, {"key": "2026 Oct", "value": "1.9"}]}]}}


def run(search_records, table_title, config):
    seen = []

    def fake_get(url, params=None, headers=None, timeout=None):
        seen.append(url)
        if url.endswith("/resourceid"):
            return Resp({"Data": {"records": search_records}})
        return Resp(table(table_title))

    with mock.patch.object(f.requests, "get", side_effect=fake_get):
        return f.fetch_singstat_cpi_series(config), seen


def main():
    cfg = dict(f.COUNTRIES["SG"])
    print("\nSingStat search fallback")
    obs, seen = run([], YOY, cfg)
    check("empty search falls back to the last known table and reads October",
          obs and obs[-1] == {"date": "2026-10-01", "value": 1.9}, f"{obs}")
    check("fallback reads the configured id", any(u.endswith("/tabledata/M213781") for u in seen), f"{seen}")

    obs, _ = run([], "Consumer Price Index (CPI), 2024 As Base Year, Monthly", cfg)
    check("fallback table that is not the YoY table is refused", obs == [], f"{obs}")

    no_fb = dict(cfg, singstat_fallback_resource_id=None)
    obs, _ = run([], YOY, no_fb)
    check("without a fallback id an empty search still returns []", obs == [], f"{obs}")

    recs = [{"id": "M999999", "title": YOY.replace("2024", "2029")}]
    obs, seen = run(recs, YOY, cfg)
    check("a search hit still wins over the fallback", any(u.endswith("/tabledata/M999999") for u in seen), f"{seen}")

    print()
    if FAILURES:
        print(f"{len(FAILURES)} FAILED:")
        for x in FAILURES:
            print(f"  - {x}")
        return 1
    print("All SingStat fallback checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
