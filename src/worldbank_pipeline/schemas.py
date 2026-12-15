"""Stable schemas, table specifications and data-dictionary generation."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pandas as pd

SCHEMA_VERSION = "1.0.0"

# Column order and nullable pandas dtypes for every published table.
TABLE_DTYPES: dict[str, dict[str, str]] = {
    "observations": {
        "source_id": "string",
        "country_code": "string",
        "country_iso2": "string",
        "country_iso3": "string",
        "country_name": "string",
        "entity_type": "string",
        "indicator_code": "string",
        "indicator_name": "string",
        "period": "string",
        "year": "Int64",
        "value": "Float64",
        "unit": "string",
        "response_unit": "string",
        "obs_status": "string",
        "decimal": "Int64",
        "footnote": "string",
        "source_last_updated": "string",
        "extracted_at": "string",
        "run_id": "string",
        "request_index": "Int64",
        "raw_page": "Int64",
    },
    "countries": {
        "entity_code": "string",
        "iso2_code": "string",
        "iso3_code": "string",
        "name": "string",
        "entity_type": "string",
        "is_aggregate": "boolean",
        "region_id": "string",
        "region_name": "string",
        "admin_region_id": "string",
        "admin_region_iso2": "string",
        "admin_region_name": "string",
        "income_level_id": "string",
        "income_level_name": "string",
        "lending_type_id": "string",
        "lending_type_name": "string",
        "capital_city": "string",
        "longitude": "Float64",
        "latitude": "Float64",
    },
    "indicators": {
        "indicator_code": "string",
        "indicator_name": "string",
        "unit": "string",
        "source_id": "string",
        "source_name": "string",
        "source_note": "string",
        "source_organization": "string",
        "topic_ids": "string",
        "topic_names": "string",
        "topic_count": "Int64",
    },
    "sources": {
        "source_id": "string",
        "source_code": "string",
        "source_name": "string",
        "description": "string",
        "url": "string",
        "last_updated": "string",
        "data_availability": "string",
        "metadata_availability": "string",
        "concepts": "string",
    },
    "regions": {
        "region_type": "string",
        "region_code": "string",
        "iso2_code": "string",
        "region_name": "string",
    },
    "classifications": {
        "category": "string",
        "classification_id": "string",
        "iso2_code": "string",
        "name": "string",
    },
    "topics": {
        "topic_id": "string",
        "topic_name": "string",
        "source_note": "string",
    },
    "indicator_topics": {
        "indicator_code": "string",
        "topic_id": "string",
        "topic_name": "string",
    },
}

TABLE_PRIMARY_KEYS: dict[str, list[str]] = {
    "observations": ["source_id", "country_code", "indicator_code", "period"],
    "countries": ["entity_code"],
    "indicators": ["indicator_code"],
    "sources": ["source_id"],
    "regions": ["region_type", "region_code"],
    "classifications": ["category", "classification_id"],
    "topics": ["topic_id"],
    "indicator_topics": ["indicator_code", "topic_id"],
}

TABLE_DESCRIPTIONS: dict[str, str] = {
    "observations": (
        "Primary fact table. One row per source, geographic entity, indicator and period. "
        "Original missing observations remain null; values are never interpolated or zero-filled."
    ),
    "countries": (
        "World Bank countries and geographic entities from /country, including aggregates "
        "flagged with entity_type='aggregate' and is_aggregate=true."
    ),
    "indicators": "Indicator catalog from /indicator with unit, source and topic metadata.",
    "sources": "World Bank data sources/databases from /sources.",
    "regions": "Geographic regions from /region plus administrative regions derived from country metadata.",
    "classifications": "Income-level and lending-type classifications from /incomelevel and /lendingtype.",
    "topics": "Indicator topics from /topic.",
    "indicator_topics": "Many-to-many mapping between indicator codes and topic IDs.",
}

FIELD_DESCRIPTIONS: dict[str, dict[str, str]] = {
    "observations": {
        "source_id": "World Bank source/database identifier resolved from indicator metadata (string).",
        "country_code": "Canonical World Bank entity code (ISO3 for countries, aggregate code such as WLD for aggregates).",
        "country_iso2": "ISO alpha-2 code from World Bank country metadata, when available.",
        "country_iso3": "ISO alpha-3 code for countries; null for aggregates.",
        "country_name": "Display name joined from country metadata; not an identifier.",
        "entity_type": "'country' or 'aggregate', derived from country metadata.",
        "indicator_code": "Stable indicator identifier from the World Bank catalog.",
        "indicator_name": "Display name joined from indicator metadata; not an identifier.",
        "period": "Original period string returned by the API (for example 2020, 2012M01, 2013Q1).",
        "year": "Integer year derived from period when parseable; null otherwise.",
        "value": "Numeric observation value or null. Zero is preserved as a real value.",
        "unit": "Unit from indicator metadata, falling back to the API response unit when metadata unit is empty.",
        "response_unit": "Unit field exactly as returned in the observation response, if non-empty.",
        "obs_status": "Observation status code from the API, when supplied.",
        "decimal": "Decimal metadata from the API, when supplied.",
        "footnote": "Observation footnote text when returned (requested with footnote=y).",
        "source_last_updated": "Source lastupdated date reported by the API for the page containing the observation.",
        "extracted_at": "UTC ISO-8601 timestamp when the observation request was executed.",
        "run_id": "Pipeline run identifier that produced (or last refreshed) the row.",
        "request_index": "1-based planned request number that retrieved this observation.",
        "raw_page": "1-based API page number inside the request that retrieved this observation.",
    },
    "countries": {
        "entity_code": "World Bank entity code from /country id (ISO3 for countries, aggregate code for aggregates).",
        "iso2_code": "ISO alpha-2 code from country metadata.",
        "iso3_code": "ISO alpha-3 code for countries; null for aggregates.",
        "name": "Entity display name.",
        "entity_type": "'country' or 'aggregate'.",
        "is_aggregate": "True when the entity is a World Bank aggregate (region, income group, etc.).",
        "region_id": "World Bank region identifier.",
        "region_name": "World Bank region name.",
        "admin_region_id": "Administrative region identifier, when supplied.",
        "admin_region_iso2": "Administrative region ISO2 code, when supplied.",
        "admin_region_name": "Administrative region name, when supplied.",
        "income_level_id": "Income level identifier.",
        "income_level_name": "Income level name.",
        "lending_type_id": "Lending type identifier.",
        "lending_type_name": "Lending type name.",
        "capital_city": "Capital city name, when supplied.",
        "longitude": "Longitude as a number, when supplied.",
        "latitude": "Latitude as a number, when supplied.",
    },
    "indicators": {
        "indicator_code": "Stable indicator identifier.",
        "indicator_name": "Indicator display name.",
        "unit": "Unit reported in indicator metadata, if any.",
        "source_id": "World Bank source/database identifier.",
        "source_name": "World Bank source/database name.",
        "source_note": "Indicator source note/definition.",
        "source_organization": "Organization credited as the source.",
        "topic_ids": "Semicolon-separated topic identifiers.",
        "topic_names": "Semicolon-separated topic names aligned with topic_ids.",
        "topic_count": "Number of topics attached to the indicator.",
    },
    "sources": {
        "source_id": "Source/database identifier.",
        "source_code": "Source short code.",
        "source_name": "Source name.",
        "description": "Source description, when supplied.",
        "url": "Source URL, when supplied.",
        "last_updated": "Source lastupdated date reported by the API.",
        "data_availability": "API data availability flag.",
        "metadata_availability": "API metadata availability flag.",
        "concepts": "API concepts value.",
    },
    "regions": {
        "region_type": "'region' for /region entries, 'admin_region' for regions derived from country metadata.",
        "region_code": "Region code or identifier.",
        "iso2_code": "ISO2 code for the region, when supplied.",
        "region_name": "Region display name.",
    },
    "classifications": {
        "category": "'income_level' or 'lending_type'.",
        "classification_id": "Classification identifier.",
        "iso2_code": "Classification ISO2 code.",
        "name": "Classification display name.",
    },
    "topics": {
        "topic_id": "Topic identifier.",
        "topic_name": "Topic name.",
        "source_note": "Topic description/source note.",
    },
    "indicator_topics": {
        "indicator_code": "Indicator identifier.",
        "topic_id": "Topic identifier.",
        "topic_name": "Topic name.",
    },
}


def empty_frame(table_name: str) -> pd.DataFrame:
    """Create an empty DataFrame with the documented columns and dtypes."""

    dtypes = TABLE_DTYPES[table_name]
    return pd.DataFrame({column: pd.Series(dtype=dtype) for column, dtype in dtypes.items()})


def enforce_dtypes(df: pd.DataFrame, table_name: str) -> pd.DataFrame:
    """Return a copy with documented column order and nullable dtypes."""

    dtypes = TABLE_DTYPES[table_name]
    result = df.copy()
    for column in dtypes:
        if column not in result.columns:
            result[column] = pd.Series(
                [None] * len(result), index=result.index, dtype=dtypes[column]
            )
    result = result[list(dtypes.keys())]
    for column, dtype in dtypes.items():
        try:
            result[column] = result[column].astype(dtype)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"Column {table_name}.{column} cannot be cast to {dtype}: {exc}"
            ) from exc
    return result


def _dtype_label(dtype: str) -> str:
    return {
        "string": "string",
        "Int64": "integer",
        "Float64": "number",
        "boolean": "boolean",
    }.get(dtype, dtype)


def build_data_dictionary(
    frames: dict[str, pd.DataFrame],
    metadata_snapshot: dict[str, Any] | None = None,
    config: dict[str, Any] | None = None,
    provenance: dict[str, Any] | None = None,
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Build the machine-readable data dictionary for the processed contract."""

    generated_at = generated_at or datetime.now(UTC).isoformat()
    tables: dict[str, Any] = {}
    for table_name, dtypes in TABLE_DTYPES.items():
        frame = frames.get(table_name)
        row_count = int(len(frame)) if frame is not None else 0
        fields: dict[str, Any] = {}
        for column, dtype in dtypes.items():
            fields[column] = {
                "type": _dtype_label(dtype),
                "pandas_dtype": dtype,
                "nullable": True,
                "description": FIELD_DESCRIPTIONS[table_name][column],
            }
        tables[table_name] = {
            "file": f"{table_name}.parquet",
            "description": TABLE_DESCRIPTIONS[table_name],
            "primary_key": TABLE_PRIMARY_KEYS[table_name],
            "row_count": row_count,
            "columns": list(dtypes.keys()),
            "fields": fields,
        }

    limitations = [
        "Unit strings come from World Bank indicator metadata; observations are never converted between units.",
        "Missing observations are preserved as null and are never zero-filled, interpolated or back-filled.",
        "Historical observations can be revised by the World Bank; each refresh re-downloads the complete configured period range.",
        "source_last_updated is recorded from API page metadata and is not proof that every individual observation is unchanged.",
        "Aggregates are flagged with entity_type='aggregate' and must not be added to country-level totals.",
        "Only the initial unpartitioned Parquet layout is implemented; storage.partition_processed_by must remain null.",
        "A single Parquet file per table is written; this is appropriate for the initial configured scope.",
    ]

    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": generated_at,
        "api": {
            "name": "World Bank Indicators API",
            "version": "v2",
            "base_url": (config or {})
            .get("api", {})
            .get("base_url", "https://api.worldbank.org/v2"),
            "response_format": "json",
        },
        "contract_notes": {
            "identifiers": "Use indicator_code and country_code (not display names) as join keys.",
            "metadata_separation": "Observation facts are in observations.parquet; names/units/classifications are in metadata tables.",
            "periods": "The original period string is preserved; year is derived only when parseable.",
            "nulls": "Null values represent unavailable or missing observations and are never converted to zero.",
            "aggregates": "Distinguish countries from aggregates using entity_type and is_aggregate.",
        },
        "tables": tables,
        "provenance": provenance or {},
        "metadata_snapshot": metadata_snapshot or {},
        "cleaning_rules": [
            "Numeric values are parsed as nullable floats; null/empty/'..' become null and legitimate zero is preserved.",
            "Period strings are kept verbatim and year is derived only when the period parses as a supported format.",
            "Country and indicator metadata are joined by stable codes, not display names.",
            "Duplicate observation keys are removed only when rows are demonstrably identical; conflicting duplicates fail or warn per quality configuration.",
            "Outliers are retained; values are not smoothed, extrapolated, interpolated or filled.",
            "Units are preserved and mixed units for one indicator are flagged in validation.",
        ],
        "known_limitations": limitations,
    }
