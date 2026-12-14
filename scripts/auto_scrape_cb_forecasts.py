#!/usr/bin/env python3
"""
Auto-scrape Central Bank Forecasts

Fetches forecast pages from central banks, extracts inflation projections
using pattern matching, and outputs a draft JSON for review.

Usage:
    python scripts/auto_scrape_cb_forecasts.py

Output:
    - data/cb_forecasts_draft.json (new values found)
    - data/cb_forecasts_changes.md (summary of changes for PR)
"""

import argparse
import json
import re
import os
from datetime import datetime, timezone
from typing import Optional
from urllib.request import urlopen, Request
from urllib.error import URLError
import ssl

# Use default SSL verification (secure)
ssl_context = ssl.create_default_context()

CURRENT_YEAR = datetime.now().year
HEADERS = {'User-Agent': 'Mozilla/5.0 (compatible; InflationDashboard/1.0)'}

# Browser-like headers for sources whose WAF rejects the honest
# InflationDashboard UA (MAS sits behind such a WAF — #42). Kept separate so
# the well-behaved scrapers (BoJ/Fed/ECB/…) keep advertising the honest UA and
# we don't change their request fingerprint (the #6 done-when constraint).
BROWSER_HEADERS = {
    'User-Agent': ('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) '
                   'AppleWebKit/537.36 (KHTML, like Gecko) '
                   'Chrome/126.0.0.0 Safari/537.36'),
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
    'Accept-Language': 'en-US,en;q=0.9',
}


def fetch_url(url, headers=None):
    """Fetch URL content with error handling."""
    try:
        req = Request(url, headers=headers or HEADERS)
        with urlopen(req, timeout=30, context=ssl_context) as response:
            return response.read().decode('utf-8', errors='ignore')
    except URLError as e:
        print(f"  ❌ Failed to fetch {url}: {e}")
        return None


def extract_numbers(text, around_pattern, count=4):
    """Extract decimal numbers near a pattern."""
    # Find the pattern and get surrounding text
    match = re.search(around_pattern, text, re.IGNORECASE)
    if not match:
        return []
    
    # Get text around the match
    start = max(0, match.start() - 200)
    end = min(len(text), match.end() + 500)
    context = text[start:end]
    
    # Extract numbers that look like inflation rates (0.0 - 15.0)
    numbers = re.findall(r'(\d{1,2}\.\d{1})', context)
    # Filter to reasonable inflation values
    values = [float(n) for n in numbers if 0.0 <= float(n) <= 15.0]
    return values[:count]


def _ecb_cell_text(cell_html):
    """Strip tags + decode common entities + normalise whitespace in a table cell."""
    t = re.sub(r'<[^>]+>', '', cell_html)
    t = t.replace('&nbsp;', ' ').replace('\xa0', ' ').replace('&amp;', '&')
    return re.sub(r'\s+', ' ', t).strip()


def _ecb_row_cells(tr_html):
    """Extract plain-text cells from a single <tr>...</tr> chunk."""
    cells_raw = re.findall(r'<t[dh]\b[^>]*>(.*?)</t[dh]>', tr_html, re.DOTALL | re.IGNORECASE)
    return [_ecb_cell_text(c) for c in cells_raw]


def _ecb_parse_float(s):
    """Parse an inflation-rate-like float. Reject obvious year strings."""
    s = s.strip()
    if re.fullmatch(r'20\d{2}', s):  # year, not a value
        return None
    try:
        v = float(s)
    except (ValueError, TypeError):
        return None
    # Headline HICP rarely strays outside ±20pp. Anything wider is suspicious.
    return v if -20.0 <= v <= 20.0 else None


def scrape_ecb():
    """Scrape ECB Staff Projections — headline HICP, baseline scenario.

    Parses the canonical summary table at the bottom of the ECB Staff
    Macroeconomic Projections page. Strategy: walk every <tr>; find a
    year-header row (>=4 consecutive cells matching ``20\\d{2}``); look at
    the next few rows for one whose first cell text is exactly ``"HICP"``
    (not ``"HICP excluding..."``, ``"HICP energy"``, etc.); take the 4
    numeric cells after the label, pair them with the year-header cells.

    Two reasons for the structured approach (vs. the prior regex-over-HTML
    and prose-fallback paths):

    1. ECB pages have many narrative paragraphs that mention "inflation" in
       close proximity to "HICP". Regex over prose happily picked up GDP
       growth, oil prices, etc. and emitted them as HICP values — same
       failure mode scrape_boe documents.

    2. The page actually contains multiple "HICP" cells: the alternative-
       scenarios table at the top has a sparse year structure (one year per
       row), while the projections-summary table at the bottom has the
       full 4-year horizon in one row. Anchoring on "year-header above,
       HICP-row beneath" reliably selects the summary table.

    Publication date is parsed from the URL (``projectionsYYYYMM``) so it
    survives even when the page-prose date wording changes.
    """
    print("📊 Scraping ECB...")
    url = None
    pub_year = pub_month = None

    # Discover the latest projections page from the index
    index_url = "https://www.ecb.europa.eu/pub/projections/html/index.en.html"
    index_html = fetch_url(index_url)
    if index_html:
        links = re.findall(
            r'href="([^"]*projections(\d{4})(\d{2})[^"]*\.en\.html)"', index_html
        )
        if links:
            rel, pub_year_str, pub_month_str = links[0]
            if rel.startswith('http'):
                url = rel
            elif rel.startswith('/'):
                url = "https://www.ecb.europa.eu" + rel
            else:
                url = "https://www.ecb.europa.eu/" + rel
            pub_year = int(pub_year_str)
            pub_month = int(pub_month_str)

    if not url:
        print("  ⚠️  Could not find ECB projections URL from index page")
        return None

    html = fetch_url(url)
    if not html:
        return None

    # Walk every <tr>; cache cells.
    trs = re.findall(r'<tr\b[^>]*>(.*?)</tr>', html, re.DOTALL | re.IGNORECASE)
    rows = [_ecb_row_cells(tr) for tr in trs]

    # Find (year-header, HICP-row) pairs. Prefer the first one we find;
    # the summary table sits near the bottom of the page and is the only
    # spot where 4 consecutive years immediately precede a standalone
    # "HICP" cell with >=4 numeric values trailing.
    is_year = lambda s: bool(re.fullmatch(r'20\d{2}', s))

    chosen = None
    for i, cells in enumerate(rows):
        # Look for >=4 consecutive year cells starting somewhere in this row
        for start in range(len(cells)):
            run = []
            for c in cells[start:]:
                if is_year(c):
                    run.append(c)
                else:
                    break
            if len(run) < 4:
                continue
            # Year header found. Search the next few rows for "HICP" exactly.
            for j in range(i + 1, min(i + 5, len(rows))):
                nxt = rows[j]
                if 'HICP' not in nxt:
                    continue
                idx = nxt.index('HICP')
                vals = []
                for c in nxt[idx + 1:]:
                    v = _ecb_parse_float(c)
                    if v is not None:
                        vals.append(v)
                    if len(vals) >= 4:
                        break
                if len(vals) >= 4:
                    chosen = {'years': run[:4], 'values': vals[:4]}
                    break
            if chosen:
                break
        if chosen:
            break

    if not chosen:
        print("  ⚠️  scrape_ecb: could not locate canonical HICP summary table "
              "(year-header row followed by 'HICP' row with >=4 numeric cells)")
        return None

    projections = [
        {"year": y, "value": v} for y, v in zip(chosen['years'], chosen['values'])
    ]

    result = {
        "bank": "European Central Bank",
        "country": "EA",
        "metric": "HICP Inflation (Baseline)",
        "source": "ECB Staff Projections",
        "source_url": url,
        "projections": projections,
    }
    if pub_year and pub_month:
        result["source_date"] = f"{pub_year}-{pub_month:02d}-01"
    return result


_MON_FULL = {
    'january': 1, 'february': 2, 'march': 3, 'april': 4, 'may': 5, 'june': 6,
    'july': 7, 'august': 8, 'september': 9, 'october': 10, 'november': 11,
    'december': 12,
}


def _discover_boe_mpr_pdf():
    """Discover the latest BoE Monetary Policy Report PDF URL + publication date.

    The /monetary-policy hub links the latest report at
    /monetary-policy-report/<year>/<month>-<year>; the report PDF lives at the
    parallel media path
    /-/media/boe/files/monetary-policy-report/<year>/<month>/monetary-policy-report-<month>-<year>.pdf

    Returns (pdf_url, 'YYYY-MM-01') or (None, None).
    """
    hub = fetch_url("https://www.bankofengland.co.uk/monetary-policy", headers=BROWSER_HEADERS)
    if not hub:
        print("  ⚠️  BoE monetary-policy hub not reachable")
        return None, None
    m = re.search(r'/monetary-policy-report/(\d{4})/([a-z]+)-\d{4}', hub, re.IGNORECASE)
    if not m:
        print("  ⚠️  Could not find an MPR link on the hub page")
        return None, None
    year, month = m.group(1), m.group(2).lower()
    pdf_url = (f"https://www.bankofengland.co.uk/-/media/boe/files/"
               f"monetary-policy-report/{year}/{month}/"
               f"monetary-policy-report-{month}-{year}.pdf")
    mn = _MON_FULL.get(month)
    pub_date = f"{year}-{mn:02d}-01" if mn else f"{year}-01-01"
    print(f"  ℹ️  Latest MPR: {month} {year} → {pdf_url}")
    return pdf_url, pub_date


def scrape_boe():
    """Scrape the Bank of England Monetary Policy Report's Table 3.B.

    Prose extraction stays off: the MPR mentions headline CPI, services, food
    and energy inflation in the same sentence style, and regex over prose once
    overwrote curated forecasts with "food price inflation 4.6%" read as
    headline CPI. Only the structured Table 3.B is read (#10).

    November 2026 and later: the central projection is the forecast, and the
    scenarios published alongside it are kept for the country page. April
    2026 (scenarios only): the cross-scenario range, as before.

    Returns None, keeping the curated UK entry, when the table can't be read.
    """
    print("📊 Scraping BoE...")

    pdf_url, pub_date = _discover_boe_mpr_pdf()
    if not pdf_url:
        return None

    pdf_bytes = _fetch_pdf_bytes(pdf_url, headers=BROWSER_HEADERS)
    if pdf_bytes is None:
        return None
    print(f"  ℹ️  MPR PDF fetched ({len(pdf_bytes)} bytes)")

    try:
        import pdfplumber
    except ImportError:
        print("  ❌ pdfplumber not installed — add it to workflow requirements")
        return None

    import io
    try:
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            text = "\n".join((page.extract_text() or "") for page in pdf.pages)
    except Exception as e:
        print(f"  ⚠️  pdfplumber failed to parse MPR PDF: {type(e).__name__}: {e}")
        return None

    lines = text.splitlines()
    years, paths, central = _parse_boe_table_3b(lines)

    if not central and len(paths) < 2:
        print(f"  ⏸️  scrape_boe: parsed {len(paths)} path(s) and no central projection; "
              "expected a central projection or ≥2 scenarios — preserving curated UK forecast")
        return None

    result = {
        "bank": "Bank of England",
        "country": "UK",
        "source": "BoE Monetary Policy Report (Table 3.B)",
        "source_url": pdf_url,
        "source_date": pub_date,
        "scenarios": paths,
    }
    if central:
        # November 2026 onwards: the MPC is back to a central projection, with
        # scenarios alongside it. The central path is the forecast; the
        # scenarios are context, shown on the country page (CLAUDE.md #2: the
        # Bank's own headline number, not one we derive).
        result.update({
            "metric": "CPI inflation, Q4 four-quarter rate (MPC central projection)",
            "central_scenario": central,
            "projections": [{"year": y, "value": paths[central][y]}
                            for y in years if y in paths[central]],
        })
        print(f"  ✅ BoE central projection: {paths[central]}")
    else:
        # April 2026: alternative scenarios only (#10). Picking one would be
        # editorialising, so expose the cross-scenario range; the midpoint
        # feeds the anomaly gate and single-value consumers.
        projection_range, midpoints = {}, []
        for y in years:
            vals = [pth[y] for pth in paths.values() if y in pth]
            if vals:
                lo, hi = min(vals), max(vals)
                projection_range[y] = [lo, hi]
                midpoints.append({"year": y, "value": round((lo + hi) / 2, 2)})
        result.update({
            "metric": "CPI inflation (MPC scenario range)",
            "projection_range": projection_range,
            "projections": midpoints,
        })
        print(f"  ✅ CPI range by year: {projection_range}")
    print(f"  ✅ BoE paths { {k: paths[k] for k in paths} }")
    return result


# A block label inside Table 3.B: "Central projection", "Scenario A" (April
# 2026), or "<Something> scenario" (November 2026: "Adverse inflation
# scenario", "Weaker demand scenario"). Whole line only, so prose that merely
# mentions a scenario never starts a block.
_BOE_BLOCK_RE = re.compile(
    r'^\s*(Central projection|Scenario\s+[A-Z]\b[^0-9]*|[A-Z][A-Za-z\- ]{2,40}\sscenario)\s*$')
_BOE_CPI_RE = re.compile(r'^\s*CPI inflation \([a-z]\)\s+(.+)$')
_BOE_PAREN_RE = re.compile(r'\(\s*-?\d+(?:\.\d+)?\s*\)')


def _parse_boe_table_3b(lines):
    """Parse the MPR's Table 3.B into per-path CPI projections.

    Handles both layouts seen so far:

    - April 2026, "Table 3.B: Summary of scenarios": blocks "Scenario A/B/C",
      no central projection.
    - November 2026, "Table 3.B: Summary of outputs of the central projection
      and scenarios": blocks "Central projection", "Adverse inflation
      scenario", "Weaker demand scenario". The central rows interleave the
      previous Report's values in parentheses ("3.8 (3.2) 4.0 (2.1) …"),
      which are stripped before reading the numbers.

    Each block's "CPI inflation (x)" row gives one value per year column
    ("2026 Q4 2027 Q4 …"). Other rows that mention CPI ("Energy prices –
    direct contribution to CPI inflation") never match, because the row must
    start with "CPI inflation (".

    Returns (years, paths, central_name). ``paths`` maps a block name ("A",
    "Central projection", …) to {year: value}; ``central_name`` is the
    central block's name or None. Several lines name the table (contents,
    prose, the table itself), so the first region that yields a central
    projection or ≥2 paths wins.
    """
    for i, line in enumerate(lines):
        if not re.search(r'Table 3\.B:\s*Summary of|Summary of scenarios', line):
            continue
        region = []
        for l in lines[i + 1:i + 90]:
            # Stop at the next table, but not at this one's continuation
            # header after a page break ("Table 3.B (continued)").
            if re.match(r'\s*Table \d', l) and not re.match(r'\s*Table 3\.B\b', l):
                break
            region.append(l)
        years = []
        for l in region:
            ys = re.findall(r'(20\d{2})\s*Q[1-4]', l)
            if len(ys) >= 2:
                years = ys
                break
        if not years:
            continue
        # rows[name]: table rows ("GDP (c) 2.2 …") seen under each block label.
        # A label with none under it is a prose heading, not a table block.
        paths, current, block, rows = {}, None, None, {}
        for l in region:
            bm = _BOE_BLOCK_RE.match(l)
            if bm:
                label = bm.group(1).strip()
                block = label
                rows.setdefault(label, 0)
                sm = re.match(r'Scenario\s+([A-Z])\b', label)
                current = sm.group(1) if sm else label
                continue
            if block and re.search(r'\([a-z]\)\s+-?\d+\.\d', l):
                rows[block] += 1
            cm = _BOE_CPI_RE.match(l)
            if cm and current:
                nums = re.findall(r'-?\d+\.\d+', _BOE_PAREN_RE.sub(' ', cm.group(1)))
                if len(nums) >= len(years):
                    vals = {years[k]: round(float(nums[k]), 2) for k in range(len(years))
                            if -5.0 <= float(nums[k]) <= 20.0}
                    if vals:
                        paths[current] = vals
                current = None
        if rows.get("Central projection") and "Central projection" not in paths:
            # The table has a central-projection block but its CPI row didn't
            # parse (wrapped or reformatted). Falling back to a range over the
            # scenarios alone would publish the wrong thing, so skip this
            # region; if no other region reads, the curated entry stays.
            print("  ⚠️  BoE Table 3.B: central projection found but its CPI row "
                  "didn't parse — not falling back to the scenarios")
            continue
        central = "Central projection" if "Central projection" in paths else None
        if central or len(paths) >= 2:
            return years, paths, central
    return [], {}, None


def scrape_rba():
    """Scrape RBA Statement on Monetary Policy.

    The RBA SMP folder layout is /publications/smp/YYYY/<month>/ containing
    overview.html, contents.html, and a PDF — there is no per-chapter
    economic-outlook.html in recent SMPs (the old URL we used 404s).

    overview.html contains a clean projection table with year-ended Dec/June
    columns. We parse the "Trimmed mean inflation" row (RBA's preferred
    underlying measure) and emit only the Dec columns as year-keyed values.
    """
    print("📊 Scraping RBA...")

    index_url = "https://www.rba.gov.au/publications/smp/"
    index_html = fetch_url(index_url)
    if not index_html:
        return None

    folder_links = re.findall(r'href="(/publications/smp/\d{4}/\w+/)"', index_html)
    if not folder_links:
        print("  ⚠️  Could not find RBA SMP folder from index page")
        return None

    folder = folder_links[0]
    url = "https://www.rba.gov.au" + folder + "overview.html"

    html = fetch_url(url)
    if not html:
        return None

    # Strip tags + normalise whitespace; the projection table is in plain
    # text once HTML is removed.
    clean = re.sub(r'<script\b[^<]*(?:(?!</script>)<[^<]*)*</script>', ' ', html, flags=re.I)
    clean = re.sub(r'<style\b[^<]*(?:(?!</style>)<[^<]*)*</style>', ' ', clean, flags=re.I)
    text = re.sub(r'<[^>]+>', ' ', clean)
    text = re.sub(r'&nbsp;', ' ', text)
    text = re.sub(r'\s+', ' ', text)

    header_match = re.search(
        r'Year-?ended\s+'
        r'((?:(?:Dec|June|March|Sept(?:ember)?)\s+\d{4}\s*){4,8})',
        text)
    if not header_match:
        print("  ⚠️  Could not locate 'Year-ended' header in RBA overview")
        return None

    month_years = re.findall(r'(Dec|June|March|Sept(?:ember)?)\s+(\d{4})',
                             header_match.group(1))
    n = len(month_years)
    if n < 4:
        print(f"  ⚠️  RBA header had only {n} columns; expected ≥4")
        return None

    row_match = re.search(
        r'Trimmed mean inflation\s+' + r'(\d+\.\d+)\s+' * (n - 1) + r'(\d+\.\d+)',
        text)
    if not row_match:
        print("  ⚠️  Could not locate 'Trimmed mean inflation' row in RBA overview")
        return None

    values = [float(v) for v in row_match.groups()]

    projections = []
    seen_years = set()
    for (month, year), val in zip(month_years, values):
        if month != 'Dec':
            continue
        if not (0 < val < 15):
            continue
        if year in seen_years:
            continue
        projections.append({"year": year, "value": val})
        seen_years.add(year)

    if not projections:
        print("  ⚠️  RBA overview parsed but no usable Dec projections")
        return None

    # Source date as YYYY-MM-DD (day-1 anchor — RBA SMPs publish in the
    # first half of the named month; the merge layer converts to display
    # form for the UI).
    folder_match = re.search(r'/(\d{4})/(\w+)/$', folder)
    source_date = None
    if folder_match:
        from datetime import date as _date
        year_str, month_str = folder_match.groups()
        months = ['jan', 'feb', 'mar', 'apr', 'may', 'jun',
                  'jul', 'aug', 'sep', 'oct', 'nov', 'dec']
        try:
            month_num = months.index(month_str.lower()[:3]) + 1
            source_date = _date(int(year_str), month_num, 1).strftime("%Y-%m-%d")
        except (ValueError, IndexError):
            pass

    result = {
        "bank": "Reserve Bank of Australia",
        "country": "AU",
        "metric": "Trimmed mean inflation",
        "source": "Statement on Monetary Policy",
        "source_url": url,
        "projections": projections,
    }
    if source_date:
        result["source_date"] = source_date
    return result


def scrape_boc():
    """Scrape Bank of Canada Monetary Policy Report.

    BoC restructured its MPR URLs: old reports lived at
    /YYYY/MM/mpr-YYYY-MM-DD/ but current ones are at
    /publications/mpr/mpr-YYYY-MM-DD/. The MPR is split across chapter
    sub-pages; the projection tables live on the /projections/ sub-page.

    Table 2 (annual) is the cleanest source: header is plain "2025 2026
    2027 2028" and the row label is "CPI inflation". We strip the
    previous-report comparison values (in parens) and align values to
    years from the header.
    """
    print("📊 Scraping BoC...")

    index_url = "https://www.bankofcanada.ca/publications/mpr/"
    index_html = fetch_url(index_url)
    if not index_html:
        return None

    # New URL scheme. Pattern: /publications/mpr/mpr-YYYY-MM-DD/
    links = re.findall(
        r'href="(https://www\.bankofcanada\.ca/publications/mpr/mpr-\d{4}-\d{2}-\d{2}/)"',
        index_html,
    )
    if not links:
        print("  ⚠️  Could not find BoC MPR URL from index page")
        return None

    mpr_url = links[0]
    projections_url = mpr_url.rstrip("/") + "/projections/"

    html = fetch_url(projections_url)
    if not html:
        return None

    clean = re.sub(r'<script\b[^<]*(?:(?!</script>)<[^<]*)*</script>', ' ', html, flags=re.I)
    clean = re.sub(r'<style\b[^<]*(?:(?!</style>)<[^<]*)*</style>', ' ', clean, flags=re.I)
    text = re.sub(r'<[^>]+>', ' ', clean)
    text = re.sub(r'&nbsp;', ' ', text)
    text = re.sub(r'&ndash;|&minus;', '-', text)
    text = re.sub(r'\s+', ' ', text)

    # Capture the CPI inflation row of Table 2 (annual). It ends at the
    # next memo / footnote / source marker.
    row_match = re.search(
        r'CPI inflation\s+([\d\.\s\(\)\-]+?)(?=Core inflation|\* Numbers|Sources)',
        text,
    )
    if not row_match:
        print("  ⚠️  Could not locate 'CPI inflation' row in BoC projections page")
        return None

    # Strip paren content (previous-report comparison values).
    row_clean = re.sub(r'\([^)]*\)', ' ', row_match.group(1))
    raw_values = [float(v) for v in re.findall(r'\d+\.\d+', row_clean)]
    if not raw_values:
        print("  ⚠️  BoC CPI row matched but no numeric values parsed")
        return None

    # Find the year header that precedes the CPI row — pick the last
    # sequence of 4+ consecutive years (YYYY YYYY ...) before the match.
    header_iter = list(
        re.finditer(r'((?:20\d{2}\s+){3,7}20\d{2})', text, 0)
    )
    header_iter = [h for h in header_iter if h.end() <= row_match.start()]
    if not header_iter:
        print("  ⚠️  Could not locate year header before BoC CPI row")
        return None

    years = re.findall(r'20\d{2}', header_iter[-1].group(1))
    n = min(len(years), len(raw_values))
    projections = []
    seen_years = set()
    for year, val in zip(years[:n], raw_values[:n]):
        if not (0 < val < 15) or year in seen_years:
            continue
        projections.append({"year": year, "value": val})
        seen_years.add(year)

    if not projections:
        print("  ⚠️  BoC projection row parsed but no usable year/value pairs")
        return None

    # Source date as YYYY-MM-DD from the URL (e.g. /mpr-2026-04-29/ →
    # 2026-04-29). Merge layer converts to display form for the UI.
    date_match = re.search(r'/mpr-(\d{4})-(\d{2})-(\d{2})/', mpr_url)
    source_date = None
    if date_match:
        year_str, month_str, day_str = date_match.groups()
        source_date = f"{year_str}-{month_str}-{day_str}"

    result = {
        "bank": "Bank of Canada",
        "country": "CA",
        "metric": "CPI Inflation",
        "source": "Monetary Policy Report",
        "source_url": projections_url,
        "projections": projections,
    }
    if source_date:
        result["source_date"] = source_date
    return result


def scrape_rbnz():
    """Scrape RBNZ Monetary Policy Statement.

    Disabled — three compounding problems block reliable scraping:
      1. The whole www.rbnz.govt.nz site is behind a Cloudflare Managed
         Challenge that rejects non-JS, non-browser-TLS clients with HTTP 403.
         Bypass requires `curl_cffi` (or a headless browser).
      2. The old /monetary-policy/monetary-policy-statement page is now a
         description page; individual MPS releases moved to a new URL scheme.
      3. The MPS forecast table lives in a PDF whose layout `pypdf` jumbles.
         A column-aware PDF parser is needed.

    Until the proper fix lands (#6), don't even attempt the fetch — it just
    pollutes every Mon/Thu workflow log with 403 warnings. Returning None
    preserves the curated NZ entry, which is the only correct behaviour.
    """
    print("📊 Scraping RBNZ...")
    print("  ⏸️  scrape_rbnz: extractor disabled — Cloudflare WAF + restructured "
          "pages + PDF table parsing required (#6); preserving curated NZ forecast")
    return None


def _discover_fed_sep_url():
    """Find the URL of the most recent Fed SEP from the FOMC calendar page.

    Returns (url, pub_date) or (None, None) if none found.
    """
    index_url = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
    html = fetch_url(index_url)
    if not html:
        return None, None

    # Pattern: href="/monetarypolicy/fomcprojtabl20260318.htm"
    links = re.findall(r'href="(/monetarypolicy/fomcprojtabl(\d{8})\.htm)"', html)
    if not links:
        return None, None

    links.sort(key=lambda x: x[1], reverse=True)
    rel, date_str = links[0]
    url = f"https://www.federalreserve.gov{rel}"
    pub_date = f"{date_str[:4]}-{date_str[4:6]}-{date_str[6:8]}"
    return url, pub_date


def _normalize_year_label(label):
    """'2026' stays '2026'; 'Longer run' -> 'longer_run'."""
    label = label.strip()
    if re.match(r'^\d{4}$', label):
        return label
    if "longer" in label.lower():
        return "longer_run"
    return label


def scrape_fed():
    """Scrape the Fed SEP for median PCE inflation projections."""
    print("📊 Scraping Fed SEP...")

    url, pub_date = _discover_fed_sep_url()
    if not url:
        print("  ⚠️  Could not discover Fed SEP URL from FOMC calendar")
        return None

    html = fetch_url(url)
    if not html:
        return None

    # Column year labels live in the header row as <th ... id="xt1bN">YEAR</th>
    # IDs b1..b4 are the Median block; b5..b8 Central Tendency; b9..b12 Range.
    header_matches = re.findall(r'<th[^>]*id="xt1b(\d+)"[^>]*>\s*([^<]+?)\s*</th>', html)
    header_map = {int(n): label for n, label in header_matches}
    median_years = [header_map.get(i) for i in (1, 2, 3, 4)]
    if not all(median_years):
        print(f"  ⚠️  Could not extract year header (got {median_years})")
        return None

    # PCE inflation row — top-level, class is exactly "stub" (not "stub in1").
    # The row contains 12 <td class="data"> cells; first 4 are the Medians.
    row = re.search(
        r'<th class="stub"[^>]*>\s*PCE inflation\s*</th>(.*?)</tr>',
        html, re.DOTALL
    )
    if not row:
        print("  ⚠️  PCE inflation row not found")
        return None

    value_matches = re.findall(r'<td class="data"[^>]*>\s*([\d.]+)\s*</td>', row.group(1))
    values = [float(v) for v in value_matches[:4]]
    if len(values) < 4:
        print(f"  ⚠️  Incomplete Median values (got {values})")
        return None

    projections = [
        {"year": _normalize_year_label(y), "value": v}
        for y, v in zip(median_years, values)
    ]

    return {
        "bank": "Federal Reserve",
        "country": "US",
        "metric": "PCE Inflation (Median FOMC projection)",
        "source": "Fed Summary of Economic Projections",
        "source_url": url,
        "source_date": pub_date,
        "projections": projections,
    }


def _discover_boj_outlook_pdf():
    """Find the URL of the most recent BoJ Outlook full-text PDF.

    Returns (url, pub_date) or (None, None).
    """
    index_url = "https://www.boj.or.jp/en/mopo/outlook/index.htm"
    html = fetch_url(index_url)
    if not html:
        return None, None

    # Full-text PDFs end in 'b.pdf'; summaries in 'a.pdf'. Pattern: gor<YY><MM>b.pdf
    links = re.findall(r'href="([^"]*?/gor(\d{2})(\d{2})b\.pdf)"', html)
    if not links:
        return None, None

    # Convert 2-digit year to 4-digit; sort descending by YYYYMM
    def sort_key(item):
        yy, mm = int(item[1]), int(item[2])
        year = 2000 + yy if yy < 90 else 1900 + yy
        return year * 100 + mm

    links.sort(key=sort_key, reverse=True)
    rel, yy, mm = links[0]
    if rel.startswith("http"):
        url = rel
    elif rel.startswith("/"):
        url = "https://www.boj.or.jp" + rel
    else:
        url = "https://www.boj.or.jp/en/mopo/outlook/" + rel

    pub_date = f"20{yy}-{mm}-01"
    return url, pub_date


def _fetch_pdf_bytes(url, headers=None):
    """Download a PDF and return its raw bytes (or None on failure)."""
    try:
        req = Request(url, headers=headers or HEADERS)
        with urlopen(req, timeout=60, context=ssl_context) as response:
            return response.read()
    except URLError as e:
        print(f"  ❌ Failed to fetch PDF {url}: {e}")
        return None


def _fetch_pdf_text(url, headers=None):
    """Download a PDF and return concatenated text of all pages."""
    pdf_bytes = _fetch_pdf_bytes(url, headers=headers)
    if pdf_bytes is None:
        return None

    try:
        from pypdf import PdfReader
    except ImportError:
        print("  ❌ pypdf not installed — add it to workflow requirements")
        return None

    import io
    reader = PdfReader(io.BytesIO(pdf_bytes))
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def scrape_boj():
    """Scrape BoJ Outlook for the Majority of the Policy Board Members' median
    CPI (all items less fresh food) forecasts. Fiscal-year basis."""
    print("📊 Scraping BoJ Outlook...")

    url, pub_date = _discover_boj_outlook_pdf()
    if not url:
        print("  ⚠️  Could not discover BoJ Outlook PDF from index")
        return None

    text = _fetch_pdf_text(url)
    if not text:
        return None

    # Confirm we're on the right table
    if "CPI (all items less fresh food)" not in text:
        print("  ⚠️  Forecast table (CPI less fresh food) not found in PDF")
        return None

    # Per fiscal year, a *forecast* row has three [median] brackets in order:
    # 1) Real GDP, 2) CPI (all items less fresh food), 3) CPI less fresh food & energy.
    # We want #2.
    #
    # Once a fiscal year's CPI is realised, the BoJ table promotes it to actual
    # data and the row shape becomes "+X.X to +X.X [+X.X] +Y.Y +Z.Z" — i.e. only
    # the GDP figure stays bracketed (because real GDP for that FY is still a
    # provisional median), while CPI and core-core appear as bare numbers. The
    # April 2026 Outlook is the first publication where FY2025 sits in this
    # promoted state (note 4: "The CPI figures for fiscal 2025 are actual
    # values.").
    #
    # The original regex required three brackets per row and didn't anchor on
    # row boundaries, so on the promoted FY it slid into the "Forecasts made
    # in <month> <year>" comparison row underneath and grabbed that row's GDP
    # median as if it were the current FY's CPI (e.g. emitted 2025: 0.9% when
    # the actual figure is 2.7%).
    #
    # Fix: forbid the regex from spanning into either the next "Fiscal YYYY"
    # row or a "Forecasts made in" comparison block. Rows where the CPI cell
    # has been promoted to actual data won't match (only one bracket inside
    # the row segment), so we silently skip them — actual CPI is sourced from
    # historical_cpi.json, not from the forecast appendix.
    boundary = r'(?:(?!Fiscal\s+\d{4}|Forecasts\s+made\s+in)[\s\S])*?'
    row_pattern = re.compile(
        r'Fiscal\s+(\d{4})\b'
        + boundary + r'\[\s*([+-]?\d+\.\d+)\s*\]'   # GDP median
        + boundary + r'\[\s*([+-]?\d+\.\d+)\s*\]'   # CPI (less fresh food) median
        + boundary + r'\[\s*([+-]?\d+\.\d+)\s*\]'   # core-core median
    )

    projections = []
    seen_years = set()
    for year, _gdp, cpi, _cc in row_pattern.findall(text):
        if year in seen_years:
            continue
        seen_years.add(year)
        # Strip leading '+' but preserve negative sign
        value = float(cpi)
        projections.append({"year": year, "value": round(value, 2)})

    if not projections:
        print("  ⚠️  Could not parse forecast rows")
        return None

    return {
        "bank": "Bank of Japan",
        "country": "JP",
        "metric": "CPI excluding fresh food (Median Policy Board projection, fiscal year)",
        "source": "BoJ Outlook for Economic Activity and Prices",
        "source_url": url,
        "source_date": pub_date,
        "projections": projections,
    }

# Where SARB keeps each MPC meeting's forecast report
# (<base>/<year>/<month>/forecast.pdf), as in the curated ZA source_url. The
# constant had gone missing, so scrape_sarb() raised NameError on every run (#129).
SARB_DAM_BASE = ("https://www.resbank.co.za/content/dam/sarb/publications/"
                 "statements/monetary-policy-statements")

# SARB's MPC meets roughly every two months; the forecast report only exists
# for meeting months, so non-meeting months 404 and are skipped during probing.
_SARB_MEETING_MONTHS = {1: "january", 3: "march", 5: "may",
                        7: "july", 9: "september", 11: "november"}


def _discover_sarb_forecast_pdf():
    """Find the latest SARB MPC forecast-report PDF.

    The MPC statement listing is JS-rendered (AEM) and exposes no static links,
    but each meeting's forecast report lives at the predictable path
    .../<year>/<month>/forecast.pdf. We walk back from the current month over
    SARB's bi-monthly meeting calendar and return the newest report that loads.

    Returns (pdf_bytes, pdf_url, 'YYYY-MM-01') or (None, None, None).
    """
    from datetime import date
    today = date.today()
    y, m = today.year, today.month
    for _ in range(14):  # ~2 years of months — comfortably finds a meeting
        month_name = _SARB_MEETING_MONTHS.get(m)
        if month_name:
            url = f"{SARB_DAM_BASE}/{y}/{month_name}/forecast.pdf"
            pdf_bytes = _fetch_pdf_bytes(url, headers=BROWSER_HEADERS)
            if pdf_bytes:
                return pdf_bytes, url, f"{y:04d}-{m:02d}-01"
        m -= 1
        if m == 0:
            m, y = 12, y - 1
    return None, None, None


def scrape_sarb():
    """Scrape SARB's MPC forecast report — headline CPI annual projections (#12).

    SARB publishes a "Summary of selected QPM forecast results" table in each
    meeting's forecast.pdf. The "1. Headline CPI" row carries quarterly values
    plus an annual column per year; we align that row to the period header and
    read the bare-year (annual) columns only. Anchored on the Headline CPI row
    and the explicit year columns — never prose, never the food/fuel/core rows,
    and never the parenthesised previous-meeting comparison row (CLAUDE.md #2).
    Values use SA decimal commas ("3,0" → 3.0).
    """
    print("📊 Scraping SARB...")

    pdf_bytes, pdf_url, pub_date = _discover_sarb_forecast_pdf()
    if not pdf_bytes:
        print("  ⏸️  scrape_sarb: no forecast report PDF reachable; preserving curated ZA forecast")
        return None
    print(f"  ℹ️  SARB forecast report: {pdf_url} ({len(pdf_bytes)} bytes)")

    try:
        import pdfplumber
    except ImportError:
        print("  ❌ pdfplumber not installed — add it to workflow requirements")
        return None
    import io
    try:
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            text = "\n".join((p.extract_text() or "") for p in pdf.pages)
    except Exception as e:
        print(f"  ⚠️  pdfplumber failed to parse SARB PDF: {type(e).__name__}: {e}")
        return None

    lines = text.splitlines()
    # Period header: the row carrying the quarter + annual column labels, e.g.
    # "(year-on-year) 25Q1 25Q2 25Q3 25Q4 2025 26Q1 ... 2028 Steady state".
    header = next((l for l in lines
                   if len(re.findall(r'\d{2}Q\d', l)) >= 3
                   and len(re.findall(r'20\d{2}', l)) >= 2), None)
    if not header:
        print("  ⏸️  scrape_sarb: QPM period header not found; preserving curated ZA forecast")
        return None
    period_tokens = re.findall(r'\d{2}Q\d|20\d{2}', header)

    # Current-meeting Headline CPI row (not the parenthesised previous-forecast
    # row, which starts with "(").
    data = next((l for l in lines
                 if re.match(r'\s*\d*\.?\s*Headline CPI', l)
                 and len(re.findall(r'-?\d+,\d+', l)) >= len(period_tokens)), None)
    if not data:
        print("  ⏸️  scrape_sarb: Headline CPI row not found; preserving curated ZA forecast")
        return None
    values = re.findall(r'-?\d+,\d+', data)

    projections = []
    for i, tok in enumerate(period_tokens):
        if re.fullmatch(r'20\d{2}', tok) and i < len(values):
            year = int(tok)
            if year >= CURRENT_YEAR:  # drop already-elapsed years
                val = float(values[i].replace(',', '.'))
                if -5.0 <= val <= 25.0:  # ZA headline CPI sanity band
                    projections.append({"year": str(year), "value": round(val, 2)})

    if not projections:
        print("  ⏸️  scrape_sarb: no annual Headline CPI columns parsed; preserving curated ZA forecast")
        return None

    print(f"  ✅ SARB Headline CPI (annual): {projections}")
    return {
        "bank": "South African Reserve Bank",
        "country": "ZA",
        "metric": "Headline CPI (MPC QPM projection, annual average)",
        "source": "SARB MPC forecast report (QPM)",
        "source_url": pdf_url,
        "source_date": pub_date,
        "projections": projections,
    }



MAS_SPF_INDEX = "https://www.mas.gov.sg/monetary-policy/mas-survey-of-professional-forecasters"

_MON_ABBR = {
    'jan': 1, 'feb': 2, 'mar': 3, 'apr': 4, 'may': 5, 'jun': 6,
    'jul': 7, 'aug': 8, 'sep': 9, 'oct': 10, 'nov': 11, 'dec': 12,
}


def _discover_mas_spf_pdf():
    """Find the latest MAS Survey of Professional Forecasters write-up PDF.

    The SPF is published quarterly (Mar/Jun/Sep/Dec). The landing page links
    each release's write-up PDF directly, hosted under the media library as

        .../mas-survey-of-professional-forecasters/<year>/survey-writeup-<mon>-<year>-web.pdf

    (e.g. survey-writeup-mar-2026-web.pdf). We date each link off the
    <mon>-<year> in its filename and pick the newest.

    Returns (pdf_url, 'YYYY-MM-01') or (None, None). Heavily logged because
    the MAS markup is only observable from a network that can reach it (#42).
    """
    html = fetch_url(MAS_SPF_INDEX, headers=BROWSER_HEADERS)
    if not html:
        print("  ⚠️  MAS SPF landing page not reachable")
        return None, None
    print(f"  ℹ️  MAS SPF landing fetched ({len(html)} bytes)")

    candidates = []
    for href in re.findall(r'href="([^"]+\.pdf[^"]*)"', html, re.I):
        m = re.search(r'survey-writeup-([a-z]{3})[a-z]*-(\d{4})', href, re.I)
        if not m:
            continue
        month = _MON_ABBR.get(m.group(1).lower())
        if month:
            candidates.append((int(m.group(2)), month, href))
    candidates = sorted(set(candidates), key=lambda c: (c[0], c[1]), reverse=True)
    print(f"  ℹ️  {len(candidates)} SPF write-up PDF link(s) found"
          + (f"; latest → {candidates[0][2]}" if candidates else ""))
    if not candidates:
        return None, None

    year, month, href = candidates[0]
    pdf_url = href if href.startswith("http") else "https://www.mas.gov.sg" + href
    pub_date = f"{year:04d}-{month:02d}-01"
    return pdf_url, pub_date


def scrape_mas():
    """Scrape the MAS Survey of Professional Forecasters — headline
    'CPI-All Items Inflation' median.

    Per CLAUDE.md #1 this is the "fix it properly" route for #42 (MAS publishes
    no machine-readable feed; the SPF is a quarterly PDF). Extraction anchors on
    the exact 'CPI-All Items' results row and refuses to emit anything if that
    row isn't found, rather than regex-grepping prose (the #10/#12 failure mode).

    The SPF asks forecasters for the *current calendar year* CPI-All Items
    inflation (and, in the Q4/Q1 rounds, the year ahead). We map the year
    columns from the table header so a value is only emitted against a year we
    can positively identify.
    """
    print("📊 Scraping MAS SPF...")

    pdf_url, pub_date = _discover_mas_spf_pdf()
    if not pdf_url:
        print("  ⏸️  scrape_mas: could not locate SPF results PDF; preserving curated SG forecast")
        return None

    pdf_bytes = _fetch_pdf_bytes(pdf_url, headers=BROWSER_HEADERS)
    if pdf_bytes is None:
        return None
    print(f"  ℹ️  SPF PDF fetched ({len(pdf_bytes)} bytes) from {pdf_url}")

    try:
        import pdfplumber  # structured table extraction (CLAUDE.md #1 new dep)
    except ImportError:
        print("  ❌ pdfplumber not installed — add it to workflow requirements")
        return None

    import io
    # The SPF write-up summarises each forecast year in an annual table titled
    #   "Forecasts of GDP Growth and CPI-All Items Inflation for <YEAR>"
    # with columns "Median Mean Min Max" and a row beginning "CPI-All Items".
    # pdfplumber's *table* extraction stuffs whole columns into single newline-
    # joined cells, but its *text* extraction renders those tables as clean
    # lines (e.g. "CPI-All Items 1.7 1.6 1.0 2.0"). So we read the text, anchor
    # on the table title + the Median/Mean/Min/Max header, and take the Median
    # column — the published headline figure, never MAS Core / GDP / a quarterly
    # sub-row. If the structure isn't found we emit nothing (CLAUDE.md #2).
    try:
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            text = "\n".join((page.extract_text() or "") for page in pdf.pages)
    except Exception as e:  # pdfplumber can raise on malformed/scanned PDFs
        print(f"  ⚠️  pdfplumber failed to parse SPF PDF: {type(e).__name__}: {e}")
        return None

    if os.environ.get("MAS_DEBUG"):  # dump every CPI line + annual-table title
        for ln in text.splitlines():
            if 'Forecasts of GDP Growth' in ln or ln.strip().startswith('CPI-All Items'):
                print("      [diag] " + re.sub(r'\s+', ' ', ln).strip())

    projections = []
    seen = set()
    title_re = re.compile(
        r'Forecasts of GDP Growth and CPI-All Items Inflation for\s+(20\d{2})',
        re.IGNORECASE)
    for m in title_re.finditer(text):
        year = m.group(1)
        if year in seen or int(year) < CURRENT_YEAR:
            continue
        window = text[m.end(): m.end() + 500]
        # Confirm the column order before trusting position 1 = Median.
        hdr = re.search(r'Median\s+Mean\s+Min\s+Max', window, re.IGNORECASE)
        if not hdr:
            continue  # unexpected layout — don't guess (CLAUDE.md #2)
        row = re.search(
            r'CPI-All Items\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)',
            window[hdr.start():], re.IGNORECASE)
        if not row:
            continue
        median = float(row.group(1))  # Median is the first of the four columns
        if -5.0 <= median <= 15.0:    # SG CPI sanity band
            seen.add(year)
            projections.append({"year": year, "value": round(median, 2)})

    if not projections:
        print("  ⏸️  scrape_mas: annual 'CPI-All Items' median table not found; "
              "preserving curated SG forecast")
        idx = text.find('CPI-All Items')
        if idx != -1:
            print("      [diag] near CPI-All Items: "
                  + re.sub(r'\s+', ' ', text[idx:idx + 120]))
        return None

    # The write-up gives the clean "Median Mean Min Max" annual table only for
    # the year(s) ahead — the current calendar year appears solely in
    # distribution/quarterly tables whose column order we won't guess at
    # (CLAUDE.md #2). merge_into_main *replaces* the projections dict, so to
    # avoid blanking the current-year cell we overlay the freshly-scraped
    # year(s) onto the existing curated SG projections (themselves SPF figures).
    # Net effect: the year-ahead median auto-refreshes every quarter and the
    # row's publication_date tracks the latest survey (the #42 freshness goal),
    # while years not in the clean table are left untouched rather than lost.
    scraped = {p["year"]: p["value"] for p in projections}
    existing = {}
    try:
        with open("docs/data/cb_forecasts.json", encoding="utf-8") as f:
            existing = ((json.load(f).get("forecasts", {}).get("SG", {}) or {})
                        .get("projections", {}) or {})
    except (OSError, json.JSONDecodeError):
        pass
    combined = {str(y): v for y, v in existing.items()}
    combined.update(scraped)
    projections = [{"year": y, "value": v} for y, v in sorted(combined.items())]

    print(f"  ✅ MAS SPF CPI-All Items median (scraped {sorted(scraped)}; "
          f"row now {projections})")
    return {
        "bank": "Monetary Authority of Singapore",
        "country": "SG",
        "metric": "CPI-All Items inflation (SPF median forecast)",
        "source": "MAS Survey of Professional Forecasters",
        "source_url": pdf_url,
        "source_date": pub_date,
        "projections": projections,
    }


def load_current_forecasts():
    """Load current cb_forecasts.json for comparison."""
    path = "docs/data/cb_forecasts.json"
    if os.path.exists(path):
        with open(path, 'r') as f:
            return json.load(f)
    return {"forecasts": []}


def compare_forecasts(current, new):
    """Compare current and new forecasts, return changes.

    `current` is the committed cb_forecasts.json with shape
        {"forecasts": {"US": {"projections": {"2026": 2.7, ...}, ...}, ...}}
    `new` is a list of scraper results with shape
        [{"country": "US", "bank": "Federal Reserve",
          "projections": [{"year": "2026", "value": 2.7}, ...]}, ...]
    """
    changes = []
    current_by_country = current.get("forecasts", {}) or {}

    for new_forecast in new:
        country = new_forecast.get("country")
        bank = new_forecast.get("bank", country)
        current_entry = current_by_country.get(country, {}) if isinstance(current_by_country, dict) else {}
        old_proj = current_entry.get("projections", {}) if isinstance(current_entry, dict) else {}
        new_proj = {p["year"]: p["value"] for p in new_forecast.get("projections", [])}

        if not old_proj:
            changes.append({"bank": bank, "country": country, "year": "all",
                            "old": None, "new": new_proj})
            continue

        for year, value in new_proj.items():
            old_value = old_proj.get(year)
            if old_value is None:
                changes.append({"bank": bank, "country": country, "year": year,
                                "old": None, "new": value})
            elif abs(float(old_value) - float(value)) > 0.01:
                changes.append({"bank": bank, "country": country, "year": year,
                                "old": old_value, "new": value})

    return changes


COUNTRY_SCRAPERS = {
    "US": scrape_fed,
    "JP": scrape_boj,
    "EA": scrape_ecb,
    "UK": scrape_boe,
    "AU": scrape_rba,
    "CA": scrape_boc,
    "NZ": scrape_rbnz,
    "ZA": scrape_sarb,
    "SG": scrape_mas,
}

MERGE_THRESHOLD_PP = 1.0  # any year-over-year change larger than this blocks auto-merge


def _normalise_publication_date(source_date: str) -> str:
    """Render a scraper-provided source_date (YYYY-MM-DD) as 'Month YYYY' for the UI.

    All scrapers now emit `source_date` in canonical YYYY-MM-DD form (see #25).
    The dashboard renders this string verbatim ([docs/index.html:347](docs/index.html)),
    so we normalise here to the long-form 'Month YYYY' style used by the
    curated entries.

    Falls back to the raw string for safety — e.g. if a future scraper emits
    a different shape, the workflow still completes and the resulting value
    surfaces in the next email + git diff for human review (CLAUDE.md #5:
    don't silence the alarm).
    """
    s = (source_date or "").strip()
    if not s:
        return s
    try:
        return datetime.strptime(s, "%Y-%m-%d").strftime("%B %Y")
    except ValueError:
        return s


def merge_into_main(new_forecasts, dry_run=False):
    """Merge scraped forecasts directly into cb_forecasts.json.

    Preserves all curated fields (flag, note, key_quote, policy_rate, etc.);
    only rewrites projections, source_url, and publication_date. When the
    publication changes, stamps ``commentary_date`` with the old one so the
    dashboard can say the curated text is from an earlier report. Re-curating
    the text means updating or deleting ``commentary_date`` by hand.

    Anomaly gate: if any year's delta exceeds MERGE_THRESHOLD_PP, that country
    is SKIPPED (not merged) and reported so a human can verify.

    Returns (merged_countries: list, blocked: list[{country, reason, ...}]).
    """
    path = "docs/data/cb_forecasts.json"
    if not os.path.exists(path):
        return [], [{"reason": "cb_forecasts.json missing"}]

    with open(path, 'r') as f:
        data = json.load(f)

    country_data = data.get("forecasts", {})
    merged = []
    blocked = []

    for fc in new_forecasts:
        country = fc.get("country")
        if not country or country not in country_data:
            blocked.append({"country": country, "reason": "country_not_in_forecasts"})
            continue

        entry = country_data[country]
        old_proj = entry.get("projections", {}) or {}
        new_proj = {p["year"]: p["value"] for p in fc.get("projections", [])}

        # Anomaly gate: largest absolute delta on any matching year
        max_delta = 0.0
        for year, value in new_proj.items():
            old_value = old_proj.get(year)
            if old_value is not None:
                max_delta = max(max_delta, abs(float(old_value) - float(value)))

        if max_delta > MERGE_THRESHOLD_PP:
            blocked.append({
                "country": country,
                "reason": f"step {max_delta:.2f}pp exceeds {MERGE_THRESHOLD_PP}pp",
                "old": old_proj,
                "new": new_proj,
            })
            continue

        # Apply merge — rewrite projections and source metadata only
        entry["projections"] = new_proj
        if fc.get("source_url"):
            entry["source_url"] = fc["source_url"]
        if fc.get("source_date"):
            new_pub = _normalise_publication_date(fc["source_date"])
            old_pub = entry.get("publication_date")
            # The curated key_quote / note describe the report they were written
            # from. When a newer report's numbers replace the projections, that
            # text no longer matches them (e.g. ZA's May quote "4.4% in 2026"
            # beside November's 4.3). We can't write new commentary (CLAUDE.md
            # #1), so pin the text to the report it came from and let the
            # front end label it (CLAUDE.md #4). Set once: a later merge must
            # not move the stamp forward over text nobody has re-curated.
            if (old_pub and old_pub != new_pub and "commentary_date" not in entry
                    and (entry.get("key_quote") or entry.get("note"))):
                entry["commentary_date"] = old_pub
            entry["publication_date"] = new_pub
        # Scenario-based sources (BoE, #10) carry a cross-scenario range and the
        # full per-scenario paths. Persist them and flip the row to "enabled"
        # (clear the disabled scraper_status), since the scraper now produces it.
        if fc.get("scenarios"):
            entry["scenarios"] = fc["scenarios"]
            new_type = fc.get("metric", entry.get("forecast_type"))
            if new_type != entry.get("forecast_type"):
                # The 1pp gate just compared figures on two different bases
                # (e.g. April's Q2 scenario midpoints vs November's Q4 central
                # projection), so say so in the run log for the human review.
                print(f"  ℹ️  {country}: forecast basis changed: "
                      f"{entry.get('forecast_type')!r} → {new_type!r}")
            entry["forecast_type"] = new_type
            # A range is shown in place of the point projection, so it must
            # go when the source is back to a central projection, or the
            # page would keep showing April's band over November's numbers.
            if fc.get("projection_range"):
                entry["projection_range"] = fc["projection_range"]
            else:
                entry.pop("projection_range", None)
            if fc.get("central_scenario"):
                entry["central_scenario"] = fc["central_scenario"]
            else:
                entry.pop("central_scenario", None)
            for k in ("scraper_status", "scraper_status_issue", "scraper_status_reason"):
                entry.pop(k, None)
        merged.append({
            "country": country,
            "bank": fc.get("bank"),
            "projections": new_proj,
            "source_url": fc.get("source_url"),
        })

    if merged:
        data.setdefault("metadata", {})["last_updated"] = datetime.now().strftime("%B %Y")
        if not dry_run:
            with open(path, 'w') as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
                f.write('\n')

    return merged, blocked


def parse_args():
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description="Auto-scrape central bank inflation forecasts."
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Force scrape even if a recent draft already exists",
    )
    parser.add_argument(
        "--country",
        type=str,
        default=None,
        help="Scrape only the specified country code (e.g. UK, EA, AU)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        dest="dry_run",
        help="Run scrapers but do not write output files",
    )
    parser.add_argument(
        "--merge",
        action="store_true",
        help=("Auto-merge scraped projections directly into cb_forecasts.json. "
              "Changes larger than %.1fpp/year are blocked and written to the "
              "draft review path instead." % MERGE_THRESHOLD_PP),
    )
    return parser.parse_args()


def draft_age_hours(draft_path: str, now: Optional[datetime] = None) -> Optional[float]:
    """Hours since the draft at draft_path was generated, or None if unknown.

    Read from the draft's own _metadata.generated stamp, not the file's mtime:
    actions/checkout sets every file's mtime to the checkout time, so on a
    runner a committed draft always looked 0.0h old and every scheduled run
    exited before scraping (stuck since the 2026-10-29 draft, #127).

    Stamps written before this change are naive local time; they're read as
    UTC, which is what the runners use. A draft that is missing, unreadable,
    or stamped in the future (clock skew, another time zone) returns None and
    doesn't hold up a scrape.
    """
    if not os.path.exists(draft_path):
        return None
    try:
        with open(draft_path, encoding="utf-8") as fh:
            generated = json.load(fh).get("_metadata", {}).get("generated")
        stamp = datetime.fromisoformat(generated)
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        age = (now - stamp).total_seconds() / 3600
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    return age if age >= 0 else None


def build_changes_md(new_forecasts, changes, merged, blocked, merge):
    """Changes summary for the workflow's email step.

    It runs after merge_into_main() has rewritten cb_forecasts.json but before
    the workflow commits it, so a crash here throws away every country's
    update for the run. Optional fields are read with .get(): a scraper that
    leaves out its "source" label once did exactly that, from 2026-11-30.
    """
    blocked_countries = {b.get("country") for b in blocked}
    changed_countries = {c["country"] for c in changes} | blocked_countries

    md = "# Central Bank Forecast Changes\n\n"
    md += f"**Generated:** {datetime.now().strftime('%Y-%m-%d %H:%M UTC')}\n\n"
    if merge:
        if merged:
            non_block_merged = [m for m in merged if m["country"] not in blocked_countries]
            md += f"**Auto-merged ({len(non_block_merged)}):** "
            md += ", ".join(f"{m['country']}" for m in non_block_merged) + "\n\n"
        if blocked:
            md += f"**Blocked, written to draft ({len(blocked)}):** "
            md += ", ".join(f"{b.get('country','?')} ({b.get('reason','')})" for b in blocked) + "\n\n"
        if not changed_countries:
            md += "_All scraped values match the curated forecasts — nothing to review._\n\n"
    else:
        md += "## ⚠️ Review Required\n\n"
        md += "The following values were auto-extracted and may need verification:\n\n"

    # Emit `### Bank (CC)` headers only for banks that actually changed.
    # The email step parses these to build the subject country list, so
    # listing every scraped bank would produce noisy "updated — US, JP,
    # BR, EA, AU, CA" subjects every run.
    for forecast in new_forecasts:
        country = forecast["country"]
        if merge and country not in changed_countries:
            continue
        md += f"### {forecast['bank']} ({country})\n"
        source = forecast.get('source') or forecast.get('bank') or 'source'
        md += f"- **Source:** [{source}]({forecast.get('source_url', '#')})\n"
        md += f"- **Metric:** {forecast.get('metric', 'not given')}\n"
        if forecast.get('source_date'):
            md += f"- **Publication:** {forecast['source_date']}\n"
        md += "- **Projections:**\n"
        for p in forecast["projections"]:
            md += f"  - {p['year']}: **{p['value']}%**\n"
        md += "\n"

    # "Changes Detected" section: only value-changes between old and new.
    # Brand-new years/banks are already itemised under each bank's
    # projections list above, so duplicating them here as "New bank added"
    # is noisy and misleading (compare_forecasts emits old=None for both
    # "country never seen before" and "year never seen before").
    value_changes = [c for c in changes if c["old"] is not None]
    new_banks = [c for c in changes if c["old"] is None and c["year"] == "all"]
    if value_changes or new_banks:
        md += "## Changes Detected\n\n"
        for change in new_banks:
            md += f"- **{change['bank']}**: new bank added to dataset\n"
        for change in value_changes:
            md += f"- **{change['bank']}** {change['year']}: {change['old']}% → {change['new']}%\n"
    elif merge and not blocked:
        md += "## No Changes Detected\n\n"
        md += "Extracted values match the curated forecasts.\n"

    return md


def main():
    args = parse_args()

    print("🔄 Auto-scraping Central Bank Forecasts...")
    print(f"   Date: {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    if args.dry_run:
        print("   Mode: DRY RUN (no files will be written)")
    if args.country:
        print(f"   Country filter: {args.country}")
    if args.force:
        print("   Force: enabled")
    print()

    # Check for existing draft unless --force
    draft_path = "docs/data/cb_forecasts_draft.json"
    if not args.force:
        age_hours = draft_age_hours(draft_path)
        if age_hours is not None and age_hours < 12:
            print(f"⚠️  Recent draft exists ({age_hours:.1f}h old). Use --force to re-scrape.")
            # Say so in the Actions UI: a silent green skip hid #127 for a month.
            print(f"::warning::Skipped scraping: a draft from {age_hours:.1f}h ago is "
                  f"awaiting review (use force to re-scrape)")
            return

    # Select scrapers
    if args.country:
        code = args.country.upper()
        if code not in COUNTRY_SCRAPERS:
            print(f"❌ Unknown country code: {code}")
            print(f"   Available: {', '.join(COUNTRY_SCRAPERS.keys())}")
            return
        scrapers = [COUNTRY_SCRAPERS[code]]
    else:
        scrapers = list(COUNTRY_SCRAPERS.values())

    new_forecasts = []
    for scraper in scrapers:
        try:
            result = scraper()
            if result and result.get("projections"):
                print(f"  ✅ {result['bank']}: {len(result['projections'])} projections found")
                for p in result["projections"]:
                    print(f"      {p['year']}: {p['value']}%")
                new_forecasts.append(result)
            else:
                print(f"  ⚠️  {scraper.__name__}: No projections extracted")
        except Exception as e:
            print(f"  ❌ {scraper.__name__}: Error - {e}")
    
    if not new_forecasts:
        print("\n❌ No forecasts extracted. Check scraper patterns.")
        return
    
    # Load current forecasts and compare
    current = load_current_forecasts()
    changes = compare_forecasts(current, new_forecasts)
    
    # Create draft JSON
    draft = {
        "_metadata": {
            # UTC with offset, so the age guard reads it right on any machine.
            "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "status": "DRAFT - REVIEW REQUIRED",
            "note": "Auto-extracted values may be incorrect. Verify against source URLs."
        },
        "forecasts": new_forecasts
    }
    
    # Auto-merge path — rewrites cb_forecasts.json directly with anomaly gate
    merged = []
    blocked = []
    if args.merge:
        merged, blocked = merge_into_main(new_forecasts, dry_run=args.dry_run)
        if merged:
            print(f"\n✅ Auto-merged {len(merged)} countr{'y' if len(merged)==1 else 'ies'} into cb_forecasts.json:")
            for m in merged:
                print(f"   - {m['country']} ({m['bank']}): {m['projections']}")
        if blocked:
            print(f"\n⚠️  {len(blocked)} block(s) written to draft for review:")
            for b in blocked:
                print(f"   - {b.get('country','?')}: {b.get('reason')}")

    # Build the summary before the dry-run exit too, so a dry run fails the
    # same way a live run would (the missing BoE "source" passed every dry run).
    md = build_changes_md(new_forecasts, changes, merged, blocked, args.merge)

    if args.dry_run:
        if args.merge:
            print("\n🏁 Dry run — no writes.")
        else:
            print("\n🏁 Dry run complete. No files written.")
            print(f"   Forecasts extracted: {len(new_forecasts)}")
            print(f"   Changes detected: {len(changes)}")
        return

    os.makedirs("docs/data", exist_ok=True)

    # Always write the changes-summary markdown after a non-dry run. The
    # downstream email-notification step in .github/workflows/auto-scrape-cb-
    # forecasts.yml reads this file to populate the email subject (country
    # codes) and body (per-country diffs). When --merge succeeded with zero
    # blocks (the common happy path), skipping this write left the email
    # showing the "(no cb_forecasts_changes.md on disk)" footer with no
    # detail at all — observed live in the 2026-05-12 run.
    with open("docs/data/cb_forecasts_changes.md", 'w') as f:
        f.write(md)
    print("\n📄 Changes summary saved to docs/data/cb_forecasts_changes.md")

    # Draft JSON: emit when running without --merge (full draft is the
    # whole point of that mode) or when --merge produced blocks for review.
    # When --merge is used, also annotate which countries were blocked so
    # the dashboard can render only those as "pending review" (#32).
    if (not args.merge) or blocked:
        if args.merge:
            draft["_metadata"]["blocked_countries"] = [
                {"country": b.get("country"), "reason": b.get("reason")}
                for b in blocked
            ]
        with open("docs/data/cb_forecasts_draft.json", 'w') as f:
            json.dump(draft, f, indent=2)
        print("📄 Draft saved to docs/data/cb_forecasts_draft.json")

    print("\n✅ Done! Review the draft and changes before merging.")


if __name__ == "__main__":
    main()
