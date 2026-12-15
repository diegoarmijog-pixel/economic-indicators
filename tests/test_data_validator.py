"""Tests for data-quality validation and SUCCESS/PARTIAL/FAILED classification."""

from __future__ import annotations

import pandas as pd

from conftest import (
    make_bundle,
    make_config,
    make_raw_observation,
    make_request_result,
)
from worldbank_pipeline.data_cleaner import clean_observations
from worldbank_pipeline.data_validator import validate_observations
from worldbank_pipeline.observation_extractor import ExtractionResult


def clean_frame(tmp_path, raw, *, extraction_overrides=None, quality=None):
    bundle = make_bundle()
    config = make_config(
        tmp_path,
        extraction=extraction_overrides or {},
        quality=quality or {},
    )
    result = clean_observations(raw, bundle, config, "run-1")
    return result, bundle, config


def make_extraction(results):
    return ExtractionResult(
        request_results=results,
        raw_observations=[],
        successful_scopes=[],
    )


def check_by_id(report, check_id):
    return next(check for check in report.checks if check.check_id == check_id)


def test_successful_validation_all_checks_pass(tmp_path, bundle):
    config = make_config(tmp_path)
    raw = [
        make_raw_observation(period="2020", value=10),
        make_raw_observation(period="2021", value=11),
    ]
    cleaned = clean_observations(raw, bundle, config, "run-1")
    extraction = make_extraction(
        [
            make_request_result(
                status="success",
                pages_expected=1,
                pages_retrieved=1,
                expected_total=2,
                records_retrieved=2,
            )
        ]
    )
    report = validate_observations(
        cleaned.frame,
        bundle,
        config,
        extraction=extraction,
        cleaning_stats=cleaned.stats,
    )
    assert report.passed is True
    assert report.status == "SUCCESS"
    assert all(check.status == "PASS" for check in report.checks), [
        (check.check_id, check.status, check.details)
        for check in report.checks
        if check.status != "PASS"
    ]
    assert report.summary["observations"] == 2
    assert report.summary["missing_values"] == 0
    assert report.summary["duplicate_keys"] == 0
    assert report.summary["unmapped_indicators"] == 0
    assert report.summary["unmapped_entities"] == 0
    assert report.summary["requests_completed"] == 1


def test_missing_values_warn_without_failing_run(tmp_path, bundle):
    config = make_config(tmp_path)
    raw = [make_raw_observation(period="2020", value=None)]
    cleaned = clean_observations(raw, bundle, config, "run-1")
    extraction = make_extraction([make_request_result(expected_total=1, records_retrieved=1)])
    report = validate_observations(
        cleaned.frame, bundle, config, extraction=extraction, cleaning_stats=cleaned.stats
    )
    missing = check_by_id(report, "missing_observations")
    assert missing.status == "WARN"
    assert report.summary["missing_values"] == 1
    assert report.passed is True
    assert report.status == "SUCCESS"


def test_partial_request_failure_is_partial_and_passes(tmp_path, bundle):
    config = make_config(tmp_path)
    raw = [make_raw_observation(period="2020", value=10)]
    cleaned = clean_observations(raw, bundle, config, "run-1")
    extraction = make_extraction(
        [
            make_request_result(
                index=1, source_id="2", status="success", expected_total=1, records_retrieved=1
            ),
            make_request_result(
                index=2,
                source_id="57",
                status="failed",
                expected_total=None,
                records_retrieved=0,
                error="boom",
            ),
        ]
    )
    report = validate_observations(
        cleaned.frame, bundle, config, extraction=extraction, cleaning_stats=cleaned.stats
    )
    request_check = check_by_id(report, "request_success")
    assert request_check.status == "WARN"
    assert request_check.metrics["requests_failed"] == 1
    assert report.passed is True
    assert report.status == "PARTIAL"


def test_all_requests_failed_is_failed(tmp_path, bundle):
    config = make_config(tmp_path)
    cleaned = clean_observations([], bundle, config, "run-1")
    extraction = make_extraction(
        [
            make_request_result(
                status="failed", records_retrieved=0, expected_total=None, error="down"
            )
        ]
    )
    report = validate_observations(
        cleaned.frame, bundle, config, extraction=extraction, cleaning_stats=cleaned.stats
    )
    assert check_by_id(report, "request_success").status == "FAIL"
    assert report.passed is False
    assert report.status == "FAILED"


def test_pagination_mismatch_fails(tmp_path, bundle):
    config = make_config(tmp_path)
    raw = [make_raw_observation(period="2020", value=1)]
    cleaned = clean_observations(raw, bundle, config, "run-1")
    extraction = make_extraction(
        [
            make_request_result(
                pages_expected=2,
                pages_retrieved=1,
                expected_total=1,
                records_retrieved=1,
            )
        ]
    )
    report = validate_observations(
        cleaned.frame, bundle, config, extraction=extraction, cleaning_stats=cleaned.stats
    )
    pagination = check_by_id(report, "pagination_completeness")
    assert pagination.status == "FAIL"
    assert pagination.metrics["problems"]
    assert report.status == "FAILED"


def test_duplicate_keys_fail(tmp_path, bundle):
    config = make_config(tmp_path)
    raw = [make_raw_observation(period="2020", value=1)]
    cleaned = clean_observations(raw, bundle, config, "run-1")
    duplicated = pd.concat([cleaned.frame, cleaned.frame], ignore_index=True)
    report = validate_observations(duplicated, bundle, config)
    duplicate = check_by_id(report, "duplicate_keys")
    assert duplicate.status == "FAIL"
    assert duplicate.metrics["duplicate_keys"] == 2
    assert report.passed is False


def test_unmapped_indicator_fails_or_warns_by_config(tmp_path, bundle):
    config = make_config(tmp_path)
    raw = [make_raw_observation(period="2020", value=1)]
    cleaned = clean_observations(raw, bundle, config, "run-1")
    frame = cleaned.frame.copy()
    frame.loc[0, "indicator_code"] = "UNKNOWN.CODE"
    report = validate_observations(frame, bundle, config)
    assert check_by_id(report, "indicator_mapping").status == "FAIL"
    assert report.status == "FAILED"

    warn_config = make_config(
        tmp_path,
        quality={"fail_on_unmapped_indicator": False},
        name="warn.yaml",
    )
    warn_report = validate_observations(frame, bundle, warn_config)
    assert check_by_id(warn_report, "indicator_mapping").status == "WARN"
    assert warn_report.passed is True
    assert warn_report.status == "PARTIAL"


def test_unmapped_entity_fails(tmp_path, bundle):
    config = make_config(tmp_path)
    raw = [make_raw_observation(period="2020", value=1)]
    cleaned = clean_observations(raw, bundle, config, "run-1")
    frame = cleaned.frame.copy()
    frame.loc[0, "country_code"] = "ZZZ"
    frame.loc[0, "entity_type"] = "unknown"
    report = validate_observations(frame, bundle, config)
    check = check_by_id(report, "entity_mapping")
    assert check.status == "FAIL"
    assert "ZZZ" in check.metrics["unmapped_entities"]
    assert report.status == "FAILED"


def test_period_outside_requested_range_fails(tmp_path, bundle):
    config = make_config(tmp_path)
    raw = [make_raw_observation(period="2010", value=1)]
    cleaned = clean_observations(raw, bundle, config, "run-1")
    report = validate_observations(cleaned.frame, bundle, config)
    period_check = check_by_id(report, "period_range")
    assert period_check.status == "FAIL"
    assert period_check.metrics["out_of_range"] == 1


def test_invalid_period_and_types_fail(tmp_path, bundle):
    config = make_config(tmp_path)
    raw = [make_raw_observation(period="2020", value=1)]
    cleaned = clean_observations(raw, bundle, config, "run-1")
    frame = cleaned.frame.copy()
    frame.loc[0, "period"] = "2020X"
    report = validate_observations(frame, bundle, config)
    assert check_by_id(report, "data_types").status == "FAIL"


def test_mixed_units_fail(tmp_path, bundle):
    config = make_config(
        tmp_path,
        extraction={"countries": ["CHL", "ARG"]},
    )
    raw = [
        make_raw_observation(
            country_id="CL", country_iso3="CHL", period="2020", value=1, unit="USD"
        ),
        make_raw_observation(
            country_id="AR", country_iso3="ARG", period="2020", value=2, unit="EUR"
        ),
    ]
    cleaned = clean_observations(raw, bundle, config, "run-1")
    report = validate_observations(cleaned.frame, bundle, config)
    units = check_by_id(report, "units")
    assert units.status == "FAIL"
    assert units.metrics["mixed_units"]["NY.GDP.MKTP.CD"] == 2


def test_response_unit_mismatch_warns(tmp_path, bundle):
    config = make_config(tmp_path)
    raw = [make_raw_observation(period="2020", value=1, unit="USD")]
    cleaned = clean_observations(raw, bundle, config, "run-1")
    frame = cleaned.frame.copy()
    frame.loc[0, "unit"] = "EUR"
    frame.loc[0, "response_unit"] = "USD"
    report = validate_observations(frame, bundle, config)
    units = check_by_id(report, "units")
    assert units.status == "WARN"
    assert units.metrics["response_unit_mismatches"] == 1
    assert report.status == "PARTIAL"


def test_aggregate_present_when_disabled_fails(tmp_path, bundle):
    config = make_config(tmp_path, extraction={"include_aggregates": False})
    raw = [make_raw_observation(period="2020", value=1)]
    cleaned = clean_observations(raw, bundle, config, "run-1")
    frame = cleaned.frame.copy()
    frame.loc[0, "entity_type"] = "aggregate"
    report = validate_observations(frame, bundle, config)
    assert check_by_id(report, "aggregates").status == "FAIL"


def test_malformed_records_and_record_count_mismatch_fail(tmp_path, bundle):
    config = make_config(tmp_path)
    raw = [make_raw_observation(period="2020", value=1)]
    cleaned = clean_observations(raw, bundle, config, "run-1")
    stats = dict(cleaned.stats)
    stats["malformed_records"] = 1
    report = validate_observations(cleaned.frame, bundle, config, cleaning_stats=stats)
    assert check_by_id(report, "response_parsing").status == "FAIL"
    assert check_by_id(report, "record_counts").status == "FAIL"
    assert check_by_id(report, "raw_processed_reconciliation").status == "FAIL"


def test_validate_only_skips_extraction_and_reconciliation_checks(tmp_path, bundle):
    config = make_config(tmp_path)
    raw = [make_raw_observation(period="2020", value=1)]
    cleaned = clean_observations(raw, bundle, config, "run-1")
    report = validate_observations(cleaned.frame, bundle, config)
    for check_id in (
        "request_success",
        "pagination_completeness",
        "response_parsing",
        "record_counts",
        "raw_processed_reconciliation",
    ):
        assert check_by_id(report, check_id).status == "SKIP"
    assert report.passed is True
    assert report.status == "SUCCESS"


def test_schema_missing_column_fails(tmp_path, bundle):
    config = make_config(tmp_path)
    raw = [make_raw_observation(period="2020", value=1)]
    cleaned = clean_observations(raw, bundle, config, "run-1")
    frame = cleaned.frame.drop(columns=["footnote"])
    report = validate_observations(frame, bundle, config)
    assert check_by_id(report, "schema").status == "FAIL"
    assert "footnote" in check_by_id(report, "schema").metrics["missing_columns"]
