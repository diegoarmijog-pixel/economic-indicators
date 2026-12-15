"""Export processed tables into the compact JSON payload consumed by the dashboard.

The dashboard is a static site: it ships one small, denormalised JSON file instead of
querying Parquet directly. This module is the only bridge between the pipeline and the
frontend, so the payload shape is explicit, deterministic and unit tested.

Values are copied verbatim from ``observations.parquet``. Missing observations stay
``null``; nothing is interpolated, zero filled or unit converted.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from .config import AppConfig
from .exceptions import StorageError
from .processed_storage import ProcessedStore
from .schemas import SCHEMA_VERSION

# Display metadata for every indicator the dashboard can render. The API returns an
# empty ``unit`` field for the selected indicators, so the presentation unit is declared
# here intentionally and documented in the README. Adding an indicator to the extraction
# configuration requires a matching entry, which keeps labels and units explicit.
DISPLAY_INDICATORS: dict[str, dict[str, str]] = {
    "NY.GDP.MKTP.CD": {
        "label": "GDP",
        "unit": "current US$",
        "unit_short": "US$",
        "format": "usd_compact",
        "description": "Gross domestic product at market prices, current US dollars.",
    },
    "SP.POP.TOTL": {
        "label": "Population",
        "unit": "people",
        "unit_short": "people",
        "format": "people_compact",
        "description": "Total population, de facto definition, mid-year estimates.",
    },
    "EN.GHG.CO2.PC.CE.AR5": {
        "label": "CO₂ emissions per capita",
        "unit": "t CO₂e per capita",
        "unit_short": "t CO₂e / capita",
        "format": "decimal_one",
        "description": (
            "Carbon dioxide emissions excluding LULUCF (Land Use, Land-Use Change, and "
            "Forestry — emissions and removals from forests, soils, and land conversion) "
            "per capita, AR5 conversion, tonnes of CO₂ equivalent."
        ),
    },
    "EG.USE.ELEC.KH.PC": {
        "label": "Electricity use per capita",
        "unit": "kWh per capita",
        "unit_short": "kWh / capita",
        "format": "thousands",
        "description": "Electric power consumption per capita, kilowatt hours.",
    },
}

DEFAULT_OUTPUT = Path("dashboard/public/data/dashboard.json")


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    try:
        if bool(pd.isna(value)):
            return None
    except (TypeError, ValueError):  # non-scalar / unhashable values
        pass
    text = str(value).strip()
    return text or None


def _ordered_countries(observations: pd.DataFrame, configured: list[str]) -> list[str]:
    """Configured order first (GDP ranking), then any extra codes alphabetically."""

    present = set(observations["country_code"].dropna().astype(str))
    ordered = [code for code in configured if code in present]
    extras = sorted(present.difference(ordered))
    return ordered + extras


def _indicator_order(observations: pd.DataFrame) -> list[str]:
    present = set(observations["indicator_code"].dropna().astype(str))
    known = [code for code in DISPLAY_INDICATORS if code in present]
    unknown = sorted(present.difference(known))
    if unknown:
        raise StorageError(
            "No dashboard display metadata for indicator(s): "
            + ", ".join(unknown)
            + ". Add an entry to DISPLAY_INDICATORS in dashboard_export.py."
        )
    if not known:
        raise StorageError("The processed observations contain no dashboard indicators.")
    return known


def _float_or_none(value: Any) -> float | None:
    if value is None or pd.isna(value):
        return None
    return float(value)


def _int_or_none(value: Any) -> int | None:
    if value is None or pd.isna(value):
        return None
    return int(value)


def _series_rows(
    frame: pd.DataFrame, country_codes: list[str], warnings: list[str], indicator_code: str
) -> list[dict[str, Any]]:
    missing_year = frame[frame["year"].isna()]
    if not missing_year.empty:
        warnings.append(
            f"{indicator_code}: {len(missing_year)} observation(s) without a parseable year "
            "were excluded from the dashboard series"
        )
    valued = frame[frame["year"].notna()].copy()
    if valued.empty:
        return []
    valued["year"] = valued["year"].astype("Int64").astype(int)
    pivot = valued.pivot_table(
        index="year", columns="country_code", values="value", aggfunc="last", dropna=False
    )
    rows: list[dict[str, Any]] = []
    for year in sorted(int(year) for year in pivot.index):
        row: dict[str, Any] = {"year": year}
        for code in country_codes:
            row[code] = _float_or_none(pivot.at[year, code]) if code in pivot.columns else None
        rows.append(row)
    return rows


def _series_stats(
    rows: list[dict[str, Any]], country_codes: list[str]
) -> dict[str, dict[str, Any]]:
    stats: dict[str, dict[str, Any]] = {}
    for code in country_codes:
        points = [(row["year"], row[code]) for row in rows if row.get(code) is not None]
        if not points:
            stats[code] = {
                "points": 0,
                "first_year": None,
                "last_year": None,
                "latest_year": None,
                "latest_value": None,
            }
            continue
        latest_year, latest_value = points[-1]
        stats[code] = {
            "points": len(points),
            "first_year": points[0][0],
            "last_year": points[-1][0],
            "latest_year": latest_year,
            "latest_value": latest_value,
        }
    return stats


def build_dashboard_payload(config: AppConfig, *, now: datetime | None = None) -> dict[str, Any]:
    """Build the dashboard JSON payload from the published Parquet tables."""

    store = ProcessedStore(config)
    observations = store.read_observations(required=True)
    assert observations is not None  # required=True guarantees a frame
    if observations.empty:
        raise StorageError("Cannot build a dashboard payload from an empty observations table.")

    indicators_table = store.read_table("indicators")
    countries_table = store.read_table("countries")

    indicator_order = _indicator_order(observations)
    country_codes = _ordered_countries(observations, list(config.extraction.countries))
    if not country_codes:
        raise StorageError("Cannot build a dashboard payload without country observations.")

    warnings: list[str] = []
    missing_countries = [
        code for code in config.extraction.countries if code not in set(country_codes)
    ]
    if missing_countries:
        warnings.append(
            "Configured countries without observations were excluded: "
            + ", ".join(missing_countries)
        )

    indicator_meta: dict[str, pd.Series] = {}
    if indicators_table is not None and not indicators_table.empty:
        subset = indicators_table.set_index("indicator_code", drop=False)
        indicator_meta = {
            code: subset.loc[code] for code in indicator_order if code in subset.index
        }
    country_meta: dict[str, pd.Series] = {}
    if countries_table is not None and not countries_table.empty:
        subset = countries_table.set_index("entity_code", drop=False)
        country_meta = {code: subset.loc[code] for code in country_codes if code in subset.index}

    series: dict[str, list[dict[str, Any]]] = {}
    stats: dict[str, dict[str, dict[str, Any]]] = {}
    indicators_payload: list[dict[str, Any]] = []
    all_years: list[int] = []

    for code in indicator_order:
        display = DISPLAY_INDICATORS[code]
        frame = observations[observations["indicator_code"] == code]
        rows = _series_rows(frame, country_codes, warnings, code)
        if not rows:
            warnings.append(f"{code}: no dated observations available; chart omitted")
            continue
        series[code] = rows
        stats[code] = _series_stats(rows, country_codes)
        years = [row["year"] for row in rows]
        all_years.extend(years)
        row_meta = indicator_meta.get(code)
        indicators_payload.append(
            {
                "code": code,
                "name": _clean_text(row_meta["indicator_name"]) if row_meta is not None else None,
                "label": display["label"],
                "unit": display["unit"],
                "unit_short": display["unit_short"],
                "format": display["format"],
                "description": display["description"],
                "source_name": (
                    _clean_text(row_meta["source_name"]) if row_meta is not None else None
                ),
                "first_year": min(years),
                "last_year": max(years),
            }
        )

    if not series:
        raise StorageError("No dashboard indicator had observable data.")

    countries_payload: list[dict[str, Any]] = []
    for code in country_codes:
        row = country_meta.get(code)
        countries_payload.append(
            {
                "code": code,
                "name": _clean_text(row["name"]) if row is not None else code,
                "iso2": _clean_text(row["iso2_code"]) if row is not None else None,
                "iso3": _clean_text(row["iso3_code"]) if row is not None else None,
                "region": _clean_text(row["region_name"]) if row is not None else None,
                "income_level": (
                    _clean_text(row["income_level_name"]) if row is not None else None
                ),
            }
        )

    timestamps = observations["extracted_at"].dropna().astype(str)
    updated = observations["source_last_updated"].dropna().astype(str)
    extracted_at = timestamps.max() if not timestamps.empty else None
    # Reproducibility: the payload must be byte-identical when the same observations are
    # exported twice, so the export timestamp defaults to the extraction timestamp instead
    # of wall-clock time. `now` remains available for tests and one-off overrides.
    generated_at = now.isoformat() if now is not None else extracted_at
    latest_run = None
    if not timestamps.empty:
        latest_row = observations.loc[timestamps.idxmax()]
        latest_run = _clean_text(latest_row["run_id"])

    return {
        "meta": {
            "title": "World Bank indicators",
            "subtitle": "Top 10 economies by nominal GDP",
            "country_basis": (
                "Ten largest economies by nominal GDP (World Bank), frozen at extraction time "
                "so every chart compares the same set of countries."
            ),
            "source_name": "World Development Indicators",
            "source_url": "https://data.worldbank.org",
            "run_id": latest_run,
            "extracted_at": extracted_at,
            "source_last_updated": updated.max() if not updated.empty else None,
            "generated_at": generated_at,
            "schema_version": SCHEMA_VERSION,
            "period_start": min(all_years),
            "period_end": max(all_years),
            "observation_count": int(len(observations)),
            "null_count": int(observations["value"].isna().sum()),
            "warnings": warnings,
        },
        "indicators": indicators_payload,
        "countries": countries_payload,
        "series": series,
        "stats": stats,
    }


def write_dashboard_payload(config: AppConfig, output: Path | None = None) -> Path:
    """Build the payload and publish it atomically to the dashboard data directory."""

    target = output if output is not None else config.paths.root / DEFAULT_OUTPUT
    payload = build_dashboard_payload(config)
    ProcessedStore.write_json(target, payload)
    return target
