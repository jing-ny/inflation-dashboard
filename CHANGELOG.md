# Changelog

All notable changes to the Inflation Dashboard project are documented here.

---

## [Unreleased]

### Removed
- **Public newsletter paused (#147).** The Substack had no subscribers and the project moved to a
  separate rebuild. `newsletter-draft.yml` no longer runs on the 1st of the month or on a push to
  `docs/data/historical_cpi.json`; manual dispatch still works and defaults to a dry run, and
  `scripts/generate_newsletter.py` is unchanged, so restarting means restoring the two triggers.
  The dashboard footer no longer shows the Substack signup box or the Newsletter link. Data
  updates, the CB auto-scrape, the weekly alert and past drafts in `docs/drafts/` are unchanged.

### Changed
- **Claude may merge a PR when the maintainer asks for that merge (#137).** CLAUDE.md #6 still requires an issue and a PR for every change and still bars direct commits and dispatched writes to `main`. Claude can now press Merge only when the maintainer's own message asks for that PR and nothing has been pushed since (other than a clean merge from `main`, or one that only keeps both sides in `CHANGELOG.md`), every check has passed with no conflicts, the PR isn't a draft, the rule 7 review is posted and dispositioned, and the PR touches neither `CLAUDE.md` nor `.github/`, nor any `git`/`gh`/token use in a workflow script. Squash merge only, never auto-merge or an admin bypass.

### Fixed
- **Newsletter prompt leaves out central bank commentary older than the forecast (#145).** The
  2026-12-17 draft called SARB's May path "its November projection", put Singapore's 1.9% "at the
  top" of a September-note band, and compared US CPI with the Fed's PCE projection. All of these
  figures were in the prompt, so the verifier passed them. `build_prompt()` now uses
  `cb_entry_summary()`: when an entry has `commentary_date` (#129), its `note` and `policy_rate`
  stay out and a `commentary_omitted` marker says from when; a kept rate carries its
  `last_change`. Every entry now carries its `metric` and `headline_comparable`, and
  `forecast_gaps()` no longer offers a CPI-vs-CB or CB-vs-IMF gap when the metric is PCE, trimmed
  mean or core, so "Australia's 4.9% is 1.6pp above the RBA's trimmed mean" is flagged. A note
  with no `commentary_date` still goes in as current: the EA note ("1.9%→2.6%" beside a 3.0
  projection) predates #129 and needs a hand-set date or a refresh. 25 new offline checks in
  `scripts/test_newsletter_verify.py`.
- **CB forecast auto-scrape saves its updates again.** Since #133 the BoE scraper's result had no `source` label, so every Auto-Scrape CB Forecasts run from 2026-11-30 crashed with `KeyError: 'source'` while writing `cb_forecasts_changes.md`. That came after `cb_forecasts.json` was updated in the runner but before the commit step, so nothing was saved: the November 2026 MPR and the Fed's December 9 projections never reached `main`. The BoE result now carries `source`; the summary is built in `build_changes_md()`, reads `source` and `metric` with `.get()`, and is built before the dry-run exit so a dry run fails the same way a live run would. `scripts/test_cb_changes_md.py` (19 checks, offline) covers a missing label, checks every scraper's result has a `source`, and runs `main() --merge` with stubbed scrapers end to end.
- **Newsletter verifier accepts a country's gap to its own forecast.** The 2026-12-01 scheduled
  draft was rejected and nothing was committed: it said Australia's 4.9% was a "1.6pp overshoot"
  of the RBA's 3.3% projection, a gap computed from two numbers in the prompt, but the pp check
  only knew period-over-period deltas. `forecast_gaps()` now also allows, per country, latest CPI
  vs its own CB 2026 projection, vs the IMF 2026 forecast, and CB vs IMF (#141). A gap counts
  only in a sentence that names that country or its central bank ("IMF" ties to no one), so
  another country's sentence can't borrow it and the 2026-08-23 kind of invented delta is still
  caught. Nine new checks in `scripts/test_newsletter_verify.py`, including two countries.
- **Japan reads the 2025-base CPI, the Statistics Bureau's headline since August 2026.** The
  fetcher was pinned to the 2020-base e-Stat table (0003427113), which still updates but no longer
  matches the published headline: October 2026 is 2.4% there and 2.3% on the 2025 base
  (September 2.2% vs 2.1%). JP now reads table 0004052037 and rebuilds its history on a
  successful e-Stat fetch, since a base change revises the whole series (#140). After a rebuild,
  `latest`/`previous` follow the rebuilt points (whole point, provenance included), both when the
  period is unchanged and when the same run brings a new month, so October can't stay on the old
  base as `previous`. This applies to every `history_replace` source whose headline is in its
  history, so NZ's headline now follows OECD revisions too; AU's monthly headline isn't in its
  quarterly history and is untouched. Every rebuilt point still passes the revision gate
  (CLAUDE.md #5). `scripts/test_history_replace_headline.py` (13 checks, offline).
- **US says why it stays on September 2026 (#132).** BLS has no October 2025 CPI, so it published
  no 12-month change for October 2026 and `calculate_yoy_from_index()` dropped the month; the row
  just looked late. `index_months_without_yoy()` now records each newer month that has an index but
  no year-ago index as `yoy_unavailable` on the series, and the overview table and country page show
  "Oct 2026: no annual rate" beside the latest date. No value is filled in (CLAUDE.md #1); the note
  is replaced on every successful fetch, so it clears once November gets a rate.
  `scripts/test_yoy_gap.py` (14 checks, offline). Each note carries the `source`, `source_url` and `fetch_date` that showed the gap (CLAUDE.md #3).
- **IMF edition link and context note follow the data's WEO edition (#135).** The curated
  `publication_url` and `note` in `imf_forecasts.json` were still April 2026's while the data had
  rolled to October 2026, so the Outlook legend linked April's page under an "October 2026" label
  and CN's IMF-sourced Outlook row inherited April's page as its `source_url` (CLAUDE.md #3).
  `fetch_imf_forecasts.py` now keeps the edition page only while its `/weo/issues/YYYY/MM/` edition
  matches the data, otherwise links the DataMapper; the note is kept with a `note_edition`, and the
  Outlook shows "Context (from the April 2026 WEO)" once they differ. `note_sha` ties that edition
  to the note text, so re-curating the note and the page clears the label without touching
  `note_edition`. The newsletter prompt gets `note_edition` too. `scripts/test_imf_edition.py`
  (15 checks, offline).
- **BoE forecast scraper reads the November 2026 MPR (#131).** The parser only knew April 2026's
  "Summary of scenarios" (Scenario A/B/C), so November's Table 3.B, which is back to a central
  projection with an adverse-inflation and a weaker-demand scenario, parsed 0 paths and UK stayed
  on April's range. `_parse_boe_table_3b()` reads both layouts and strips the previous Report's
  values printed in parentheses. With a central projection, UK's forecast is that path (Q4
  four-quarter CPI: 2026 3.8, 2027 4.0, 2028 2.0, 2029 1.8) and the scenarios stay on the country
  page for context; the April range is dropped on merge so the pages show the point values.
  If the table shows a central projection but its CPI row can't be read, nothing is merged rather
  than falling back to a range over the scenarios alone. The merge logs a change of forecast basis
  (here Q2 scenario midpoints → Q4 central projection), since the 1pp gate compared the two.
  `scripts/test_boe_table_3b.py` (22 checks, offline) uses the November table text itself.
- **SARB forecast scraper runs again (#129).** `_discover_sarb_forecast_pdf()` built its URL from
  `SARB_DAM_BASE`, which no longer existed, so `scrape_sarb()` raised `NameError` on every run and
  ZA's curated forecast stayed on the May 2026 report. The constant is restored with the path the
  curated ZA `source_url` already uses. A dry run found the November 2026 report and parsed
  2026 4.3, 2027 4.0, 2028 3.2, 2029 3.0, all inside the 1pp gate.
- **Curated central-bank commentary is labelled when it is older than the numbers (#129).**
  `merge_into_main` replaces a row's projections with the scraped report but keeps the hand-written
  `key_quote` and `note`, so ZA would have shown May's "4.4% in 2026" beside November's 4.3. When
  the publication changes, the merge now stamps `commentary_date` with the report the text came
  from, and the outlook table and country pages show "(from the May 2026 report)" after it. The
  stamp is set once; re-curating the text means updating or removing `commentary_date`.
  `scripts/test_cb_commentary_date.py` covers it, offline.
- **CB forecast auto-scrape runs again; it had scraped nothing since 2026-10-29 (#127).** The
  "recent draft" guard measured the draft's age from its mtime, which `actions/checkout` sets to
  the checkout time, so the committed draft always looked 0.0h old and every scheduled run exited
  before scraping, while still showing as a success. The age now comes from the draft's own
  `_metadata.generated` stamp (`draft_age_hours()`). `scripts/test_cb_draft_age.py` covers it,
  offline.
- **The prior-year anomaly check no longer blocks real data from structured APIs (#125).** The
  2026-11-23 run fetched UK 2026-10 = 3.6% from ONS. That matched Oct 2025 exactly, so the run
  exited 2 and committed nothing (UK, ZA, JP and SG updates lost), and every later run would have
  done the same. ONS's release confirms 3.6%. The exact prior-year match exists for the BR/MX
  press-release miscapture, so it is now skipped only for structured, period-keyed APIs
  (`STRUCTURED_APIS`: BLS, ECB, ONS, StatCan, ABS, OECD, e-Stat, SingStat) and the FRED fallback.
  Text-parsed rows (Stats SA, NBS), EA's provisional Eurostat flash, and any fetcher not on the
  list keep it. The step check still runs on every source, and no threshold changed.
  `scripts/test_anomaly_scope.py` covers it, offline.
- **NZ CPI moves to OECD SDMX; the series was stuck at 2026-Q1 (#123).** FRED's `NZLCPIALLQINMEI`
  relay stopped updating, so NZ sat 270 days old — the only red series on the freshness gate —
  while Stats NZ had already published 2026-Q2 (4.1%) and Q3 (3.7%). NZ now reads OECD's SDMX
  endpoint quarterly (`NZL.Q.N.CPI.PA._T.N.GY`), the same keyless endpoint KR already reads
  monthly from GitHub runners. `fetch_oecd_cpi_series()` takes a `freq` (`M` default, `Q`) and
  keeps only rows of that shape. A successful OECD fetch rebuilds NZ's history wholesale (as AU
  does from ABS), which scrubs the month-shaped duplicates (`2024-01`, `2024-04`, …) that had
  leaked into a quarterly series and fills the 2025-Q2/Q3 gaps. FRED stays as NZ's fallback and
  never triggers a rebuild. Source label and per-record provenance now say OECD (CLAUDE.md #3).
- **A rebuilt history no longer skips the anomaly gate for new periods.** The `history_replace`
  path (AU, now NZ) stamped every point without calling `detect_anomalies`, so a new quarter that
  arrived through it was never checked. Periods newer than the stored history now go through the
  gate like any appended point (CLAUDE.md #5); the backfilled archive still doesn't.
- **A rebuild can no longer shrink or silently rewrite a history.** The rebuild only runs when the
  response covers what we hold (same start or earlier, same end or later, at least as many points);
  a partial reply falls back to appending. A stored period the source now reports more than 1pp
  differently is logged as a revision anomaly, and the new-period cutoff is taken from stored
  points of the same date shape. `monitor_updates.py` no longer appends FRED's `YYYY-MM` point to
  a `YYYY-Qn` record, the source of NZ's month-shaped duplicates. `scripts/test_oecd_nz.py`
  covers all of the above, offline.
- **Newsletter compares reference periods, not weekly snapshots, and drafts are verified before
  they land (#117).** `generate_newsletter.py` used `compare_snapshots()`, which diffs the current
  weekly snapshot against the previous one — right for a weekly alert, wrong for a monthly piece,
  because the comparison window became whatever the last snapshot happened to be. It shipped two
  wrong drafts: 2026-08-22 called China "unchanged" while it was moving 1.0 → 0.5 (the largest
  change in the data, caught by the 08-17 snapshot already carrying 0.5), and 2026-08-23 led with
  Korea "up 0.59pp, the one real move" when that delta was the #58 source migration backfilling
  30 months — July was actually *down* 0.37pp from June. A data repair read as an inflation move.
  `compare_periods()` now reads each country's `latest` and `previous` (adjacent reference periods
  the fetchers maintain) so the window is immune to fetch timing and to backfills. `compare_snapshots`
  is untouched; the weekly alert keeps its own semantics.
- **A draft that misstates the data no longer gets written or emailed (#117).** `verify_draft()`
  runs two mechanical checks before anything is committed: every `%` figure must trace to a number
  in the prompt, and every `pp` delta must be either a computed period-over-period change or a
  figure from the source (the IMF note quotes its own revisions in pp). Plus a narrowly scoped
  check for "unchanged" asserted right after the headline figure of a country that moved. On
  failure the run exits non-zero and prints the rejected text, so the existing failure alert fires
  and nothing lands. `scripts/test_newsletter_verify.py` pins both historical failures as
  regressions and runs in the workflow before the API call.
- **Prompt no longer feeds the model escaped unicode.** `build_prompt` used `json.dumps` at its
  default `ensure_ascii=True`, so a source note reading `3.1–3.6%` reached the model as
  `3.1\u20133.6%`. It also broke figure extraction, which read `20133.6` as one number and
  flagged a correctly-sourced BoE scenario figure as invented.

### Added
- **Freshness gate fails the build on red-tier stale series (#116, CLAUDE.md #4/#5).**
  `scripts/check_freshness.py` reads the committed dataset and exits non-zero if any published
  country is past its cadence's red threshold. `monitor_updates.py` already detected this and
  emailed about it, but it exits 0 for `STALE_DATA` and its workflow step carries
  `continue-on-error: true`, so KR (172 days) and IN (141 days) produced green runs for months.
  The gate is offline and runs last in `update-data.yml` and `monitor-updates.yml` — after the
  commit and the notification — so a good refresh still lands before the run goes red.
  Thresholds are imported from `monitor_updates`, not re-declared, so the gate, the email
  monitor, and `docs/freshness.js` cannot drift apart.

### Changed
- **South Korea sourced from OECD SDMX instead of FRED (#58).** Both FRED relays were dead —
  `KORCPALTT01IXNBM` (COICOP 2018) stops at 2023-10 and `KORCPIALLMINMEI` (COICOP 1999) at
  2023-11 — freezing KR for ~2.5 years behind two curated points. OECD's own SDMX endpoint
  (`KOR.M.N.CPI.PA._T.N.GY`) is keyless and current: KR moves 2026-03 → **2026-07** and the
  26-month hole from 2024-01 to 2026-01 is backfilled (97 → 127 points, no gaps). It reproduces
  the national headline — OECD's 2026-04 of 2.57% matches the 2.6% KOSTAT published — but it is
  still a relay, so the KOSIS-API half of #58 stays open. The row is labelled `OECD`, not
  `KOSTAT`, so provenance names where the number actually came from (CLAUDE.md #3).

- **Record-level provenance on history points (#83, CLAUDE.md #3).** Every CPI point appended
  by `fetch_historical_cpi.py` (and by `monitor_updates.py`'s FRED path) now carries `source`,
  `source_url`, and `fetch_date` (with FRED fallbacks labeled as FRED, not the national agency). Histories are mixed-source after the #50–#57 migrations, so per-country
  provenance no longer identified which source produced an individual point. Pre-existing
  points are left untouched — no fabricated provenance.

### Removed
- **India dropped from the dashboard until a runner-reachable source lands (#118, CLAUDE.md #4).**
  Both paths are dead: `mospi.gov.in` fails the TLS handshake from GitHub's Azure runners on
  every candidate URL (it verifies cleanly from a consumer connection — the IBGE/Brazil failure
  mode from #54, not a certificate problem), and the FRED fallback `INDCPIALLMINMEI` stops at
  2025-02. With both down the fetcher preserved the stored value and exited clean, publishing a
  four-month-old number. Removed following the VE precedent (d4f1d9b); 12 → 11 economies.
  `fetch_mospi_cpi_series()` is left in place and unwired so restoring India is re-adding the
  `COUNTRIES` entry, not rewriting the scraper.
- **Manual CPI/forecast entry tools deleted (#84, CLAUDE.md #1).** `update_cpi.py`,
  `batch_update_cpi.py`, `update.sh`, `CPI_UPDATE_GUIDE.md`, and the dormant manual-supplement
  path (`scripts/patch_cpi_supplements.py` + `docs/data/cpi_supplements.json`, unreferenced by
  any workflow, data frozen at 2026-01) are gone. They predate the
  automation-first principle and provided exactly the hand-edit fallback it rules out (including
  an `--confirm-anomaly` override of the step gate). CPI ingestion is fully automated via
  `scripts/fetch_historical_cpi.py` + `update-data.yml`; when a source breaks, the value stays
  visibly stale (freshness pills, Release Calendar) until the fetcher is fixed.

### Added
- **Australia CPI now pulled from the ABS Data API (#50).** New `fetch_abs_cpi_series()`
  reads the monthly CPI indicator (All groups, Australia, "Percentage change from previous
  year") from the keyless ABS SDMX Data API (`data.api.abs.gov.au`, dataflow `ABS,CPI,2.0.0`),
  routed via `api: "ABS"` with the OECD quarterly FRED series kept as fallback. This takes AU
  off FRED's lagging quarterly relay (and off a standing manual supplement, per CLAUDE.md #1):
  validated live on a GitHub runner, advancing AU from a Feb supplement to **2026-04 = 4.2%**.
  Also adds `country`/`dry_run` `workflow_dispatch` inputs to `update-data.yml` so a single
  country can be validated without committing.


### Changed
- **CPI freshness thresholds now track each series' publication cadence.** The Current
  Inflation pills are aged from the data point's *reference month*, so the old monthly
  45d/90d limits flagged even the latest-available release as stale and showed quarterly
  series (NZ) red while current. Monthly is now 75d/120d and quarterly (auto-detected from
  `YYYY-Qn`) 135d/225d. Net effect as of 2026-06: current prints (US/EA/UK/CA, and NZ's
  quarterly Q1) read green, a-release-behind prints (BR/MX/CN/IN/KR) amber, and the
  genuinely-lagging ones (AU/JP/SG/ZA at Feb, sourced via FRED's slower OECD relay) stay
  red — preserving CLAUDE.md #4 while removing the false positives.

### Fixed
- **Misleading "stale" freshness signal on CN & VE (#43, #44):** the China and Venezuela
  Outlook rows are IMF-sourced (PBoC/BCV publish no standardized inflation forecast), but
  their `publication_date` was a frozen manual string that aged red — implying a broken
  scraper where none exists. These rows now carry `scraper_status: "imf_sourced"` and are
  auto-synced from `imf_forecasts.json` on every IMF refresh (April/October cadence), with
  full provenance (`source_url`, `source_date`) on the record. The Outlook table renders a
  distinct neutral "IMF WEO {edition}" badge instead of a red pill — and still ages to red
  if the IMF pipeline itself stalls. VE's curated 2026 figure (80%) was corrected to the
  current WEO value (387.4%) as a side effect of the sync.

### Added
- **SARB MPC forecast-report scraper (#12):** new `scrape_sarb()` discovers the latest
  meeting's `forecast.pdf` (predictable `/content/dam/sarb/.../<year>/<month>/forecast.pdf` —
  the AEM listing exposes no static links) by walking back over SARB's bi-monthly meeting
  calendar, then reads the "Summary of selected QPM forecast results" table: it aligns the
  `1. Headline CPI` row to the period header and takes the bare-year (annual) columns,
  handling SA decimal commas. Anchored on the headline row + year columns — never prose,
  the food/fuel/core rows, or the parenthesised previous-forecast row (CLAUDE.md #2).
  Validated against live SARB (May 2026 QPM: 2026 4.4%, 2027 3.7%, 2028 3.0%); the large
  Jan→May revision was correctly flagged by the 1pp anomaly gate and applied under review.
- **BoE Monetary Policy Report scraper (#10):** new `scrape_boe()` discovers the latest MPR
  PDF and extracts headline **CPI inflation** from `Table 3.B: Summary of scenarios`. The
  April 2026 MPR replaced the single modal projection with a scenario framework (A/B/C), so
  the scraper captures every scenario's CPI path and the dashboard shows the **cross-scenario
  range** (e.g. 2026: 3.1–3.6%) rather than picking one — anchored on the scenario table, never
  regex-over-prose (the failure mode that blocked #10). `merge_into_main` persists `scenarios`
  + `projection_range` and flips the UK row to enabled; the Outlook table and country page
  render the range, and the country page lists all three scenario paths. Validated against
  live BoE via the auto-scrape workflow (the large Feb-modal→April-scenario change was
  correctly flagged by the 1pp anomaly gate and applied under review).
- **MAS Survey of Professional Forecasters scraper (#42):** new `scrape_mas()` in
  `auto_scrape_cb_forecasts.py` discovers the latest quarterly SPF write-up PDF and
  extracts the headline **CPI-All Items median** from the explicitly-labelled annual
  "Median Mean Min Max" table (via `pdfplumber`), anchoring on that table rather than
  regex-grepping prose. SG is now in `COUNTRY_SCRAPERS`; `pdfplumber` added to the
  workflow deps. MAS's WAF rejects the default UA, so a browser `BROWSER_HEADERS` is
  threaded through the fetch helpers (the other scrapers keep the honest UA). The
  current calendar year — which the write-up only presents in distribution/quarterly
  tables — is preserved by overlaying scraped year(s) onto the existing SG projections,
  so the year-ahead median auto-refreshes each quarter and the row's `publication_date`
  stops drifting amber/red between releases. Validated end-to-end against live MAS via
  the auto-scrape workflow.
- **`fetch_imf_forecasts.py` → `sync_imf_sourced_cb_forecasts()`:** keeps any row flagged
  `scraper_status: "imf_sourced"` in `cb_forecasts.json` in lockstep with the IMF WEO data,
  so IMF-backed CB rows refresh automatically rather than drifting stale (CLAUDE.md #1/#3/#4).
- **`imfSourcedPill()` freshness helper** + `.freshness-imf` style for the new badge.

---

## [1.3.0] - 2026-04-22

### Changed
- **CPI Data:** Advanced all 15 countries to March 2026 where releases were available:
  - **March 2026**: US (3.26% precise), EA 2.6% (final), CA 2.4%, CN 1.0%, IN 3.4%, KR 2.2%, BR 4.14%, MX 4.59%
  - **February 2026 backfill**: UK 3.0% (prior round missed this), AU 3.7% (monthly indicator)
  - **Q1 2026**: NZ 3.1%
  - Still pending at release: UK March, JP (releases Apr 24), SG (~Apr 23), ZA (release lag), VE (irregular)
- **IMF Forecasts:** Updated to WEO April 2026 (released Apr 14). Broad upside revisions driven by Middle East conflict oil-price shock: US +0.8pp, EA +0.7pp, UK +0.7pp, AU/NZ +1.0pp, SG +0.8pp, VE re-rated to 387.4%.

### Fixed
- **BR/MX miscapture (data-quality):** Corrected BR 2026-02 (5.06% → 3.81%) and MX 2026-02 (3.77% → 4.02%). Prior values were the same-month prior-year figures referenced in IBGE/INEGI comparison text, accidentally stored as the current-month reading. BR/MX 2026-01 similarly corrected (BR 4.56% → 4.44%, MX 3.59% → 3.79%).
- **`fetch_imf_forecasts.py`**: covered only 9 countries, used wrong Euro Area code (`EMU` returns empty; correct code is `EURO` group), and wrote to `./data/` instead of `./docs/data/`. Now covers all 15 countries with correct codes and path; preserves curated `note`, `display_order`, and `url` on refresh.
- **`update_cpi.py` emoji encoding:** `save_data` now writes `ensure_ascii=False`, preventing rebase conflicts with automated commits that use raw unicode flag emojis.

### Added
- **Anomaly detection gates (data-quality hardening):**
  - `update_cpi.py` blocks manual updates where MoM step > 1.0pp **or** the new value exactly matches the same month one year earlier (the BR/MX miscapture pattern). Override with `--confirm-anomaly`.
  - `scripts/fetch_historical_cpi.py` logs the same anomalies to `docs/data/cpi_anomalies.json` and exits 2 so CI surfaces bad pulls instead of silently merging them.

---

## [1.2.0] - 2026-03-24

### Changed
- **CPI Data:** Updated all 15 countries to Jan/Feb 2026 (UK/AU to Jan, NZ to Q4 2025)
- **CB Forecasts:** Updated 10 central banks to latest meetings (Fed Mar, ECB Mar, BoE Feb, BoC Jan, RBA Feb+Mar, RBNZ Feb, SARB Jan, BoJ Mar, RBI Feb, BOK Feb)
- **IMF Forecasts:** Updated to WEO January 2026 Update; added 6 missing countries (EA, JP, IN, KR, SG, VE)
- **Homepage:** Renamed "Central Bank Outlook" to "Inflation Outlook" with side-by-side CB vs IMF forecasts and divergence highlighting
- **Australia policy rate:** Corrected to 4.10% after two consecutive hikes (Feb + Mar 2026)
- **South Africa forecast:** Corrected 2026 projection to 3.3% (Jan 2026 QPM revision)

### Fixed
- Deduplicated `styles.css` (1279 → 604 lines; 4 redundant CSS blocks removed)
- Removed stray "test" text from `index.html`
- Fixed `send_weekly_alert.py` data path and key structure (was completely non-functional)
- Added argparse to `auto_scrape_cb_forecasts.py` (`--force`, `--country`, `--dry-run`)
- Unified FRED series between `monitor_updates.py` and `fetch_historical_cpi.py`
- Implemented `update_forecast_history()` in `monitor_updates.py` (was placeholder)
- Fixed monitor workflow commit failure (added `permissions: contents: write`)
- Re-enabled SSL verification in CB scraper (was insecurely disabled)
- Removed hardcoded 2024 fallback URLs from CB scraper (now discovers latest from index pages)
- Updated JP/KR FRED series to COICOP 2018 (JPNCPALTT01IXNBM, KORCPALTT01IXNBM)
- Rotated all API keys (FRED, Resend, Anthropic)

### Added
- IMF forecasts comparison on homepage (CB vs IMF side-by-side)
- Geopolitical context banner (Iran war / Strait of Hormuz impact on forecasts)
- Q1 2026 newsletter draft (`docs/drafts/2026-Q1-newsletter.md`)
- Brazil and Mexico (now 15 countries total)
- Newsletter automation: Claude API draft generation + GitHub Actions (`newsletter-draft.yml`)
- `update.sh` one-command update tool for CPI, CB forecasts, and IMF data
- 5 new countries in `historical_cpi.json`: Japan, India, South Korea, Singapore, Venezuela

### Removed
- Obsolete `docs/project_plan.md` (superseded by `PROJECT_PLAN.md`)
- Empty `docs/data_sources.md`
- `MAINTENANCE.md` (consolidated into `CPI_UPDATE_GUIDE.md`)

---

## [1.1.0] - 2026-02-03

### Changed
- **Data Quality Fix:** Corrected Dec 2025 CPI values for 8 countries using verified official sources
- **Architecture:** Consolidated all data to `docs/data/` (single source of truth)

### Added
- `update_cpi.py` and `batch_update_cpi.py` manual update tools
- `CPI_UPDATE_GUIDE.md` with official source URLs and release schedules

---

## [1.0.1] - 2026-01-26

### Changed
- **South Africa:** Updated inflation target from 4.5% (3-6% range) to 3.0% (2-4% range)
  - First target change in 25 years, announced November 12, 2025
  - Added Policy Updates timeline section to za.html

### Added
- **Japan (JP):** Full integration with country page, 10-year history, BoJ forecasts

---

## [1.0.0] - 2026-01-26

### Initial Release
- Dashboard tracking official CPI inflation and central bank forecasts across 9 economies
- Overview page with inflation table, Central Bank Outlook, Policy Rates grid
- Country detail pages with 10-year charts, forecast comparisons, target info
- JSON-based data architecture (`historical_cpi.json`, `cb_forecasts.json`, `imf_forecasts.json`)
- Data from FRED API, ECB API, and official central bank publications

---

## Links

- **Live Site**: https://jing-ny.github.io/inflation-dashboard/
- **Repository**: https://github.com/jing-ny/inflation-dashboard
- **Issues**: https://github.com/jing-ny/inflation-dashboard/issues
