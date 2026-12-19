# Economic Indicators · World Bank

[![CI](https://github.com/diegoarmijog-pixel/economic-indicators/actions/workflows/ci.yml/badge.svg)](https://github.com/diegoarmijog-pixel/economic-indicators/actions/workflows/ci.yml)
[![Deploy dashboard](https://github.com/diegoarmijog-pixel/economic-indicators/actions/workflows/pages.yml/badge.svg)](https://github.com/diegoarmijog-pixel/economic-indicators/actions/workflows/pages.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

An end-to-end, reproducible pipeline for the **World Bank Indicators API v2**, plus a
static dashboard that charts GDP, population, CO₂ emissions per capita and electricity
use per capita for the ten largest economies, starting from 2000 (current snapshot:
2000–2025).

> **Live dashboard:** <https://diegoarmijog-pixel.github.io/economic-indicators/>

[![Dashboard preview](docs/screenshots/dashboard-light.png)](https://diegoarmijog-pixel.github.io/economic-indicators/)

## What this is

Two halves that share one contract:

1. **Extraction pipeline (Python).** Resolves indicators and countries against World Bank
   metadata, builds a validated request plan, archives raw JSON, cleans and joins the
   observations, runs 16 quality checks, and publishes Zstandard Parquet tables with a
   data dictionary and a run manifest. Missing values stay null; nothing is interpolated.
2. **Dashboard (static web app).** A Vite/React single page that reads a small JSON export
   built from the Parquet tables. Four line charts, year on the X axis, indicator value
   and unit on the Y axis, the ten countries in the legend.

The pipeline is deliberately independent of the dashboard: the dashboard consumes the
published contract and never parses API responses.

## Quickstart

Requirements: Python 3.12+ (tested on 3.14), Node.js 20+ for the dashboard (tested on 24).

### 1. Pipeline

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python -m pip install -e ".[dev]"

python main.py run                 # extract, clean, validate, publish
python main.py export-dashboard    # build dashboard/public/data/dashboard.json
```

Outputs land in `data/processed/*.parquet`, `data/exports/*.csv`,
`data/manifests/<run_id>.json` and `reports/extraction_report_<run_id>.txt`.

### 2. Dashboard

```bash
cd dashboard
npm install
npm run dev        # http://127.0.0.1:5173
npm run build      # static bundle in dashboard/dist
npm run preview    # serve the build on http://127.0.0.1:4173
```

Re-run `export-dashboard` after a new extraction and reload; the frontend does not need a
rebuild because it fetches `data/dashboard.json` at runtime.

## How it works

```text
World Bank API v2
      │  metadata + observations (paginated, retried, archived)
      ▼
data/raw/<run_id>/…                     immutable JSON source archive
      │
      ▼
cleaning + validation ──► reports/extraction_report_<run_id>.txt
      │                    data/manifests/<run_id>.json
      ▼
data/processed/*.parquet                documented schema, nulls preserved
      │
      ▼  python main.py export-dashboard
dashboard/public/data/dashboard.json    ~48 KB, deterministic
      │
      ▼
static dashboard (Vite + React + Recharts)
```

## Data

### Scope

| Item | Value |
|---|---|
| Source | World Bank Indicators API v2, World Development Indicators (`source_id = 2`) |
| Countries | `USA`, `CHN`, `DEU`, `JPN`, `IND`, `GBR`, `FRA`, `ITA`, `CAN`, `BRA` — ten largest economies by nominal GDP, frozen at extraction time |
| Indicators | `NY.GDP.MKTP.CD`, `SP.POP.TOTL`, `EN.GHG.CO2.PC.CE.AR5`, `EG.USE.ELEC.KH.PC` |
| Period | `2000`–`current` in config (tracks current UTC year); current snapshot covers 2000–2025, annual |
| Rows | 1,040 observations (1,028 values + 12 preserved nulls), `source_last_updated: 2026-11-11` |

`EN.ATM.CO2E.PC` is archived in the live API (error 175), so the current WDI equivalent
`EN.GHG.CO2.PC.CE.AR5` is used instead.

### Outputs and contract

| Table | Key |
|---|---|
| `observations.parquet` | `(source_id, country_code, indicator_code, period)` |
| `countries.parquet` | `entity_code` |
| `indicators.parquet` | `indicator_code` |
| `sources.parquet` | `source_id` |
| `topics.parquet` | `topic_id` |
| `indicator_topics.parquet` | `(indicator_code, topic_id)` |
| `regions.parquet` | `(region_type, region_code)` |
| `classifications.parquet` | `(category, classification_id)` |

Every table has documented nullable pandas dtypes in
[`schemas.py`](src/worldbank_pipeline/schemas.py) and a machine-readable description in
`data/processed/data_dictionary.json` (schema version `1.0.0`). Codes are identifiers;
names are display fields only.

### Missing values and units

- Nulls are preserved as null — never zero-filled, interpolated or converted.
- A legitimate zero remains `0`.
- The API returns an **empty unit** for all four indicators, so `unit` is null in
  `observations.parquet`. The dashboard's Y-axis unit comes from an explicit presentation
  mapping in [`dashboard_export.py`](src/worldbank_pipeline/dashboard_export.py)
  (`current US$`, `people`, `t CO₂e per capita`, `kWh per capita`), matching the indicator
  names. No value is scaled or converted.
- Current snapshot gaps (as of `2026-12-15`, `source_last_updated: 2026-11-11`): the
  entire 2025 CO₂ series (all ten countries) and 2025 electricity for China and India.
  Charts show those gaps rather than extrapolating.

## Configuration

Everything is driven by [`config/extraction_config.yaml`](config/extraction_config.yaml);
no Python changes are needed to change scope (excerpt below):

```yaml
api:
  base_url: "https://api.worldbank.org/v2"
  response_format: "json"
  per_page: 1000
  timeout_seconds: 30
  max_retries: 5

extraction:
  countries: [USA, CHN, DEU, JPN, IND, GBR, FRA, ITA, CAN, BRA]
  all_entities: false          # true = every entity in /country (countries must be empty)
  include_aggregates: false    # keep regional/income-group aggregates?
  start_period: "2000"
  end_period: "current"        # tracks the current UTC year on scheduled runs
  indicators:
    - "NY.GDP.MKTP.CD"
    - "SP.POP.TOTL"
    - "EN.GHG.CO2.PC.CE.AR5"
    - "EG.USE.ELEC.KH.PC"
  max_indicators_per_request: 60   # API hard limit

storage:
  export_csv: true
  overwrite_raw: false             # keep raw archives immutable per run

quality:
  fail_on_unmapped_indicator: true
  fail_on_unmapped_entity: true
  fail_on_unexpected_duplicates: true
  warn_on_missing_values: true
```

See [`docs/implementation-notes.md`](docs/implementation-notes.md) for the full option
reference and validation rules.

## CLI

```bash
python main.py metadata                     # refresh metadata catalogs only
python main.py plan                         # preview the validated request plan
python main.py extract                      # extract using the existing metadata snapshot
python main.py run                          # metadata + extract + clean + validate + publish
python main.py run --no-refresh-metadata    # full run reusing the existing metadata snapshot
python main.py validate                     # re-validate the published Parquet
python main.py export-dashboard             # build the dashboard JSON payload
python main.py export-dashboard --out PATH  # write the dashboard payload to a custom path
```

Use `--config <path>` (before or after the command) to select another YAML file;
`config/pilot_config.yaml` is a small two-country, two-indicator setup.

| Exit code | Meaning |
|---|---|
| `0` | `SUCCESS` — all checks passed (missing-value warnings do not change status) |
| `2` | `PARTIAL` — some requests failed or a material warning exists; successful scopes published |
| `1` | `FAILED` — configuration/command failure, all requests failed, or validation failure |

## Dashboard

| Area | Detail |
|---|---|
| Stack | Vite 8, React 19, TypeScript (strict), Tailwind CSS v4, Recharts 3 |
| Charts | One line chart per indicator, independent Y axis, rounded ticks, compact formatting (`$30.8T`, `1.46B`, `13,264`) |
| Scale | Global linear/log switch, persisted |
| Legend | Ten country chips; toggling hides a country in every chart and persists |
| Tooltip | Ranked values for all visible countries at the hovered year, with the unit |
| Gaps | Lines break at nulls; the per-card table shows `—` |
| Themes | Light and dark from CSS variables, system default, persisted, no first-paint flash |
| Accessibility | WCAG-AA contrast, keyboard controls with `aria-pressed`, `role="img"` summaries, data-table fallback, `prefers-reduced-motion` support |
| Responsive | One column below 1280 px, two above |

Frontend details, scripts and smoke tests: [`dashboard/README.md`](dashboard/README.md).

## Keeping the data fresh

The dashboard is a **snapshot**. It never calls the World Bank API at runtime.

**Automatic (default):** [`.github/workflows/refresh-data.yml`](.github/workflows/refresh-data.yml)
runs every Monday at 06:00 UTC (and on manual dispatch):

1. `python main.py run --config config/extraction_config.yaml` — extract and publish new observations (accepts exit code `0` or `2` `PARTIAL`; stops on `1` `FAILED`);
2. `python main.py export-dashboard`;
3. commit and push `dashboard/public/data/dashboard.json` **only if it changed**;
4. dispatch [`.github/workflows/pages.yml`](.github/workflows/pages.yml) to rebuild and deploy GitHub Pages (needed because pushes made with `GITHUB_TOKEN` do not trigger `push` workflows);
5. upload `reports/`, `data/manifests/`, `data/processed/`, and `data/exports/` as workflow artifacts (30-day retention).

The workflow uses the built-in `GITHUB_TOKEN`; there are no API keys or repository
secrets. Runs that fail leave the published data untouched. The export is deterministic,
so an unchanged API response produces no commit.

**Manual:**

```bash
python main.py run
python main.py export-dashboard
git add dashboard/public/data/dashboard.json
git commit -m "data: refresh World Bank indicators"
git push
```

WDI is revised roughly quarterly, so weekly is generous; change the `cron` in the
workflow to run less often if preferred.

## Testing

With the virtual environment activated:

```bash
python -m pytest                                 # 126 passed, 1 skipped
ruff check src tests main.py
ruff format --check src tests main.py
RUN_LIVE_TESTS=1 python -m pytest -m live tests/test_live_api.py

cd dashboard
npm run typecheck                                # strict TypeScript
npm test                                         # 12 Vitest cases
npm run smoke                                    # Playwright against `npm run preview` (uses Edge/Chrome)
```

The default Python suite is fully mocked. It covers request planning and URL limits,
pagination, retries/timeouts/429/5xx, API-level errors, numeric/null parsing, metadata
joins, duplicates, Parquet/CSV serialization, idempotent reruns, validation reports, the
dashboard export, and CLI exit codes. The optional live test makes one small request to
the public API.

## Repository layout

```text
economic-indicators/
├── .github/workflows/       # CI, GitHub Pages deploy and weekly data refresh
├── config/                  # extraction and pilot YAML configurations
├── data/                    # generated: raw JSON archive, Parquet, manifests (git-ignored)
├── dashboard/               # Vite + React + Tailwind + Recharts frontend
│   ├── public/data/         # dashboard.json (generated, committed)
│   ├── scripts/smoke.mjs    # Playwright smoke test
│   └── src/
├── docs/
│   ├── specification.md     # original project specification
│   ├── implementation-notes.md
│   └── screenshots/         # light and dark dashboard previews
├── reports/                 # generated extraction reports (git-ignored)
├── src/worldbank_pipeline/  # pipeline package (CLI, API client, cleaning, validation…)
├── tests/                   # mocked pytest suite + fixtures
├── LICENSE                  # MIT license
├── main.py                  # CLI launcher without installation
├── pyproject.toml           # package metadata, dependencies and tool config
└── requirements.txt         # pinned dependency versions
```

## Limitations

**Intentional design trade-offs**

- **Static snapshot:** the dashboard serves a committed JSON export rather than calling
  the World Bank API from the browser. This avoids API latency, stalls and rate limits on
  page load; scheduled refreshes run weekly via GitHub Actions.
- **Fixed country cohort:** the ten-country list is frozen in
  [`config/extraction_config.yaml`](config/extraction_config.yaml) so every chart tracks
  the same economies continuously across the full period rather than recomputing the top
  10 dynamically per year or run.
- **Unpartitioned Parquet:** `storage.partition_processed_by` is intentionally unsupported
  (non-null values are rejected during config validation). At the current dataset scale
  (1,040 rows), single Zstandard-compressed Parquet files are simpler and faster to read.
- **Local generated artifacts:** raw JSON responses (~15 MB per run), Parquet tables and
  CSV exports are git-ignored to keep the repository lightweight. Cloning shows the
  published `dashboard.json`; scheduled workflow runs also upload `reports/`,
  `data/manifests/`, `data/processed/`, and `data/exports/` as artifacts (30-day retention).

**Upstream API & data constraints**

- **Missing unit metadata:** the World Bank API returns empty `unit` strings for all four
  indicators, so `unit` stays null in `observations.parquet`. Dashboard Y-axis units come
  from the explicit `DISPLAY_INDICATORS` mapping in
  [`dashboard_export.py`](src/worldbank_pipeline/dashboard_export.py) (fails loudly if an
  indicator is missing).
- **Publication lag:** as of the `2026-12-15` snapshot (`source_last_updated: 2026-11-11`),
  2025 CO₂ emissions are missing for all ten countries and 2025 electricity use is missing
  for China and India. Gaps are shown honestly rather than extrapolated.

**Current scope**

- **Annual charts only:** the pipeline parses and preserves `YYYY`, `YYYYQ#` and `YYYYM##`
  periods in Parquet, while the dashboard currently charts annual data (matching the four
  configured WDI indicators, which are annual).

## License and attribution

Code is released under the [MIT License](LICENSE).

Data is provided by the **World Bank** via the Indicators API v2 / World Development
Indicators and is subject to the [World Bank Terms of Use](https://www.worldbank.org/en/about/legal/terms-of-use).
World Bank open data is generally published under CC BY 4.0; when reusing it, credit
"World Bank, World Development Indicators" and link to <https://data.worldbank.org>.

## Documentation

- [`docs/specification.md`](docs/specification.md) — original requirements and API notes.
- [`docs/implementation-notes.md`](docs/implementation-notes.md) — module-by-module design,
  full configuration reference, live run results and known deviations.
- [`dashboard/README.md`](dashboard/README.md) — frontend commands and structure.
