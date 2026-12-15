"""Tests for observation normalization, metadata joins and duplicate handling."""

from __future__ import annotations

import pandas as pd
import pytest

from conftest import make_config, make_raw_observation
from worldbank_pipeline.data_cleaner import clean_observations
from worldbank_pipeline.exceptions import DuplicateObservationError


def test_numeric_parsing_preserves_nulls_and_zero(tmp_path, bundle):
    config = make_config(tmp_path)
    raw = [
        make_raw_observation(period="2020", value=0),
        make_raw_observation(period="2021", value=None),
        make_raw_observation(period="2022", value="12.5"),
        make_raw_observation(period="2023", value="1,234.5"),
        make_raw_observation(period="2024", value=""),
        make_raw_observation(period="2025", value="not-a-number"),
    ]
    result = clean_observations(raw, bundle, config, "run-1")
    frame = result.frame.set_index("period")
    assert frame.loc["2020", "value"] == 0.0
    assert pd.isna(frame.loc["2021", "value"])
    assert frame.loc["2022", "value"] == 12.5
    assert frame.loc["2023", "value"] == 1234.5
    assert pd.isna(frame.loc["2024", "value"])
    assert "2025" not in frame.index
    assert result.stats["raw_records"] == 6
    assert result.stats["malformed_records"] == 1
    assert result.stats["observations"] == 5
    assert result.stats["zero_values"] == 1
    assert result.stats["missing_values"] == 2


def test_period_strings_preserved_annual_monthly_quarterly(tmp_path, bundle):
    config = make_config(
        tmp_path,
        extraction={"start_period": "2012", "end_period": "2020"},
    )
    raw = [
        make_raw_observation(period="2020", value=1),
        make_raw_observation(period="2012M01", value=2),
        make_raw_observation(period="2013Q1", value=3),
        make_raw_observation(period="2013Q4", value=4),
    ]
    result = clean_observations(raw, bundle, config, "run-1")
    frame = result.frame.set_index("period")
    assert set(frame.index) == {"2020", "2012M01", "2013Q1", "2013Q4"}
    assert int(frame.loc["2020", "year"]) == 2020
    assert int(frame.loc["2012M01", "year"]) == 2012
    assert int(frame.loc["2013Q1", "year"]) == 2013
    assert result.stats["period_parse_failures"] == 0


def test_metadata_joins_and_aggregate_identification(tmp_path, bundle):
    config = make_config(
        tmp_path,
        extraction={"countries": ["CHL", "WLD"], "include_aggregates": True},
    )
    raw = [
        make_raw_observation(
            source_id="2",
            indicator_code="NY.GDP.MKTP.CD",
            country_id="CL",
            country_iso3="CHL",
            period="2020",
            value=10,
            unit="USD",
            obs_status="E",
            decimal=0,
            footnote="Estimated",
        ),
        make_raw_observation(
            source_id="2",
            indicator_code="NY.GDP.MKTP.CD",
            country_id="1W",
            country_name="World",
            country_iso3="WLD",
            period="2020",
            value=100,
        ),
        make_raw_observation(
            source_id="57",
            indicator_code="EN.TEST.MT",
            country_id="CL",
            country_iso3="CHL",
            period="2020",
            value=5,
        ),
    ]
    result = clean_observations(raw, bundle, config, "run-1")
    frame = result.frame
    chile = frame[
        (frame["country_code"] == "CHL") & (frame["indicator_code"] == "NY.GDP.MKTP.CD")
    ].iloc[0]
    assert chile["country_iso2"] == "CL"
    assert chile["country_iso3"] == "CHL"
    assert chile["country_name"] == "Chile"
    assert chile["entity_type"] == "country"
    assert chile["indicator_name"] == "GDP (current US$)"
    # Metadata unit is empty, so the response unit is used as the unit and retained.
    assert chile["unit"] == "USD"
    assert chile["response_unit"] == "USD"
    assert chile["obs_status"] == "E"
    assert int(chile["decimal"]) == 0
    assert chile["footnote"] == "Estimated"
    assert chile["source_last_updated"] == "2026-01-15"
    assert chile["extracted_at"] == "2026-01-16T00:00:00+00:00"
    assert chile["run_id"] == "run-1"
    assert int(chile["request_index"]) == 1
    assert int(chile["raw_page"]) == 1

    world = frame[frame["country_code"] == "WLD"].iloc[0]
    assert world["country_iso2"] == "1W"
    assert pd.isna(world["country_iso3"])
    assert world["country_name"] == "World"
    assert world["entity_type"] == "aggregate"
    assert result.stats["aggregates_in_output"] == 1

    emissions = frame[frame["indicator_code"] == "EN.TEST.MT"].iloc[0]
    assert emissions["unit"] == "metric tons"
    assert pd.isna(emissions["response_unit"])
    assert emissions["source_id"] == "57"


def test_unmapped_indicator_and_entity_are_flagged_not_silently_dropped(tmp_path, bundle):
    config = make_config(tmp_path)
    raw = [
        make_raw_observation(
            indicator_code="UNKNOWN.IND",
            indicator_name="Unknown indicator",
            country_id="ZZ",
            country_name="Unknownland",
            country_iso3="ZZZ",
            period="2020",
            value=1,
        )
    ]
    result = clean_observations(raw, bundle, config, "run-1")
    assert len(result.frame) == 1
    row = result.frame.iloc[0]
    assert row["indicator_code"] == "UNKNOWN.IND"
    assert row["indicator_name"] == "Unknown indicator"
    assert row["country_code"] == "ZZZ"
    assert row["entity_type"] == "unknown"
    assert row["country_name"] == "Unknownland"
    assert result.stats["unmapped_indicator_records"] == 1
    assert result.stats["unmapped_entity_records"] == 1


def test_source_id_mismatch_recorded(tmp_path, bundle):
    config = make_config(tmp_path, extraction={"indicators": ["EN.TEST.MT"]})
    raw = [make_raw_observation(source_id="2", indicator_code="EN.TEST.MT", value=1)]
    result = clean_observations(raw, bundle, config, "run-1")
    assert result.stats["source_id_mismatch_records"] == 1


def test_identical_duplicates_are_removed(tmp_path, bundle):
    config = make_config(tmp_path)
    raw = [
        make_raw_observation(period="2020", value=10, request_index=1, page=1),
        make_raw_observation(period="2020", value=10, request_index=1, page=2),
    ]
    result = clean_observations(raw, bundle, config, "run-1")
    assert len(result.frame) == 1
    assert result.stats["duplicate_identical_rows_removed"] == 1
    assert result.stats["duplicate_conflict_keys"] == 0
    assert result.stats["duplicate_rows_removed"] == 1


def test_conflicting_duplicates_fail_by_default(tmp_path, bundle):
    config = make_config(tmp_path)
    raw = [
        make_raw_observation(period="2020", value=10),
        make_raw_observation(period="2020", value=11),
    ]
    with pytest.raises(DuplicateObservationError, match="Conflicting duplicate") as exc_info:
        clean_observations(raw, bundle, config, "run-1")
    assert exc_info.value.conflicts
    assert exc_info.value.conflicts[0]["key"] == ["2", "CHL", "NY.GDP.MKTP.CD", "2020"]


def test_conflicting_duplicates_warn_and_keep_first_when_configured(tmp_path, bundle):
    config = make_config(
        tmp_path,
        quality={"fail_on_unexpected_duplicates": False},
    )
    raw = [
        make_raw_observation(period="2020", value=10, request_index=1),
        make_raw_observation(period="2020", value=11, request_index=2),
    ]
    result = clean_observations(raw, bundle, config, "run-1")
    assert len(result.frame) == 1
    assert result.frame.iloc[0]["value"] == 10.0
    assert result.stats["duplicate_conflict_keys"] == 1
    assert result.stats["duplicate_conflict_rows_removed"] == 1


def test_obs_status_and_footnote_empty_values_become_null(tmp_path, bundle):
    config = make_config(tmp_path)
    raw = [
        make_raw_observation(period="2020", value=1, obs_status="", footnote=""),
    ]
    result = clean_observations(raw, bundle, config, "run-1")
    row = result.frame.iloc[0]
    assert pd.isna(row["obs_status"])
    assert pd.isna(row["footnote"])


def test_clean_empty_input_returns_documented_empty_frame(tmp_path, bundle):
    config = make_config(tmp_path)
    result = clean_observations([], bundle, config, "run-1")
    assert result.frame.empty
    assert list(result.frame.columns) == [
        "source_id",
        "country_code",
        "country_iso2",
        "country_iso3",
        "country_name",
        "entity_type",
        "indicator_code",
        "indicator_name",
        "period",
        "year",
        "value",
        "unit",
        "response_unit",
        "obs_status",
        "decimal",
        "footnote",
        "source_last_updated",
        "extracted_at",
        "run_id",
        "request_index",
        "raw_page",
    ]
    assert result.stats["observations"] == 0


def test_malformed_missing_fields_are_rejected(tmp_path, bundle):
    config = make_config(tmp_path)
    raw = [
        make_raw_observation(period="2020", value=1, record_overrides={"date": None}),
        make_raw_observation(
            period="2020",
            value=1,
            record_overrides={"indicator": {"id": None, "value": "missing"}},
        ),
    ]
    result = clean_observations(raw, bundle, config, "run-1")
    assert result.frame.empty
    assert result.stats["malformed_records"] == 2
    assert result.stats["observations"] == 0


def test_period_with_invalid_format_is_kept_and_year_null(tmp_path, bundle):
    config = make_config(tmp_path)
    raw = [make_raw_observation(period="2020X", value=1)]
    result = clean_observations(raw, bundle, config, "run-1")
    row = result.frame.iloc[0]
    assert row["period"] == "2020X"
    assert pd.isna(row["year"])
    assert result.stats["period_parse_failures"] == 1
