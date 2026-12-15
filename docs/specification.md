# World Bank Indicators API — Data Extraction Specification

> **Purpose:** This is the original implementation specification for the World Bank
> Indicators API v2 extraction pipeline: retrieve, archive, clean, validate and publish
> structured datasets. It is kept for reference and history. The as-built implementation
> and the static dashboard are documented in the root [`README.md`](../README.md) and in
> [`implementation-notes.md`](implementation-notes.md).
>
> **Scope:** Build the data pipeline only. Do not build the dashboard in this project. Do, however, design the outputs and interfaces so a future dashboard can consume them without needing to understand the World Bank API or its raw response format.

---

## 1. Project objective

Create a reliable and repeatable data-extraction system that:

1. Connects to the official World Bank Indicators API v2.
2. Discovers available sources, countries/geographic entities, indicators, topics, and classifications.
3. Allows the requested countries, indicators, sources, and time range to be configured without changing Python code.
4. Downloads all matching observations, handling pagination and API errors correctly.
5. Archives original API responses before transforming them.
6. Cleans and standardizes observations while preserving the original meaning, units, status, and metadata.
7. Validates the resulting datasets and produces a quality report.
8. Stores the results in stable, documented formats that are suitable for future analysis and a custom web dashboard.
9. Can be run again safely, updating existing records without creating unexplained duplicates.

The extraction pipeline must be independent of any future dashboard framework. The dashboard may eventually use Next.js, React, another frontend framework, or a separate backend; it should only need to read the prepared datasets or query a later database built from them.

## 2. API reference and important behavior

### 2.1 Official documentation

- Indicators API documentation: <https://datahelpdesk.worldbank.org/knowledgebase/articles/889392-about-the-indicators-api-documentation>
- Basic call structures: <https://datahelpdesk.worldbank.org/knowledgebase/articles/898581-api-basic-call-structures>
- Indicator queries: <https://datahelpdesk.worldbank.org/knowledgebase/articles/898599-indicator-api-queries>
- Country queries: <https://datahelpdesk.worldbank.org/knowledgebase/articles/898590-country-api-queries>
- Advanced data API queries: <https://datahelpdesk.worldbank.org/knowledgebase/articles/1886686-advanced-data-api-queries>
- Metadata API queries: <https://datahelpdesk.worldbank.org/knowledgebase/articles/1886695-metadata-api-queries>

### 2.2 Base URL

```text
https://api.worldbank.org/v2
```

Use **API version 2**. Do not use retired v1 endpoints. API keys are not required for the Indicators API.

Request JSON explicitly with `format=json`, because XML is the default response format for many API calls.

### 2.3 Useful endpoints

Use the official documentation to confirm the exact endpoint and response structure while implementing. Common endpoints include:

| Endpoint | Purpose |
|---|---|
| `/sources` | Discover available data sources/databases |
| `/country` | Discover countries and other geographic entities |
| `/indicator` | Discover indicators and their metadata |
| `/topic` | Discover indicator topics |
| `/region` | Discover geographic regions |
| `/incomelevel` | Discover income-level classifications |
| `/lendingtype` | Discover lending-type classifications |
| `/country/{country_codes}/indicator/{indicator_codes}` | Retrieve indicator observations for selected geographic entities |

For example, the following request retrieves Chile's GDP (current US$) from 2000 through 2025:

```text
https://api.worldbank.org/v2/country/CHL/indicator/NY.GDP.MKTP.CD?date=2000:2025&format=json
```

The code and date range above are examples. The extraction system must use the values from its configuration rather than hardcoding these examples.

### 2.4 Pagination

Many API responses are paginated. The first JSON element commonly contains metadata such as:

- `page`
- `pages`
- `per_page`
- `total`

The actual records are commonly in the second JSON element. The extraction client must:

1. Request the first page.
2. Read the reported number of pages and total records.
3. Retrieve every remaining page.
4. Combine records without duplicating pages.
5. Record the pagination metadata in the extraction log/report.

Do not assume that one response contains the entire catalog or observation set. Do not assume the default page size is sufficient. Set `per_page` explicitly to a conservative, configurable value (for example, 1,000) and verify the API's response.

The parser must handle empty results, API error responses, malformed JSON, and unexpected response shapes without silently treating them as valid empty datasets.

### 2.5 Multiple countries and indicators

The API supports semicolon-separated country/entity codes and indicator codes in relevant observation requests. Multiple indicators in one request must belong to the same data source. The API documentation specifies a maximum of 60 indicators per multiple-indicator request. The API also documents URL length limits.

Therefore:

- Resolve every requested indicator to its source ID using indicator metadata.
- Group indicators by `source_id` before making observation requests.
- Split groups into batches of no more than 60 indicators.
- If a request becomes too long, split the country or indicator batch further.
- Preserve the source ID with every observation.
- Never combine indicators from different sources in the same multi-indicator request.

### 2.6 Time periods and frequency

The API supports date filters, including ranges such as `date=2000:2025`. It also supports period formats for some monthly and quarterly series. Do not assume every series is annual.

Store the returned period exactly as a string in a normalized `period` field (for example, `2020`, `2012M01`, or `2013Q1`). A numeric `year` field may also be derived when the period can be parsed reliably, but it must not replace the original period.

Do not automatically send the API's `frequency` parameter for ordinary annual queries. The documentation describes that parameter in connection with high-frequency/MRV queries. Use it only when the selected API query mode and source support it.

---

## 3. Recommended technology stack

Use Python for extraction and data preparation. The future dashboard can use a different technology stack.

| Technology | Responsibility |
|---|---|
| Python 3.12+ | Main extraction and processing language |
| `httpx` | HTTP requests to the World Bank API |
| `pandas` | Tabular transformations and data cleaning |
| `pyarrow` | Parquet read/write support |
| `pydantic` | Configuration and data-model validation |
| `PyYAML` | YAML configuration files |
| `tenacity` | Retry handling with exponential backoff |
| `duckdb` | Optional local analytical querying and inspection |
| `pytest` | Automated testing |
| `ruff` | Linting and formatting |

Use compatible, pinned dependency versions in the project lock file or requirements file. Avoid adding dependencies unless they provide a clear benefit.

### 3.1 Storage strategy

For the initial implementation:

- **Raw JSON:** archive the original API responses.
- **Parquet:** primary format for processed analytical data.
- **CSV:** optional convenience exports for inspection and interoperability.
- **JSON:** metadata snapshots, data dictionary, and run manifests.
- **DuckDB:** optional local query layer; it should read Parquet directly and should not be a mandatory dependency for the basic extraction process.

Do not introduce a hosted PostgreSQL database at this stage. Keep the architecture compatible with a later migration to PostgreSQL or another database if the future dashboard needs concurrent users or server-side queries.

---

## 4. High-level architecture

```text
                 WORLD BANK INDICATORS API v2
                              |
                              v
                    1. API CLIENT LAYER
             HTTP, query building, pagination,
                retries, timeouts, validation
                              |
                              v
                 2. METADATA EXTRACTION
          Sources, indicators, countries/entities,
              regions, topics, classifications
                              |
                              v
                  3. OBSERVATION EXTRACTION
           Configured country/entity and indicator
             groups, date ranges, source batching
                              |
                              v
                    4. RAW DATA ARCHIVE
               Original JSON responses + manifest
                              |
                              v
                  5. TRANSFORM / CLEAN
          Normalize fields, types, identifiers,
          periods, metadata relationships, nulls
                              |
                              v
                    6. DATA VALIDATION
            Schema, counts, duplicates, mappings,
                period coverage, quality checks
                              |
                              v
                   7. PROCESSED DATASETS
               Parquet + optional CSV exports
                              |
                              v
              FUTURE CUSTOM-CODED DASHBOARD
             Reads processed datasets or a later DB
```

Each layer should have a clear responsibility and should be testable independently. Do not place all logic in one large script.

---

## 5. Project directory structure

Create the following structure (minor adjustments are acceptable if documented):

```text
worldbank-data-pipeline/
├── README.md
├── pyproject.toml                 # preferred dependency/project configuration
├── requirements.txt               # optional, if the project uses it
├── .gitignore
├── .env.example                   # only if environment variables are needed
│
├── config/
│   └── extraction_config.yaml
│
├── data/
│   ├── raw/
│   │   ├── metadata/
│   │   └── observations/
│   ├── processed/
│   ├── exports/
│   └── manifests/
│
├── src/
│   └── worldbank_pipeline/
│       ├── __init__.py
│       ├── config.py
│       ├── api_client.py
│       ├── request_builder.py
│       ├── pagination.py
│       ├── metadata_extractor.py
│       ├── observation_extractor.py
│       ├── raw_storage.py
│       ├── data_cleaner.py
│       ├── data_validator.py
│       ├── processed_storage.py
│       ├── reporting.py
│       └── pipeline.py
│
├── tests/
│   ├── test_api_client.py
│   ├── test_pagination.py
│   ├── test_request_builder.py
│   ├── test_metadata_extractor.py
│   ├── test_observation_extractor.py
│   ├── test_data_cleaner.py
│   ├── test_data_validator.py
│   └── fixtures/
│
├── logs/
└── reports/
```

Keep generated datasets, logs, caches, credentials, and local environment files out of version control unless the project explicitly requires them. Add appropriate entries to `.gitignore`.

---

## 6. Configuration-driven extraction

The extraction scope must be controlled by a YAML file. Changing the list of countries, indicators, or years must not require changing Python source code.

Create `config/extraction_config.yaml` with a structure similar to this:

```yaml
api:
  base_url: "https://api.worldbank.org/v2"
  response_format: "json"
  per_page: 1000
  timeout_seconds: 30
  max_retries: 5
  retry_backoff_seconds: 1
  max_concurrent_requests: 3
  request_delay_seconds: 0.2

extraction:
  countries:
    - CHL
    - ARG
    - BRA
    - PER
    - COL

  # When true, retain World Bank aggregates (for example, regions or income groups).
  # When false, exclude non-country aggregate entities from the country-level output.
  include_aggregates: false

  start_period: "2000"
  end_period: "2025"

  # Optional. If omitted, use the period selection above and the API's normal behavior.
  # Do not send the API frequency parameter unless the selected query mode supports it.
  requested_frequency: null

  indicators:
    - "NY.GDP.MKTP.CD"
    - "SP.POP.TOTL"
    - "EN.ATM.CO2E.PC"
    - "EG.USE.ELEC.KH.PC"

  # Optional source restriction. If null, resolve source IDs from indicator metadata.
  source_ids: null

  include_footnotes: true

storage:
  raw_format: "json"
  processed_format: "parquet"
  export_csv: true
  overwrite_raw: false
  partition_processed_by: null

quality:
  fail_on_unmapped_indicator: true
  fail_on_unmapped_entity: true
  fail_on_unexpected_duplicates: true
  warn_on_missing_values: true

logging:
  level: "INFO"
```

The example indicators and entities are illustrative only. The agent must validate that configured codes exist before starting a full extraction.

Configuration requirements:

- Validate the YAML structure and types at startup.
- Reject an invalid date/period range with a clear message.
- Reject or report unknown indicator codes and entity codes.
- Resolve sources from metadata if `source_ids` is not specified.
- Allow a user to select all available entities only when explicitly configured; avoid accidentally downloading the entire API universe.
- Preserve the exact configuration used for each run in the run manifest.

---

## 7. Detailed implementation phases

### Phase 1 — Project setup

Tasks:

1. Create the project structure.
2. Set up Python 3.12 or newer and a virtual environment.
3. Add and pin dependencies.
4. Configure `ruff` and `pytest`.
5. Implement structured logging to both console and file.
6. Create the configuration loader and validate the YAML file with Pydantic.
7. Add a CLI entry point, for example `python -m worldbank_pipeline` or `python main.py`.

Deliverables:

- Installable/runnable project.
- Validated example configuration.
- Working help or usage output.
- Basic unit test setup.

### Phase 2 — Build the reusable API client

Implement `api_client.py` and supporting request/pagination modules.

Requirements:

- Use a reusable `httpx.Client` or `httpx.AsyncClient` with a configured base URL.
- Set connection and read timeouts.
- Send `format=json` on applicable API requests.
- Use safe URL/query parameter encoding, especially for semicolon-separated codes.
- Retry transient network errors, timeouts, HTTP 429, and eligible 5xx responses with exponential backoff and jitter.
- Do not retry permanent client errors indefinitely.
- Respect `Retry-After` when it is supplied.
- Limit concurrency and use a configurable delay to avoid aggressive traffic.
- Validate the HTTP status and response content type where possible.
- Parse API-level error payloads; an HTTP 200 response must not automatically be considered a successful data response.
- Log the endpoint, query parameters, page number, elapsed time, status, and retry count. Do not log secrets if any are introduced later.

The client should expose reusable methods such as:

```python
get_json(endpoint: str, params: dict | None = None) -> object
get_all_pages(endpoint: str, params: dict | None = None) -> list[dict]
```

These signatures are illustrative. Use type hints and clear exceptions. The pagination implementation must inspect the actual response structure rather than assume all endpoint types have identical payloads.

### Phase 3 — Extract and store metadata

Implement `metadata_extractor.py`.

Retrieve and persist the available metadata needed to interpret observations:

1. Sources/databases.
2. Countries and geographic entities.
3. Regions and administrative regions where available.
4. Income levels.
5. Lending types.
6. Indicator catalog.
7. Indicator topics.

For every paginated endpoint, retrieve every page and preserve the raw responses. Metadata extraction should be repeatable and should refresh the local metadata snapshot.

The indicator catalog is particularly important. Retain, when supplied:

- Indicator code.
- Indicator name.
- Unit.
- Source ID and source name.
- Source note.
- Source organization.
- Topic ID and topic name.

For country/entity metadata, retain, when supplied:

- World Bank entity code.
- ISO alpha-2 code.
- ISO alpha-3 code.
- Name.
- Region and administrative region identifiers/names.
- Income level.
- Lending type.
- Capital city.
- Latitude and longitude.

Do not assume every field is populated. Preserve nulls and keep the raw response for auditability.

Expected metadata outputs:

```text
data/raw/metadata/<endpoint>/<run_id>/page-0001.json
...
data/processed/sources.parquet
data/processed/countries.parquet
data/processed/indicators.parquet
data/processed/regions.parquet
data/processed/classifications.parquet
```

A simpler file layout is acceptable as long as metadata categories remain clearly separated and versioned.

### Phase 4 — Validate requested extraction scope

Before downloading observations:

1. Load configured indicators and entities.
2. Resolve each indicator code against the downloaded indicator catalog.
3. Resolve each entity code against country/entity metadata.
4. Determine the `source_id` for every indicator.
5. Group indicators by source ID.
6. Split each group into batches of at most 60 indicators.
7. Split country/entity lists or indicator batches further if URL length limits could be exceeded.
8. Build a preview of the planned requests.
9. Fail early with a readable report if the configuration contains invalid codes or incompatible assumptions.

Do not silently drop unrecognized codes.

### Phase 5 — Extract observations

Implement `observation_extractor.py` and `request_builder.py`.

Construct requests using the configured entities, indicator codes, source ID, and date range. A representative request is:

```text
https://api.worldbank.org/v2/country/CHL;ARG;BRA/indicator/NY.GDP.MKTP.CD;SP.POP.TOTL?source=2&date=2000:2025&format=json&per_page=1000
```

This is an illustrative request only. The code must generate requests from the validated configuration and split groups by source.

Extraction requirements:

- Request only the configured scope.
- Retrieve every reported page.
- Store each original response before transformation.
- Include source ID in the extraction context and processed record.
- Preserve the API's returned period, value, units, status, notes, and country/indicator objects.
- Keep null values as null; never convert missing observations to zero.
- Record request URL/parameters (with no credentials), extraction timestamp, response metadata, and result counts.
- Avoid appending duplicate raw pages when rerunning the same run. Use a unique run ID or deterministic request/page identity.
- If a request fails after retries, mark the run or request as failed and make the failure visible in the final report.

Support optional footnotes where relevant, using the API's documented footnote query option if required. Preserve any returned footnote information and do not discard it during normalization.

### Phase 6 — Archive raw responses

Raw API responses must be immutable for a given run. Never clean or overwrite them in place.

Recommended layout:

```text
data/raw/
├── metadata/
│   └── 2026-12-15T120000Z_<run_id>/
│       ├── sources/page-0001.json
│       ├── countries/page-0001.json
│       └── indicators/page-0001.json
└── observations/
    └── 2026-12-15T120000Z_<run_id>/
        ├── source-2/request-0001/page-0001.json
        └── source-2/request-0001/page-0002.json
```

Use a safe timestamp and unique run ID. A run manifest must map each saved file to the endpoint, sanitized parameters, page number, retrieval timestamp, and response status.

### Phase 7 — Clean and normalize observations

Implement `data_cleaner.py`.

Create one observation per unique combination of source, entity, indicator, and period. Use an appropriate key such as:

```text
(source_id, country_code, indicator_code, period)
```

If the implementation later supports more dimensions (for example, multiple frequencies or other disaggregation fields), extend the key to include those dimensions. Do not rely on country and indicator display names as identifiers.

Recommended observation fields:

| Field | Type / description |
|---|---|
| `source_id` | String or integer source identifier |
| `country_code` | World Bank geographic entity code |
| `country_iso2` | ISO alpha-2 code, if available |
| `country_iso3` | ISO alpha-3 code, if available |
| `country_name` | Display name from metadata/API |
| `entity_type` | Country or aggregate, derived from metadata |
| `indicator_code` | Stable indicator identifier |
| `indicator_name` | Display name |
| `period` | Original period string returned by the API |
| `year` | Optional derived integer year when reliably parseable |
| `value` | Numeric observation or null |
| `unit` | Original unit from indicator metadata/response |
| `obs_status` | Observation status, when supplied |
| `decimal` | Decimal metadata, when supplied |
| `footnote` | Observation note, when available |
| `source_last_updated` | Source update date, when supplied |
| `extracted_at` | UTC extraction timestamp |
| `run_id` | Pipeline run identifier |

Cleaning rules:

- Parse numeric values as numeric types while preserving nulls.
- Do not convert nulls, empty values, or unavailable observations to zero.
- Preserve legitimate zero values.
- Preserve original units; do not combine different units.
- Preserve original period strings. Do not force monthly/quarterly values into annual values.
- Do not interpolate, extrapolate, forward-fill, or back-fill values.
- Do not remove outliers automatically. Flag suspicious values for review instead.
- Deduplicate only when duplicate records are demonstrably identical or when a documented precedence rule can be applied. Otherwise report the conflict and fail/warn according to configuration.
- Keep aggregates distinguishable from individual countries. Do not add aggregate series to country totals or recalculate official aggregates from country observations.
- Join country and indicator metadata using stable codes.
- Retain fields that may be useful later, even if the first dashboard does not display them.

### Phase 8 — Create processed data products

Implement `processed_storage.py`.

Create at least these datasets:

#### A. `observations.parquet`

The primary fact table. One row per entity-indicator-period-source combination.

#### B. `countries.parquet`

Entity names, ISO codes, geographic metadata, region, income level, lending type, coordinates, and entity type when available.

#### C. `indicators.parquet`

Indicator code, display name, unit, source, topic, source note, and source organization.

#### D. `sources.parquet`

Source ID, source name, description, URL, data availability, metadata availability, and update information when available.

#### E. `data_dictionary.json`

A machine-readable description of the tables, fields, types, meanings, keys, and known limitations.

#### F. `run_manifest.json`

A record of the extraction run, its configuration, time, requests, API response metadata, files generated, counts, and status.

Parquet recommendations:

- Use stable, documented column names and data types.
- Use compression supported by PyArrow (for example, Zstandard or Snappy).
- Avoid creating many tiny files.
- Start with a small number of well-defined Parquet files. Add partitioning only if actual data size and query patterns justify it.
- If partitioning is enabled later, document the partition columns and keep the logical dataset schema unchanged.

Export CSV copies for convenience if configured, but Parquet remains the primary analytical format.

### Phase 9 — Validate data quality

Implement `data_validator.py` and `reporting.py`.

Run checks before publishing processed files:

| Check | Expected behavior |
|---|---|
| API request success | Every required request succeeds or is listed as failed |
| Pagination completeness | All pages reported by the API are retrieved |
| Response parsing | Response matches the expected endpoint schema |
| Record counts | Parsed records reconcile with API-reported totals where applicable |
| Indicator mapping | Every observation indicator maps to indicator metadata |
| Entity mapping | Every observation entity maps to entity metadata or is explicitly flagged |
| Data types | Periods, values, identifiers, and timestamps have valid types |
| Missing observations | Count and report null values; do not replace them |
| Duplicate keys | No unexplained duplicate observation keys |
| Units | Original units are present when available and never silently mixed |
| Period range | Observations are within the requested range, subject to API period semantics |
| Aggregates | Aggregates can be identified separately from countries |
| Raw/processed reconciliation | No unexplained record loss during transformation |

Generate a readable report in `reports/` and a machine-readable JSON report. Example format:

```text
WORLD BANK DATA EXTRACTION REPORT

Run ID: <run_id>
Started: <timestamp>
Finished: <timestamp>
Status: SUCCESS / PARTIAL / FAILED

Sources requested: <count>
Entities requested: <count>
Indicators requested: <count>
Requested period: <start> to <end>

Requests completed: <count>
Requests failed: <count>
Pages retrieved: <count>
Raw records retrieved: <count>
Processed observations: <count>
Missing values: <count>
Duplicate keys: <count>
Unmapped indicators: <count>
Unmapped entities: <count>

Raw archive created: YES / NO
Processed Parquet created: YES / NO
Validation passed: YES / NO
```

Never hardcode report values. Derive every number from actual extraction and validation results. The pipeline must distinguish `SUCCESS`, `PARTIAL`, and `FAILED` runs.

### Phase 10 — Support safe reruns and updates

The pipeline must be idempotent: rerunning the same configuration should not create duplicate observation rows.

For the initial implementation:

1. Generate a new run ID for every execution.
2. Archive each run's raw responses separately.
3. Build the processed dataset from the current configured extraction scope.
4. Upsert or replace records using the observation key.
5. Preserve the run history and manifests.
6. Compare the new output with the previous processed output and report inserted, changed, unchanged, and removed records where feasible.

For scheduled refreshes, do not assume that only the newest year can change. Historical World Bank observations may be revised. Refresh the complete configured historical date range at the chosen update interval unless a verified source-specific change-tracking method is implemented. Source-level `lastupdated` metadata may be recorded and used as an optimization, but it must not be treated as proof that individual observations have not changed.

The update interval should be configurable. A monthly refresh is a reasonable initial default, not a guarantee that every indicator is updated monthly.

---

## 8. Example output structure

After a successful run, the project should contain something similar to:

```text
data/
├── raw/
│   ├── metadata/
│   │   └── <run_id>/...
│   └── observations/
│       └── <run_id>/...
├── processed/
│   ├── observations.parquet
│   ├── countries.parquet
│   ├── indicators.parquet
│   └── sources.parquet
├── exports/
│   ├── observations.csv
│   └── data_dictionary.json
└── manifests/
    └── <run_id>.json

reports/
├── extraction_report_<run_id>.txt
└── extraction_report_<run_id>.json

logs/
└── pipeline.log
```

The actual folder names may differ if the agent documents a better design, but raw data, processed data, metadata, manifests, logs, and reports must remain clearly separated.

---

## 9. Command-line behavior

Provide a simple CLI so the pipeline can be operated without editing source code.

At minimum, support commands equivalent to:

```bash
# Show available commands and options
python -m worldbank_pipeline --help

# Download/refresh metadata
python -m worldbank_pipeline metadata

# Preview the request plan without downloading observations
python -m worldbank_pipeline plan

# Run extraction using the YAML configuration
python -m worldbank_pipeline extract

# Run extraction and validation
python -m worldbank_pipeline run

# Validate the most recent processed dataset
python -m worldbank_pipeline validate
```

The exact CLI library is up to the implementation agent. Every command must return a meaningful exit code so it can later be used by automation or a scheduled job.

---

## 10. Testing requirements

Use mocked API responses in unit tests. Tests must not depend on the live World Bank service.

Required test coverage:

1. URL and query construction for one and multiple entities.
2. Indicator grouping by source ID.
3. Splitting batches at the 60-indicator limit.
4. Handling URL length limits by splitting requests.
5. Pagination across multiple pages.
6. Empty result sets.
7. API-level errors returned in a JSON response.
8. HTTP errors, timeouts, 429, and 5xx retry behavior.
9. Malformed or unexpected responses.
10. Numeric parsing and preservation of null versus zero.
11. Preservation of monthly, quarterly, and annual period strings.
12. Entity and indicator metadata joins.
13. Duplicate detection.
14. Aggregate identification.
15. Parquet and CSV serialization.
16. Re-running the same extraction without duplicate processed rows.
17. Validation/report generation for success, partial, and failed runs.

Add at least one integration test that makes a small live request to the public API, but keep it optional so the normal test suite does not fail when the external service is unavailable.

---

## 11. Data provenance and documentation

Every processed dataset must be traceable to its source request and extraction run.

Document:

- API name and version.
- Source ID and source name.
- Indicator codes and descriptions.
- Entity codes and names.
- Requested period range.
- Extraction timestamp.
- API source update date when available.
- Units and observation status fields.
- Cleaning and transformation rules.
- Known gaps, limitations, and failed requests.

Do not present a processed observation as if it were an original World Bank value if the pipeline has transformed it. Any future derived metrics must be stored separately from original observations and must document their formulas and units.

---

## 12. Future dashboard compatibility requirements

> Implemented later as a static consumer of the published contract; see section 15.9. The requirements below were the interface constraints for the extraction phase.

The dashboard is explicitly out of scope for this project, but the extraction pipeline must meet these interface requirements:

- Provide stable and documented processed schemas.
- Use indicator codes and entity codes as identifiers; names are display fields.
- Keep metadata separate from observation facts.
- Preserve the original period and unit.
- Keep missing values as null.
- Distinguish countries from regional/income-group/other aggregates.
- Include a data dictionary and provenance manifest.
- Make the processed dataset readable using common tools such as Python, DuckDB, Pandas, and PyArrow.
- Avoid requiring dashboard code to parse World Bank API responses directly.

A future dashboard could use a custom frontend such as Next.js/React and charts such as Apache ECharts, while reading these Parquet datasets through a backend or migrating the datasets into a database. None of those dashboard components should be implemented here.

---

## 13. Definition of done / acceptance criteria

The project is complete only when all of the following are true:

- [ ] The project installs in a clean Python environment using documented instructions.
- [ ] API v2 is used and JSON is requested explicitly.
- [ ] The API client handles timeouts, retries, throttling, and API-level errors.
- [ ] Pagination is implemented and tested for metadata and observations.
- [ ] Metadata extraction retrieves every page for the configured catalogs.
- [ ] Indicator codes are resolved to source IDs before observation extraction.
- [ ] Multiple-indicator requests are grouped by source and split into supported batch sizes.
- [ ] The extraction scope is controlled by YAML configuration.
- [ ] Original API responses are archived before transformation.
- [ ] Processed observations preserve IDs, period, units, nulls, status, and relevant notes.
- [ ] Countries and aggregates remain distinguishable.
- [ ] Processed Parquet datasets are created with documented schemas.
- [ ] Optional CSV exports and the data dictionary are generated.
- [ ] Automated validation and an extraction report are generated.
- [ ] Re-running the same configuration does not introduce unexplained duplicates.
- [ ] Unit tests pass without requiring a live API connection.
- [ ] The README documents setup, configuration, commands, outputs, and limitations.
- [ ] No dashboard or BI tool is introduced as part of this extraction-only project. *(Superseded: the extraction scope was completed first, then the read-only dashboard in section 15.9 was added at the user's request.)*

---

## 14. Instructions to the AI coding agent

Implement this project in phases rather than generating every file at once. After each phase:

1. Run the relevant tests.
2. Review the implementation for correctness and maintainability.
3. Update this README if a design decision changes.
4. Do not silently skip a failed API request or a failed validation check.
5. Keep code modular, typed, commented where useful, and easy to extend.
6. Avoid hardcoding countries, indicators, source IDs, dates, API response counts, or output statistics.
7. Use the live API only for a small integration check and the configured extraction run; use mocked responses for normal tests.
8. Do not build the dashboard in this repository at this stage.

Start with a small pilot configuration (for example, a few countries, two or three indicators, and a short period). Verify the raw responses, metadata joins, missing-value behavior, and Parquet outputs. Only after the pilot passes should the agent run the larger configured extraction.

At the end, provide a concise implementation summary containing:

- Files/modules created.
- Commands to install and run the pipeline.
- Configuration options and examples.
- Number of sources, entities, indicators, requests, pages, and observations actually retrieved in the test run.
- Validation results.
- Known limitations or unresolved issues.
- Exact paths to generated raw, processed, and report files.

**Final principle:** Treat the World Bank API as the source system, raw JSON as the immutable source archive, and the processed Parquet datasets as the stable contract for future applications. The future dashboard should consume the contract, not depend on the API's raw response structure.

---

## References

1. World Bank, *About the Indicators API Documentation*: <https://datahelpdesk.worldbank.org/knowledgebase/articles/889392-about-the-indicators-api-documentation>
2. World Bank, *API Basic Call Structures*: <https://datahelpdesk.worldbank.org/knowledgebase/articles/898581-api-basic-call-structures>
3. World Bank, *Indicator API Queries*: <https://datahelpdesk.worldbank.org/knowledgebase/articles/898599-indicator-api-queries>
4. World Bank, *Country API Queries*: <https://datahelpdesk.worldbank.org/knowledgebase/articles/898590-country-api-queries>
5. World Bank, *Advanced Data API Queries*: <https://datahelpdesk.worldbank.org/knowledgebase/articles/1886686-advanced-data-api-queries>
6. World Bank, *Metadata API Queries*: <https://datahelpdesk.worldbank.org/knowledgebase/articles/1886695-metadata-api-queries>

---

