"""Normalize raw observations and join stable country/indicator metadata."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import pandas as pd

from .exceptions import DuplicateObservationError
from .logging_utils import get_logger
from .periods import derive_year
from .schemas import TABLE_DTYPES, empty_frame, enforce_dtypes

if TYPE_CHECKING:
    from .config import AppConfig
    from .metadata_extractor import MetadataBundle
    from .observation_extractor import RawObservation

OBSERVATION_KEY = ["source_id", "country_code", "indicator_code", "period"]
PROVENANCE_COLUMNS = {"extracted_at", "run_id", "request_index", "raw_page"}
COMPARE_COLUMNS = [
    column for column in TABLE_DTYPES["observations"] if column not in PROVENANCE_COLUMNS
]


@dataclass
class CleanResult:
    frame: pd.DataFrame
    stats: dict[str, Any]


def _clean_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def _parse_value(value: Any) -> tuple[float | None, bool]:
    """Return (numeric value, valid). Missing values are valid nulls; bad strings are invalid."""

    if value is None:
        return None, True
    if isinstance(value, bool):
        return None, False
    if isinstance(value, (int, float)):
        numeric = float(value)
        if not math.isfinite(numeric):
            return None, False
        return numeric, True
    text = str(value).strip()
    if not text or text.lower() in {"..", "na", "n/a", "null", "none", "-"}:
        return None, True
    try:
        numeric = float(text.replace(",", ""))
    except ValueError:
        return None, False
    if not math.isfinite(numeric):
        return None, False
    return numeric, True


def _parse_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _record_entity(
    record: dict[str, Any],
    by_entity: dict[str, dict[str, Any]],
    by_iso2: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    country = record.get("country") if isinstance(record.get("country"), dict) else {}
    iso3 = _clean_str(record.get("countryiso3code"))
    country_id = _clean_str(country.get("id"))
    if iso3:
        row = by_entity.get(iso3.upper())
        if row is not None:
            return row
    if country_id:
        row = by_iso2.get(country_id.upper()) or by_entity.get(country_id.upper())
        if row is not None:
            return row
    return None


def clean_observations(
    raw_observations: list[RawObservation],
    bundle: MetadataBundle,
    config: AppConfig,
    run_id: str,
) -> CleanResult:
    logger = get_logger("data_cleaner")
    indicator_rows = {
        str(row["indicator_code"]): row
        for row in bundle.indicators.to_dict("records")
        if row.get("indicator_code")
    }
    country_rows = bundle.countries.to_dict("records")
    by_entity: dict[str, dict[str, Any]] = {}
    by_iso2: dict[str, dict[str, Any]] = {}
    for row in country_rows:
        entity_code = _clean_str(row.get("entity_code"))
        iso2 = _clean_str(row.get("iso2_code"))
        if entity_code:
            by_entity[entity_code.upper()] = row
        if iso2:
            by_iso2[iso2.upper()] = row

    stats: dict[str, Any] = {
        "raw_records": len(raw_observations),
        "malformed_records": 0,
        "rows_before_deduplication": 0,
        "unmapped_indicator_records": 0,
        "unmapped_entity_records": 0,
        "source_id_mismatch_records": 0,
        "duplicate_identical_rows_removed": 0,
        "duplicate_conflict_keys": 0,
        "duplicate_conflict_rows_removed": 0,
        "duplicate_rows_removed": 0,
        "missing_values": 0,
        "zero_values": 0,
        "period_parse_failures": 0,
        "observations": 0,
        "indicators_in_output": 0,
        "entities_in_output": 0,
        "countries_in_output": 0,
        "aggregates_in_output": 0,
        "period_min": None,
        "period_max": None,
    }
    rows: list[dict[str, Any]] = []

    for raw in raw_observations:
        record = raw.record
        indicator = record.get("indicator") if isinstance(record.get("indicator"), dict) else {}
        country = record.get("country") if isinstance(record.get("country"), dict) else {}
        indicator_code = _clean_str(indicator.get("id"))
        period = _clean_str(record.get("date"))
        if not indicator_code or not period or (not country and not record.get("countryiso3code")):
            stats["malformed_records"] += 1
            logger.warning(
                "skipping malformed observation record",
                extra={
                    "event": "malformed_observation",
                    "request_index": raw.request_index,
                    "page": raw.page,
                    "indicator_code": indicator_code,
                    "period": period,
                },
            )
            continue

        value, value_valid = _parse_value(record.get("value"))
        if not value_valid:
            stats["malformed_records"] += 1
            logger.warning(
                "skipping observation with non-numeric value",
                extra={
                    "event": "invalid_observation_value",
                    "request_index": raw.request_index,
                    "page": raw.page,
                    "indicator_code": indicator_code,
                    "period": period,
                    "value": record.get("value"),
                },
            )
            continue

        indicator_row = indicator_rows.get(indicator_code)
        if indicator_row is None:
            stats["unmapped_indicator_records"] += 1
            indicator_name = _clean_str(indicator.get("value"))
            indicator_unit = None
            indicator_source_id = None
        else:
            indicator_name = indicator_row.get("indicator_name") or _clean_str(
                indicator.get("value")
            )
            indicator_unit = _clean_str(indicator_row.get("unit"))
            indicator_source_id = _clean_str(indicator_row.get("source_id"))
        if indicator_source_id is not None and indicator_source_id != str(raw.source_id):
            stats["source_id_mismatch_records"] += 1

        country_row = _record_entity(record, by_entity, by_iso2)
        response_country_id = _clean_str(country.get("id"))
        response_country_name = _clean_str(country.get("value"))
        response_iso3 = _clean_str(record.get("countryiso3code"))
        if country_row is None:
            stats["unmapped_entity_records"] += 1
            country_code = (response_iso3 or response_country_id or "").upper() or None
            country_iso2 = (
                response_country_id
                if response_country_id and len(response_country_id) == 2
                else None
            )
            country_iso3 = None
            country_name = response_country_name
            entity_type = "unknown"
        else:
            country_code = _clean_str(country_row.get("entity_code"))
            country_iso2 = _clean_str(country_row.get("iso2_code"))
            entity_type = _clean_str(country_row.get("entity_type")) or "country"
            country_iso3 = (
                _clean_str(country_row.get("iso3_code")) if entity_type == "country" else None
            )
            country_name = _clean_str(country_row.get("name")) or response_country_name

        response_unit = _clean_str(record.get("unit"))
        unit = indicator_unit or response_unit
        year = derive_year(period)
        if year is None:
            stats["period_parse_failures"] += 1

        rows.append(
            {
                "source_id": str(raw.source_id),
                "country_code": country_code,
                "country_iso2": country_iso2,
                "country_iso3": country_iso3,
                "country_name": country_name,
                "entity_type": entity_type,
                "indicator_code": indicator_code,
                "indicator_name": indicator_name,
                "period": period,
                "year": year,
                "value": value,
                "unit": unit,
                "response_unit": response_unit,
                "obs_status": _clean_str(record.get("obs_status")),
                "decimal": _parse_int(record.get("decimal")),
                "footnote": _clean_str(record.get("footnote")),
                "source_last_updated": raw.source_last_updated,
                "extracted_at": raw.extracted_at,
                "run_id": run_id,
                "request_index": raw.request_index,
                "raw_page": raw.page,
            }
        )

    stats["rows_before_deduplication"] = len(rows)
    frame = (
        enforce_dtypes(pd.DataFrame(rows), "observations") if rows else empty_frame("observations")
    )

    if not frame.empty:
        duplicate_mask = frame.duplicated(subset=OBSERVATION_KEY, keep=False)
        if duplicate_mask.any():
            keep_indices: list[int] = []
            conflict_details: list[dict[str, Any]] = []
            for key_values, group in frame[duplicate_mask].groupby(
                OBSERVATION_KEY, dropna=False, sort=False
            ):
                signatures = (
                    group[COMPARE_COLUMNS]
                    .astype(object)
                    .where(group[COMPARE_COLUMNS].notna(), None)
                )
                unique_signatures = signatures.drop_duplicates()
                keep_indices.append(int(group.index[0]))
                if len(unique_signatures) == 1:
                    stats["duplicate_identical_rows_removed"] += len(group) - 1
                else:
                    stats["duplicate_conflict_keys"] += 1
                    stats["duplicate_conflict_rows_removed"] += len(group) - 1
                    conflict_details.append(
                        {
                            "key": list(key_values),
                            "rows": len(group),
                            "requests": sorted({int(v) for v in group["request_index"].dropna()}),
                            "pages": sorted({int(v) for v in group["raw_page"].dropna()}),
                        }
                    )
            if conflict_details and config.quality.fail_on_unexpected_duplicates:
                raise DuplicateObservationError(
                    "Conflicting duplicate observation keys detected: "
                    + "; ".join(str(item["key"]) for item in conflict_details[:10]),
                    conflicts=conflict_details,
                )
            if conflict_details:
                logger.warning(
                    "conflicting duplicate observation keys kept first row",
                    extra={
                        "event": "duplicate_conflicts",
                        "conflict_keys": len(conflict_details),
                        "examples": conflict_details[:5],
                    },
                )
            keep_mask = ~duplicate_mask
            keep_mask.loc[keep_indices] = True
            frame = frame[keep_mask].reset_index(drop=True)
            stats["duplicate_rows_removed"] = (
                stats["duplicate_identical_rows_removed"] + stats["duplicate_conflict_rows_removed"]
            )

        frame = frame.sort_values(
            by=["source_id", "country_code", "indicator_code", "period"], kind="stable"
        ).reset_index(drop=True)
        stats["missing_values"] = int(frame["value"].isna().sum())
        stats["zero_values"] = int((frame["value"] == 0).sum())
        stats["observations"] = int(len(frame))
        stats["indicators_in_output"] = int(frame["indicator_code"].nunique())
        stats["entities_in_output"] = int(frame["country_code"].nunique())
        stats["countries_in_output"] = int(
            frame.loc[frame["entity_type"] == "country", "country_code"].nunique()
        )
        stats["aggregates_in_output"] = int(
            frame.loc[frame["entity_type"] == "aggregate", "country_code"].nunique()
        )
        non_null_periods = frame["period"].dropna()
        if not non_null_periods.empty:
            stats["period_min"] = str(non_null_periods.min())
            stats["period_max"] = str(non_null_periods.max())

    logger.info(
        "observation cleaning finished",
        extra={
            "event": "cleaning_done",
            "raw_records": stats["raw_records"],
            "malformed_records": stats["malformed_records"],
            "observations": stats["observations"],
            "missing_values": stats["missing_values"],
            "duplicate_rows_removed": stats["duplicate_rows_removed"],
        },
    )
    return CleanResult(frame=frame, stats=stats)
