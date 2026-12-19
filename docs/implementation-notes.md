# Implementation notes (as built)

> Detailed notes for the pipeline and dashboard as implemented. Section numbers refer to
> the original ordering in [`specification.md`](specification.md) and are kept stable so
> existing cross-references remain valid. Start with the [root README](../README.md) for
> setup and usage.

## 15. Implementation guide (as built)

### 15.1 Project layout and modules

The project lives at the repository root (no nested `worldbank-data-pipeline/` directory). The installable package is `src/worldbank_pipeline/`:

| Module | Responsibility |
|---|---|
| `cli.py`, `__main__.py` | `python -m worldbank_pipeline` CLI and command dispatch. |
| `config.py` | Pydantic/YAML configuration loading, validation and project paths. |
| `api_client.py` | Reusable `httpx.Client` with throttling, retries, backoff/jitter, `Retry-After`, content-type/JSON checks and API-level error detection. |
| `pagination.py` | Parses `[pagination_metadata, records]`, fetches every reported page, checks page/total consistency and invokes the raw-archive callback per page. |
| `request_builder.py` | Resolves indicators/entities against metadata, groups indicators by source, enforces the 60-indicator and URL-length limits, and builds the request plan. |
| `metadata_extractor.py` | Downloads all pages of sources, countries, indicators, topics, regions, income levels and lending types; builds metadata tables and snapshots. |
| `observation_extractor.py` | Executes planned requests concurrently, archives every fetched page, preserves request/source context and marks per-request success/failure. |
| `raw_storage.py` | Atomic, immutable JSON raw archive writer. |
| `data_cleaner.py` | Normalizes values, periods, identifiers and metadata joins; preserves nulls and handles duplicates by documented rules. |
| `data_validator.py` | Automated quality checks and `SUCCESS`/`PARTIAL`/`FAILED` validation classification. |
| `processed_storage.py` | Atomic Zstandard Parquet, CSV and JSON publishing plus idempotent merge/compare of observation sets. |
| `reporting.py` | Text/JSON reports and run manifests derived entirely from actual run results. |
| `dashboard_export.py` | Builds the static dashboard JSON payload from the published tables; declares the presentation units the API omits. |
| `pipeline.py` | Orchestrates metadata, planning, extraction, cleaning, validation, publishing and provenance. |
| `periods.py`, `schemas.py`, `exceptions.py`, `logging_utils.py` | Period parsing, stable table schemas/data-dictionary definitions, exception hierarchy and console/JSON-lines logging. |

`main.py` is a convenience launcher so the CLI also works without installation.

### 15.2 Install and run

Tested with Python 3.14.4; the project requires Python 3.12+.

```bash
cd economic-indicators
python3 -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"

# Optional local DuckDB inspection support (the core pipeline does not import DuckDB):
python -m pip install -e ".[inspection]"
```

`requirements.txt` also pins the runtime, development and optional inspection packages.

```bash
# Show commands and options
python -m worldbank_pipeline --help

# Refresh metadata catalogs and publish metadata tables
python -m worldbank_pipeline metadata

# Preview validated requests without downloading observations
python -m worldbank_pipeline plan

# Full run: refresh metadata, extract, clean, validate and publish
python -m worldbank_pipeline run

# Extract using the existing metadata snapshot (no metadata refresh)
python -m worldbank_pipeline extract

# Validate the latest published observations parquet
python -m worldbank_pipeline validate

# Export the static dashboard payload the web dashboard consumes
python -m worldbank_pipeline export-dashboard

# Other configuration/options (--config also works before the command)
python -m worldbank_pipeline run --config config/pilot_config.yaml
python -m worldbank_pipeline run --no-refresh-metadata

# Convenience launcher equivalent
python main.py run --config config/extraction_config.yaml
```

The default configuration is `config/extraction_config.yaml`; `config/pilot_config.yaml` is the small pilot configuration. The project root is inferred as two directories above the YAML file, so keep configuration files under `<project>/config/`. The exact YAML text used for a run is stored as `config_yaml` in the run manifest alongside its SHA-256 hash.

CLI exit codes:

| Code | Meaning |
|---|---|
| `0` | `SUCCESS`: all checks passed; `missing_observations` warnings do not change the status. |
| `2` | `PARTIAL`: some requests failed or a material validation warning/audit warning exists; successful scopes were published and failed scopes preserved prior data. |
| `1` | `FAILED`: configuration/command failure, all requests failed, or validation failure; failed validation data is not published. |

### 15.3 Configuration reference

- `api`: `base_url` (must be API v2), `response_format` (`json` only), `per_page` (1–1000), `timeout_seconds`, `max_retries` (0–10), `retry_backoff_seconds`, `max_concurrent_requests` (1–10), `request_delay_seconds`, `max_url_length` (200–8000).
- `extraction`: `countries` (World Bank entity codes; ISO2/ISO3 aliases are also resolved), `all_entities` (must be true explicitly to select every country in metadata; `countries` must then be empty), `include_aggregates`, `start_period`, `end_period` (accepts a period string or `"current"` to track the current UTC year), `requested_frequency` (not sent unless configured), `indicators`, `source_ids` (null resolves sources from indicator metadata), `include_footnotes`, `max_indicators_per_request` (1–60, default 60).
- `storage`: `raw_format` (`json`), `processed_format` (`parquet`), `export_csv`, `overwrite_raw` (false keeps existing raw files immutable for a run ID), `partition_processed_by` (must remain null; partitioning is not implemented and non-null values are rejected).
- `quality`: `fail_on_unmapped_indicator`, `fail_on_unmapped_entity`, `fail_on_unexpected_duplicates`, `warn_on_missing_values`.
- `logging`: `level` (`DEBUG`/`INFO`/`WARNING`/`ERROR`/`CRITICAL`). Logs go to console and JSON-lines `logs/pipeline.log`.

Unknown/duplicate/invalid codes and invalid period ranges are rejected during validation, or reported as warnings and excluded when their respective strict quality flags are false. Unknown indicator codes are never silently dropped.

### 15.4 Output contract and provenance

Processed datasets are atomic, unpartitioned Parquet files compressed with Zstandard. Optional CSV copies are written to `data/exports/`. Every table has documented nullable pandas dtypes in `src/worldbank_pipeline/schemas.py` and a machine-readable description in `data/processed/data_dictionary.json` (schema version `1.0.0`).

- Primary fact table: `data/processed/observations.parquet`, key `(source_id, country_code, indicator_code, period)`. Nulls remain null; zero is preserved; values are never interpolated/zero-filled. `entity_type` distinguishes `country` and `aggregate`; `country_code` is the canonical World Bank entity code (ISO3 for countries, aggregate code such as `WLD` for aggregates), and `country_iso3` is null for aggregates.
- Metadata tables: `sources.parquet`, `countries.parquet`, `indicators.parquet`, `topics.parquet`, `regions.parquet`, `classifications.parquet`, `indicator_topics.parquet`, plus `metadata_snapshot.json`.
- Data dictionary: `data/processed/data_dictionary.json` and `data/exports/data_dictionary.json`; includes API v2 identification, source/indicator/entity provenance, requested period, cleaning rules, table fields/keys and known limitations.
- Raw archive layout: `data/raw/metadata/<run_id>/<catalog>/page-NNNN.json` and `data/raw/observations/<run_id>/source-<source_id>/request-NNNN/page-NNNN.json`, with `request.json` recording the sanitized endpoint, params, URL, run/request context and timestamps. Raw JSON responses are saved as exact response bytes before transformation and are immutable unless `storage.overwrite_raw` is explicitly true.
- Manifests and reports: `data/manifests/<run_id>.json`, `data/manifests/latest.json`, `reports/extraction_report_<run_id>.txt`, `reports/extraction_report_<run_id>.json`, `logs/pipeline.log`. `latest.json` points to the most recently completed command.

### 15.5 Tests

```bash
.venv/bin/python -m pytest                 # fully mocked; live test skipped
RUN_LIVE_TESTS=1 .venv/bin/python -m pytest -m live tests/test_live_api.py
.venv/bin/python -m ruff check src tests main.py
.venv/bin/python -m ruff format --check src tests main.py

cd dashboard
npm test                                   # Vitest: number/unit formatting and axis ticks
npm run typecheck                          # TypeScript, strict
npm run smoke                              # Playwright (system Edge) against `npm run preview`
```

Default suite result: **126 passed, 1 skipped**. Mocked tests cover URL construction, source grouping, 60-indicator and URL-length splitting, pagination/empty results, retries/timeouts/429/5xx/API-level errors/malformed responses, numeric/null parsing, monthly/quarterly/annual periods, metadata joins, duplicates, aggregates, Parquet/CSV serialization, idempotent reruns, success/partial/failed pipeline reports, raw archive immutability, CLI dispatch and exit codes, plus the dashboard export (payload shape, null preservation, country order, unit metadata, determinism and the `export-dashboard` command). The optional live test passed when run with `RUN_LIVE_TESTS=1`; it performs one small Chile GDP request for 2020–2021.

### 15.6 Design decisions and deviations

- **Archived illustrative indicator:** The original specification example `EN.ATM.CO2E.PC` (`docs/specification.md`) is archived in the live API and returns API error 175 (indicator not found). The checked-in configurations use the current WDI equivalent `EN.GHG.CO2.PC.CE.AR5` instead, and this deviation is documented in the YAML comments.
- **Source context:** Multi-indicator observation responses can report `sourceid: null`; the pipeline retains the planned `source_id` with each observation and validates it against indicator metadata.
- **Raw preservation on failure:** Each fetched page is archived as soon as it is parsed. Records from a request that later fails are discarded from processing, and a partial run preserves previous published rows for failed/out-of-scope scopes. A fully successful run publishes the current configured scope and reports inserted/changed/unchanged/removed keys.
- **Observation units:** `unit` uses indicator metadata when non-empty, otherwise the response `unit`; `response_unit` retains the raw response value. Empty values remain null, never invented.
- **Safe duplicate handling:** Identical duplicate observation keys are collapsed with counts; conflicting keys fail by default or warn and keep the first row when `fail_on_unexpected_duplicates` is false.
- **Supported period forms:** `YYYY`, `YYYYQ#` and `YYYYM##`; other strings are preserved verbatim with `year=null` and flagged by validation.
- **Scheduling:** Weekly refreshes run via `.github/workflows/refresh-data.yml` (Mondays 06:00 UTC, plus manual dispatch); `partition_processed_by` is intentionally unsupported.
- **Dashboard added after extraction:** Section 12 describes the dashboard as out of scope for the extraction project. At the user's request, a read-only static dashboard (`dashboard/`, section 15.9) was added afterwards. It consumes the published JSON export only; the extraction pipeline does not import any frontend code and its outputs are unchanged.
### 15.7 Actual live run results (2026-12-15)

**Pilot run** — `python -m worldbank_pipeline run --config config/pilot_config.yaml`:

- Run ID `2026-12-15T154352Z_8c1ccfe5`, status `SUCCESS`, exit code `0`.
- Scope: 1 source (`2`), 2 entities (`CHL`, `ARG`), 2 indicators (`NY.GDP.MKTP.CD`, `SP.POP.TOTL`), period 2018–2023.
- Metadata catalogs retrieved across 36 pages: 71 sources, 296 countries/entities, 29,544 indicators (30 pages), 21 topics, 44 regions, 7 income levels and 4 lending types.
- Observation extraction: 1 request, 1 page, 24 raw records, **24 processed observations**; 0 missing, 0 duplicates, 0 unmapped, all validation checks PASS. The request succeeded after 4 transient transport retries (no data loss).
- Manifest: `data/manifests/2026-12-15T154352Z_8c1ccfe5.json`; report: `reports/extraction_report_2026-12-15T154352Z_8c1ccfe5.txt`.

**Plan run** — `python -m worldbank_pipeline plan`:

- Run ID `2026-12-15T154647Z_fdcdecf6`, status `SUCCESS`, exit code `0`.
- Planned 1 request for 1 source, 5 entities and 4 indicators with URL length 195, under the configured 2000-character limit.

**Full run** — `python -m worldbank_pipeline run` (default configuration):

- Run ID `2026-12-15T154655Z_477c59f9`, status `SUCCESS`, exit code `0`.
- Scope: 1 source (`2`), 5 entities (`CHL`, `ARG`, `BRA`, `PER`, `COL`), 4 indicators (`NY.GDP.MKTP.CD`, `SP.POP.TOTL`, `EN.GHG.CO2.PC.CE.AR5`, `EG.USE.ELEC.KH.PC`), period 2000–2025.
- Metadata catalogs: 36 pages total (1 sources, 1 countries, 30 indicators, 1 topics, 1 regions, 1 income levels, 1 lending types); published metadata tables contain 71 sources, 296 entities, 29,544 indicators, 21 topics, 50 regions (44 region records + 6 derived administrative regions), 11 classifications (7 income levels + 4 lending types) and 6,311 indicator-topic links.
- Observation extraction: 1 request, 1 page, 520 raw records, **520 processed observations** (514 non-null values + 6 preserved nulls). All 4 indicators have 130 rows each; all 5 countries have 104 rows each; all periods are annual 2000–2025. The request succeeded after 3 transient transport retries.
- Validation: 15 checks PASS and 1 WARN (`missing_observations`: 6 of 520 rows, 1.15%). The 6 nulls are preserved for 2025 CO2 (`ARG`, `BRA`, `CHL`, `COL`, `PER`) and 2025 electricity use (`PER`). Duplicate keys 0, unmapped indicators 0, unmapped entities 0, mixed units 0, malformed records 0, raw/processed reconciliation 520 = 520.
- Merge versus the previous pilot dataset: inserted 496, changed 0, unchanged 24, removed 0, preserved out-of-scope/failed 0.
- Manifest: `data/manifests/2026-12-15T154655Z_477c59f9.json`; text/JSON reports: `reports/extraction_report_2026-12-15T154655Z_477c59f9.txt` and `.json`.
- Raw archive: `data/raw/metadata/2026-12-15T154655Z_477c59f9/` (36 files) and `data/raw/observations/2026-12-15T154655Z_477c59f9/source-2/request-0001/page-0001.json` plus `request.json`; 38 raw files totaling 15,217,744 bytes.
- Processed files: `data/processed/observations.parquet` and metadata tables/data dictionary under `data/processed/`; CSV exports under `data/exports/`.

**Validate run** — `python -m worldbank_pipeline validate`:

- Run ID `2026-12-15T154854Z_1540280a`, status `SUCCESS`, exit code `0`; validated the 520 published observations. Extraction-specific checks are `SKIP` in validate-only mode; all data checks PASS except the documented 6-null `WARN`. The latest pointer was later updated by the ten-country run below; all earlier manifests and reports remain preserved.

**Ten-country run for the dashboard** — `python -m worldbank_pipeline run` after widening `extraction.countries`:

- Run ID `2026-12-15T172322Z_eccda9c3`, status `SUCCESS`, exit code `0`.
- Scope: 1 source (`2`), 10 entities (`USA`, `CHN`, `DEU`, `JPN`, `IND`, `GBR`, `FRA`, `ITA`, `CAN`, `BRA` — the ten largest economies by nominal GDP, frozen at extraction time), 4 indicators, period 2000–2025.
- Extraction: 1 request, 2 pages, 1,040 raw records, **1,040 processed observations** (1,028 non-null values + 12 preserved nulls). Each indicator has 260 rows and each country has 104 rows.
- Validation: all checks PASS except one `missing_observations` `WARN` (12 of 1,040 rows, 1.15%). The nulls are the entire 2025 CO₂ series (all 10 countries) plus 2025 electricity use for `CHN` and `IND`; charts therefore stop at 2024 for those series rather than extrapolating.
- Merge versus the previous five-country dataset: inserted 936, changed 0, unchanged 104, removed 416 (the four countries no longer in scope).
- Manifest: `data/manifests/2026-12-15T172322Z_eccda9c3.json`; report: `reports/extraction_report_2026-12-15T172322Z_eccda9c3.txt`. `data/manifests/latest.json` points to this run.
- Dashboard payload: `python -m worldbank_pipeline export-dashboard` wrote `dashboard/public/data/dashboard.json` (47,990 bytes at initial export; 48,100 bytes after the LULUCF description update in commit `73afbb8`; 4 indicators × 10 countries × 26 years, nulls preserved).

### 15.8 Known limitations and unresolved issues

- The live API exhibited intermittent transport stalls during observation requests; retries recovered in both live runs, but runtime can vary significantly with network conditions. `timeout_seconds`, `max_retries` and backoff are configurable.
- Indicator metadata returned empty unit strings for the selected indicators, so the `unit` column is null for this run; no unit is fabricated. Non-empty metadata units or response units are preserved when available.
- The archived `EN.ATM.CO2E.PC` code could not be extracted from the live API; the current equivalent `EN.GHG.CO2.PC.CE.AR5` is used. Other archived/source-57 indicators would need equivalent live validation before adding them.
- Partitioned Parquet is intentionally unsupported (`storage.partition_processed_by` must remain `null`). Automated weekly refreshes run via `.github/workflows/refresh-data.yml`, and the dashboard (section 15.9) is a read-only consumer of the published export that does not change the pipeline contract.
- Period parsing covers `YYYY`, `YYYYQ#` and `YYYYM##`; other API period forms would be preserved but flagged. The live run contained only annual periods.
- `validate` can only check dataset-level quality with the currently supplied configuration; it does not re-fetch raw responses. A warning is recorded if the current configuration hash differs from the latest run manifest.

### 15.9 Dashboard (as built)

A static, single-page dashboard renders one line chart per indicator: year on the X axis, indicator value with its unit on the Y axis, and the ten countries as the legend. Stack: **Vite 8 + React 19 + TypeScript + Tailwind CSS v4 + Recharts 3**, with no backend.

```text
dashboard/
├── index.html                  # theme bootstrap before first paint, favicon
├── package.json                # dev / build / typecheck / test / smoke scripts
├── vite.config.ts              # relative base so the build works from a subpath
├── tsconfig.json               # strict TypeScript
├── public/
│   ├── favicon.svg
│   └── data/dashboard.json     # generated by `export-dashboard`
├── scripts/smoke.mjs           # Playwright smoke test using the installed Edge
└── src/
    ├── App.tsx                 # layout, persisted legend/scale state
    ├── components/             # Header, ChartCard, IndicatorChart, legend, tooltip, table
    └── lib/                    # format.ts, scale.ts, data.ts, theme.ts, motion.ts, series.ts
```

**Data flow.** `observations.parquet` + metadata → `worldbank_pipeline.dashboard_export` → `dashboard/public/data/dashboard.json` → fetched once by the browser. Re-running the pipeline and the export is enough to refresh the page; the frontend is not rebuilt and never parses API responses.

Payload shape (`dashboard.json`, ~48 KB for the current run):

| Key | Contents |
|---|---|
| `meta` | Title, scope note, source, run ID, extraction/update dates, period, observation and null counts, export warnings. |
| `indicators` | Code, API name, short label, presentation unit, number format, description, source name, first/last year. |
| `countries` | World Bank code, name, ISO2/ISO3, region, income level, in GDP ranking order. |
| `series` | `indicator_code → [{year, USA: 30.8e12, CHN: …, …}]`; missing values stay `null`. |
| `stats` | Per indicator and country: point count, first/last year, latest year and value. |

**Chart behaviour.** Independent Y axis per indicator; rounded "nice" ticks; compact number formatting (`$30.8T`, `1.46B`, `4.2`, `13,264`) driven by the indicator format; optional logarithmic Y axis for the whole dashboard (persisted); clickable legend chips that hide/show a country across all charts (persisted); tooltip ranking all visible countries at the hovered year; lines break at nulls instead of dropping to zero; a per-card data table with every year, `—` for missing values.

**Design and accessibility.** Light and dark themes from CSS custom properties, system default with a persisted toggle and no first-paint flash; a colour-blind-safe ten-hue palette shared across charts so each country keeps one colour; sticky header with provenance; responsive from 360 px to ultrawide (one column below 1280 px); WCAG-AA contrast; keyboard-operable legend and scale controls (`aria-pressed`); descriptive `role="img"` labels; `prefers-reduced-motion` disables chart animation; global `:focus-visible` ring.

**Units.** The API returns empty `unit` values for all four indicators, so the Y-axis unit comes from an explicit presentation mapping in `dashboard_export.py` (`current US$`, `people`, `t CO₂e per capita`, `kWh per capita`), matching the indicator names. This mapping is documentation-level only: no value is converted or scaled, and adding a new indicator without a display entry fails the export with a clear error.

**Run it** (from WSL using Windows Node, prefix `npm` commands with `cmd.exe /c`):

```bash
python main.py run --config config/extraction_config.yaml
python main.py export-dashboard

cd dashboard && npm install
npm run dev        # http://127.0.0.1:5173
npm run build      # static bundle in dashboard/dist
npm run preview    # serve the built bundle on :4173
npm run smoke      # Playwright checks against the preview server
```

**Verification.** `npm run typecheck` passes under strict TypeScript; `npm test` runs 12 Vitest cases (formatting, null handling, axis ticks); `npm run build` emits ~23 kB CSS and a ~649 kB JS bundle (191 kB gzip, mostly Recharts); `npm run smoke` verifies four charts with ten series each, legend toggling and persistence, the 26-row data table, log scale, tooltip contents, theme switching, mobile layout without horizontal overflow, and zero console errors. GitHub Actions CI (`.github/workflows/ci.yml`) runs Ruff lint/format and `pytest` on Python 3.12, plus `typecheck`, `test`, and `build` on Node 24.

**Known limitations.** The dashboard is a static snapshot: it reflects the last extraction and export, not live API data (refreshed weekly by `.github/workflows/refresh-data.yml`). The ten-country set is frozen at extraction time. Units are declared rather than returned by the API. As of the `2026-12-15` snapshot (`source_last_updated: 2026-11-11`), the 2025 CO₂ values are missing for all ten countries and 2025 electricity for China and India, so those series visibly end in 2024. Only annual periods are charted. The bundle is not route-split (single page, no router).
