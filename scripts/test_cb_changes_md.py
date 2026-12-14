#!/usr/bin/env python3
"""Offline checks for the CB forecast changes summary.

From 2026-11-30 to 2026-12-10 every Auto-Scrape CB Forecasts run crashed with
KeyError: 'source' while writing this summary: the BoE scraper's November 2026
result had no "source" label. merge_into_main() had already updated
cb_forecasts.json in the runner, but the crash came before the commit step, so
the November MPR and the Fed's December 9 projections never reached main.

    python3 scripts/test_cb_changes_md.py
"""
import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import auto_scrape_cb_forecasts as cb  # noqa: E402

FAILS = []
N = 0


def check(name, cond):
    global N
    N += 1
    print(("  ✅ " if cond else "  ❌ ") + name)
    if not cond:
        FAILS.append(name)


def proj(d):
    return [{"year": y, "value": v} for y, v in d.items()]


# Shapes copied from the 2026-12-10 run log.
FED = {"bank": "Federal Reserve", "country": "US",
       "source": "Fed Summary of Economic Projections",
       "source_url": "https://www.federalreserve.gov/monetarypolicy/fomcprojtabl20261209.htm",
       "metric": "PCE inflation (median)",
       "projections": proj({"2026": 3.7, "2027": 2.4, "2028": 2.2, "2029": 2.0})}
BOE_NO_SOURCE = {"bank": "Bank of England", "country": "UK",
                 "source_url": "https://www.bankofengland.co.uk/x.pdf",
                 "source_date": "November 2026",
                 "metric": "CPI inflation, Q4 four-quarter rate (MPC central projection)",
                 "projections": proj({"2026": 3.8, "2027": 4.0, "2028": 2.0, "2029": 1.8})}
CHANGES = [
    {"bank": "Federal Reserve", "country": "US", "year": "2027", "old": 2.3, "new": 2.4},
    {"bank": "Bank of England", "country": "UK", "year": "2026", "old": 3.35, "new": 3.8},
]
MERGED = [{"country": "US", "bank": "Federal Reserve", "projections": {}},
          {"country": "UK", "bank": "Bank of England", "projections": {}}]

print("build_changes_md")
try:
    md = cb.build_changes_md([FED, BOE_NO_SOURCE], CHANGES, MERGED, [], True)
    ok = True
except Exception as e:  # the 11-30 … 12-10 crash
    md, ok = "", False
    print(f"     {type(e).__name__}: {e}")
check("a forecast with no 'source' doesn't crash the summary", ok)
check("both changed banks get a section", "### Federal Reserve (US)" in md and "### Bank of England (UK)" in md)
check("missing source falls back to the bank's name", "[Bank of England](https://www.bankofengland.co.uk/x.pdf)" in md)
check("a given source label is used", "[Fed Summary of Economic Projections](" in md)
check("value changes listed", "**Federal Reserve** 2027: 2.3% → 2.4%" in md)
md2 = cb.build_changes_md([FED], [], [], [], True)
check("no changes → nothing-to-review line", "nothing to review" in md2)
nometric = {k: v for k, v in FED.items() if k != "metric"}
try:
    cb.build_changes_md([nometric], [], [], [], False)
    ok = True
except Exception:
    ok = False
check("a forecast with no 'metric' doesn't crash the summary", ok)

print("every scraper result carries a source label")
tree = ast.parse(open(os.path.join(HERE, "auto_scrape_cb_forecasts.py"), encoding="utf-8").read())
for fn in [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name.startswith("scrape_")]:
    for node in ast.walk(fn):
        if isinstance(node, ast.Dict):
            keys = {k.value for k in node.keys if isinstance(k, ast.Constant)}
            if {"bank", "country"} <= keys:
                check(f"{fn.name}() result has 'source'", "source" in keys)

print("main() --merge writes the summary and the merged file (scrapers stubbed)")
repo = os.path.dirname(HERE)
tmp = tempfile.mkdtemp()
try:
    os.makedirs(os.path.join(tmp, "docs", "data"))
    shutil.copy(os.path.join(repo, "docs", "data", "cb_forecasts.json"),
                os.path.join(tmp, "docs", "data", "cb_forecasts.json"))
    stub = (
        "import sys, json; sys.path.insert(0, %r)\n"
        "import auto_scrape_cb_forecasts as cb\n"
        "fc = json.loads(%r)\n"
        "cb.COUNTRY_SCRAPERS.clear()\n"
        "for f in fc:\n"
        "    cb.COUNTRY_SCRAPERS[f['country']] = (lambda f=f: f)\n"
        "sys.argv = ['x', '--merge', '--force']\n"
        "cb.main()\n"
    ) % (HERE, json.dumps([FED, BOE_NO_SOURCE]))
    r = subprocess.run([sys.executable, "-c", stub], cwd=tmp, capture_output=True, text=True)
    if r.returncode:
        print(r.stdout[-1500:], r.stderr[-1500:])
    check("run exits 0", r.returncode == 0)
    summ = os.path.join(tmp, "docs", "data", "cb_forecasts_changes.md")
    check("changes summary written", os.path.exists(summ))
    data = json.load(open(os.path.join(tmp, "docs", "data", "cb_forecasts.json")))
    check("US 2027 now 2.4 in cb_forecasts.json", data["forecasts"]["US"]["projections"].get("2027") == 2.4)
    check("UK 2026 now 3.8 in cb_forecasts.json", data["forecasts"]["UK"]["projections"].get("2026") == 3.8)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\n{N - len(FAILS)}/{N} passed")
sys.exit(1 if FAILS else 0)
