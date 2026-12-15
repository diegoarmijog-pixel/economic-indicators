"""Automated data-quality validation for processed observations."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import pandas as pd

from .periods import parse_period, period_in_range
from .schemas import TABLE_DTYPES

if TYPE_CHECKING:
    from .config import AppConfig
    from .metadata_extractor import MetadataBundle
    from .observation_extractor import ExtractionResult
    from .request_builder import ExtractionPlan

OBSERVATION_KEY = ["source_id", "country_code", "indicator_code", "period"]


@dataclass
class CheckResult:
    check_id: str
    description: str
    status: str
    details: str
    metrics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "check": self.check_id,
            "description": self.description,
            "status": self.status,
            "details": self.details,
            "metrics": self.metrics,
        }


@dataclass
class ValidationReport:
    checks: list[CheckResult]
    summary: dict[str, Any]
    status: str
    passed: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "passed": self.passed,
            "summary": self.summary,
            "checks": [check.to_dict() for check in self.checks],
        }


def _check(
    check_id: str,
    description: str,
    ok: bool,
    details: str,
    metrics: dict[str, Any] | None = None,
    severity: str = "FAIL",
) -> CheckResult:
    return CheckResult(
        check_id=check_id,
        description=description,
        status="PASS" if ok else severity,
        details=details,
        metrics=metrics or {},
    )


def _skip(check_id: str, description: str, details: str) -> CheckResult:
    return CheckResult(check_id, description, "SKIP", details)


def validate_observations(
    observations: pd.DataFrame,
    bundle: MetadataBundle,
    config: AppConfig,
    extraction: ExtractionResult | None = None,
    cleaning_stats: dict[str, Any] | None = None,
    plan: ExtractionPlan | None = None,
) -> ValidationReport:
    checks: list[CheckResult] = []
    expected_columns = list(TABLE_DTYPES["observations"].keys())
    missing_columns = [column for column in expected_columns if column not in observations.columns]
    extra_columns = [column for column in observations.columns if column not in expected_columns]
    checks.append(
        _check(
            "schema",
            "Processed observation schema matches the documented contract",
            not missing_columns and not extra_columns,
            (
                f"missing={missing_columns}; extra={extra_columns}"
                if missing_columns or extra_columns
                else "All documented columns are present with no extras"
            ),
            {"missing_columns": missing_columns, "extra_columns": extra_columns},
        )
    )

    if extraction is None:
        checks.append(
            _skip(
                "request_success",
                "Every required API request succeeded",
                "No extraction result supplied (validate-only run)",
            )
        )
        checks.append(
            _skip(
                "pagination_completeness",
                "All API-reported pages were retrieved",
                "No extraction result supplied (validate-only run)",
            )
        )
    else:
        failed = [result for result in extraction.request_results if result.status == "failed"]
        if extraction.requests_completed == 0:
            request_status = "FAIL"
            request_details = f"All {len(extraction.request_results)} requests failed"
        elif failed:
            request_status = "WARN"
            request_details = (
                f"{len(failed)} of {len(extraction.request_results)} requests failed; "
                "successful scopes are published and failed scopes preserve previous data"
            )
        else:
            request_status = "PASS"
            request_details = f"All {extraction.requests_completed} requests succeeded"
        checks.append(
            CheckResult(
                "request_success",
                "Every required API request succeeded",
                request_status,
                request_details,
                {
                    "requests_completed": extraction.requests_completed,
                    "requests_failed": extraction.requests_failed,
                    "failed_request_indices": [result.request.index for result in failed],
                    "failed_request_errors": [
                        {"index": result.request.index, "error": result.error} for result in failed
                    ],
                },
            )
        )

        pagination_problems: list[dict[str, Any]] = []
        for result in extraction.request_results:
            if result.status != "success":
                continue
            if (
                result.pages_expected is not None
                and result.pages_retrieved != result.pages_expected
            ):
                pagination_problems.append(
                    {
                        "request_index": result.request.index,
                        "pages_expected": result.pages_expected,
                        "pages_retrieved": result.pages_retrieved,
                    }
                )
            if (
                result.expected_total is not None
                and result.records_retrieved != result.expected_total
            ):
                pagination_problems.append(
                    {
                        "request_index": result.request.index,
                        "expected_total": result.expected_total,
                        "records_retrieved": result.records_retrieved,
                    }
                )
        checks.append(
            _check(
                "pagination_completeness",
                "All API-reported pages were retrieved",
                not pagination_problems,
                (
                    f"{len(pagination_problems)} pagination inconsistencies"
                    if pagination_problems
                    else "Every successful request retrieved its reported pages and record total"
                ),
                {"problems": pagination_problems},
            )
        )

    if cleaning_stats is None:
        checks.append(
            _skip(
                "response_parsing",
                "Raw records match the expected observation schema",
                "No cleaning statistics supplied (validate-only run)",
            )
        )
        checks.append(
            _skip(
                "record_counts",
                "Raw and processed record counts reconcile",
                "No cleaning statistics supplied (validate-only run)",
            )
        )
    else:
        malformed = int(cleaning_stats.get("malformed_records", 0))
        checks.append(
            _check(
                "response_parsing",
                "Raw records match the expected observation schema",
                malformed == 0,
                f"{malformed} malformed record(s) were rejected during cleaning",
                {"malformed_records": malformed},
            )
        )
        raw_records = int(cleaning_stats.get("raw_records", 0))
        before_dedupe = int(cleaning_stats.get("rows_before_deduplication", 0))
        duplicate_removed = int(cleaning_stats.get("duplicate_rows_removed", 0))
        cleaned_rows = int(cleaning_stats.get("observations", 0))
        parsed_ok = raw_records == before_dedupe + malformed
        dedupe_ok = before_dedupe == cleaned_rows + duplicate_removed
        checks.append(
            _check(
                "record_counts",
                "Raw and processed record counts reconcile",
                parsed_ok and dedupe_ok,
                (
                    f"raw={raw_records}, malformed={malformed}, before_dedupe={before_dedupe}, "
                    f"duplicates_removed={duplicate_removed}, cleaned={cleaned_rows}"
                ),
                {
                    "raw_records": raw_records,
                    "malformed_records": malformed,
                    "rows_before_deduplication": before_dedupe,
                    "duplicate_rows_removed": duplicate_removed,
                    "cleaned_observations": cleaned_rows,
                },
            )
        )

    indicator_codes = set(bundle.indicators["indicator_code"].dropna().astype(str))
    observation_indicators = set(observations["indicator_code"].dropna().astype(str))
    unmapped_indicators = sorted(observation_indicators - indicator_codes)
    checks.append(
        _check(
            "indicator_mapping",
            "Every observation indicator maps to indicator metadata",
            not unmapped_indicators,
            (
                f"{len(unmapped_indicators)} unmapped indicator code(s): {unmapped_indicators[:10]}"
                if unmapped_indicators
                else "All observation indicators map to metadata"
            ),
            {"unmapped_indicators": unmapped_indicators},
            severity="FAIL" if config.quality.fail_on_unmapped_indicator else "WARN",
        )
    )

    entity_codes = set(bundle.countries["entity_code"].dropna().astype(str))
    observation_entities = set(observations["country_code"].dropna().astype(str))
    unmapped_entities = sorted(observation_entities - entity_codes)
    unknown_entity_rows = int((observations["entity_type"] == "unknown").sum())
    checks.append(
        _check(
            "entity_mapping",
            "Every observation entity maps to entity metadata",
            not unmapped_entities and unknown_entity_rows == 0,
            (
                f"{len(unmapped_entities)} unmapped entity code(s), {unknown_entity_rows} unknown rows"
                if unmapped_entities or unknown_entity_rows
                else "All observation entities map to metadata"
            ),
            {
                "unmapped_entities": unmapped_entities,
                "unknown_entity_rows": unknown_entity_rows,
            },
            severity="FAIL" if config.quality.fail_on_unmapped_entity else "WARN",
        )
    )

    period_failures: list[str] = []
    for period in observations["period"].dropna().astype(str):
        try:
            parse_period(period)
        except ValueError:
            if period not in period_failures:
                period_failures.append(period)
    value_dtype = observations["value"].dtype
    year_dtype = observations["year"].dtype
    non_null_year = observations["year"].dropna()
    year_is_integer = non_null_year.empty or str(year_dtype).startswith("Int")
    code_columns = ["source_id", "country_code", "indicator_code", "period"]
    missing_codes = {
        column: int(
            observations[column].isna().sum() + (observations[column].astype("string") == "").sum()
        )
        for column in code_columns
    }
    type_ok = (
        not period_failures
        and str(value_dtype).startswith("Float")
        and year_is_integer
        and all(value == 0 for value in missing_codes.values())
    )
    checks.append(
        _check(
            "data_types",
            "Periods, values, identifiers and timestamps have valid types",
            type_ok,
            (
                f"invalid_periods={period_failures[:10]}, value_dtype={value_dtype}, "
                f"year_dtype={year_dtype}, missing_codes={missing_codes}"
            ),
            {
                "invalid_periods": period_failures,
                "value_dtype": str(value_dtype),
                "year_dtype": str(year_dtype),
                "missing_codes": missing_codes,
            },
        )
    )

    missing_values = int(observations["value"].isna().sum())
    total_rows = int(len(observations))
    missing_rate = (missing_values / total_rows) if total_rows else 0.0
    checks.append(
        _check(
            "missing_observations",
            "Missing observations are counted and preserved as null",
            missing_values == 0 or not config.quality.warn_on_missing_values,
            f"{missing_values} null value(s) out of {total_rows} rows ({missing_rate:.2%})",
            {"missing_values": missing_values, "missing_rate": missing_rate},
            severity="WARN",
        )
    )

    duplicate_keys = int(observations.duplicated(subset=OBSERVATION_KEY, keep=False).sum())
    checks.append(
        _check(
            "duplicate_keys",
            "No unexplained duplicate observation keys exist",
            duplicate_keys == 0,
            f"{duplicate_keys} row(s) participate in duplicate keys",
            {"duplicate_keys": duplicate_keys},
            severity="FAIL" if config.quality.fail_on_unexpected_duplicates else "WARN",
        )
    )

    unit_counts = observations.dropna(subset=["unit"]).groupby("indicator_code")["unit"].nunique()
    mixed_units = {str(code): int(count) for code, count in unit_counts.items() if int(count) > 1}
    both_units = observations.dropna(subset=["unit", "response_unit"])
    unit_mismatches = int((both_units["unit"] != both_units["response_unit"]).sum())
    checks.append(
        _check(
            "units",
            "Original units are present and never silently mixed",
            not mixed_units and unit_mismatches == 0,
            (
                f"{len(mixed_units)} indicator(s) have mixed units; "
                f"{unit_mismatches} metadata/response unit mismatch row(s)"
                if mixed_units or unit_mismatches
                else "No indicator has mixed units"
            ),
            {
                "mixed_units": mixed_units,
                "response_unit_mismatches": unit_mismatches,
            },
            severity="FAIL" if mixed_units else "WARN",
        )
    )

    out_of_range = 0
    for period in observations["period"].dropna().astype(str):
        if not period_in_range(
            period, config.extraction.start_period, config.extraction.end_period
        ):
            out_of_range += 1
    checks.append(
        _check(
            "period_range",
            "Observations fall within the configured period range",
            out_of_range == 0,
            (
                f"{out_of_range} observation(s) outside "
                f"{config.extraction.start_period}:{config.extraction.end_period}"
                if out_of_range
                else f"All periods are within {config.extraction.start_period}:{config.extraction.end_period}"
            ),
            {"out_of_range": out_of_range},
        )
    )

    aggregate_rows = int((observations["entity_type"] == "aggregate").sum())
    aggregate_ok = config.extraction.include_aggregates or aggregate_rows == 0
    checks.append(
        _check(
            "aggregates",
            "Countries and aggregates remain distinguishable",
            aggregate_ok,
            (
                f"{aggregate_rows} aggregate row(s) present while include_aggregates is false"
                if not aggregate_ok
                else f"{aggregate_rows} aggregate row(s) present and flagged by entity_type"
            ),
            {"aggregate_rows": aggregate_rows},
        )
    )

    source_map = {
        str(row["indicator_code"]): str(row["source_id"])
        for row in bundle.indicators.to_dict("records")
        if row.get("indicator_code") and row.get("source_id")
    }
    source_mismatches = 0
    for row in observations[["indicator_code", "source_id"]].itertuples(index=False):
        expected_source = source_map.get(str(row.indicator_code))
        if expected_source is not None and expected_source != str(row.source_id):
            source_mismatches += 1
    checks.append(
        _check(
            "source_consistency",
            "Observation source IDs agree with indicator metadata",
            source_mismatches == 0,
            f"{source_mismatches} row(s) disagree with indicator metadata source_id",
            {"source_mismatches": source_mismatches},
        )
    )

    checks.append(
        _check(
            "observations_present",
            "The processed dataset contains observations",
            total_rows > 0,
            f"{total_rows} observation row(s) present",
            {"observations": total_rows},
            severity="WARN",
        )
    )

    if cleaning_stats is None:
        checks.append(
            _skip(
                "raw_processed_reconciliation",
                "No unexplained record loss occurred during transformation",
                "No cleaning statistics supplied (validate-only run)",
            )
        )
    else:
        raw_records = int(cleaning_stats.get("raw_records", 0))
        malformed = int(cleaning_stats.get("malformed_records", 0))
        duplicate_removed = int(cleaning_stats.get("duplicate_rows_removed", 0))
        cleaned_rows = int(cleaning_stats.get("observations", 0))
        reconciled = raw_records == cleaned_rows + malformed + duplicate_removed
        checks.append(
            _check(
                "raw_processed_reconciliation",
                "No unexplained record loss occurred during transformation",
                reconciled,
                (
                    f"raw={raw_records} == cleaned={cleaned_rows} + malformed={malformed} + "
                    f"duplicates_removed={duplicate_removed}"
                ),
                {
                    "raw_records": raw_records,
                    "cleaned_observations": cleaned_rows,
                    "malformed_records": malformed,
                    "duplicate_rows_removed": duplicate_removed,
                },
            )
        )

    has_fail = any(check.status == "FAIL" for check in checks)
    material_warn = any(
        check.status == "WARN" and check.check_id != "missing_observations" for check in checks
    )
    status = "FAILED" if has_fail else ("PARTIAL" if material_warn else "SUCCESS")
    summary = {
        "observations": total_rows,
        "missing_values": missing_values,
        "missing_rate": missing_rate,
        "duplicate_keys": duplicate_keys,
        "unmapped_indicators": len(unmapped_indicators),
        "unmapped_entities": len(unmapped_entities),
        "unknown_entity_rows": unknown_entity_rows,
        "indicators": int(observations["indicator_code"].nunique()),
        "entities": int(observations["country_code"].nunique()),
        "countries": int(
            observations.loc[observations["entity_type"] == "country", "country_code"].nunique()
        ),
        "aggregates": int(
            observations.loc[observations["entity_type"] == "aggregate", "country_code"].nunique()
        ),
        "period_min": (
            str(observations["period"].min()) if not observations["period"].dropna().empty else None
        ),
        "period_max": (
            str(observations["period"].max()) if not observations["period"].dropna().empty else None
        ),
        "out_of_range": out_of_range,
        "mixed_units": len(mixed_units),
        "response_unit_mismatches": unit_mismatches,
        "source_mismatches": source_mismatches,
        "requests_completed": extraction.requests_completed if extraction else None,
        "requests_failed": extraction.requests_failed if extraction else None,
        "pages_retrieved": extraction.pages_retrieved if extraction else None,
        "raw_records_retrieved": extraction.raw_records_retrieved if extraction else None,
        "failed_request_records_discarded": (
            extraction.failed_request_records_discarded if extraction else None
        ),
        "requested_indicators": plan.indicators_requested if plan else None,
        "requested_entities": plan.entities_requested if plan else None,
        "requested_sources": plan.sources_requested if plan else None,
    }
    return ValidationReport(
        checks=checks,
        summary=summary,
        status=status,
        passed=not has_fail,
    )
