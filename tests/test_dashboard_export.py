"""Tests for the static dashboard JSON export (no live API access)."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from conftest import make_config
from worldbank_pipeline.cli import main
from worldbank_pipeline.config import AppConfig
from worldbank_pipeline.dashboard_export import (
    DISPLAY_INDICATORS,
    build_dashboard_payload,
    write_dashboard_payload,
)
from worldbank_pipeline.exceptions import StorageError
from worldbank_pipeline.processed_storage import ProcessedStore
from worldbank_pipeline.schemas import enforce_dtypes


def observation_rows() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    values = {
        ("CHL", "NY.GDP.MKTP.CD", 2020): 252_000_000_000.0,
        ("CHL", "NY.GDP.MKTP.CD", 2021): 317_000_000_000.0,
        ("ARG", "NY.GDP.MKTP.CD", 2020): 385_000_000_000.0,
        ("ARG", "NY.GDP.MKTP.CD", 2021): None,
        ("CHL", "SP.POP.TOTL", 2020): 19_500_000.0,
        ("CHL", "SP.POP.TOTL", 2021): 19_600_000.0,
        ("ARG", "SP.POP.TOTL", 2020): 45_800_000.0,
        ("ARG", "SP.POP.TOTL", 2021): 45_900_000.0,
    }
    for (country, indicator, year), value in values.items():
        rows.append(
            {
                "source_id": "2",
                "country_code": country,
                "country_iso2": "CL" if country == "CHL" else "AR",
                "country_iso3": country,
                "country_name": "Chile" if country == "CHL" else "Argentina",
                "entity_type": "country",
                "indicator_code": indicator,
                "indicator_name": indicator,
                "period": str(year),
                "year": year,
                "value": value,
                "unit": None,
                "response_unit": None,
                "obs_status": None,
                "decimal": 0,
                "footnote": None,
                "source_last_updated": "2026-01-15",
                "extracted_at": "2026-02-01T00:00:00+00:00",
                "run_id": "2026-02-01T000000Z_testtest",
                "request_index": 1,
                "raw_page": 1,
            }
        )
    return rows


@pytest.fixture
def project(tmp_path: Path) -> tuple[AppConfig, ProcessedStore]:
    config = make_config(
        tmp_path,
        extraction={
            "countries": ["CHL", "ARG"],
            "indicators": ["NY.GDP.MKTP.CD", "SP.POP.TOTL"],
            "start_period": "2020",
            "end_period": "2021",
        },
    )
    config.paths.ensure_directories()
    store = ProcessedStore(config)
    store.write_observations(enforce_dtypes(pd.DataFrame(observation_rows()), "observations"))
    return config, store


def test_payload_preserves_nulls_and_country_order(
    project: tuple[AppConfig, ProcessedStore],
) -> None:
    config, _ = project
    payload = build_dashboard_payload(config)

    assert payload["meta"]["period_start"] == 2020
    assert payload["meta"]["period_end"] == 2021
    assert payload["meta"]["null_count"] == 1
    assert [country["code"] for country in payload["countries"]] == ["CHL", "ARG"]

    gdp = payload["series"]["NY.GDP.MKTP.CD"]
    assert [row["year"] for row in gdp] == [2020, 2021]
    assert gdp[1]["ARG"] is None
    assert gdp[1]["CHL"] == pytest.approx(317_000_000_000.0)

    stats = payload["stats"]["NY.GDP.MKTP.CD"]["ARG"]
    assert stats["points"] == 1
    assert stats["latest_year"] == 2020


def test_indicator_display_metadata_is_required(project: tuple[AppConfig, ProcessedStore]) -> None:
    config, store = project
    rows = observation_rows()
    rows[0]["indicator_code"] = "XX.UNKNOWN.INDICATOR"
    store.write_observations(enforce_dtypes(pd.DataFrame(rows), "observations"))

    with pytest.raises(StorageError, match="No dashboard display metadata"):
        build_dashboard_payload(config)


def test_every_dashboard_indicator_has_a_unit_and_format() -> None:
    for code, display in DISPLAY_INDICATORS.items():
        assert display["unit"], code
        assert display["format"], code


def test_configured_country_without_data_is_warned_about(
    project: tuple[AppConfig, ProcessedStore],
) -> None:
    config, _ = project
    rows = [row for row in observation_rows() if row["country_code"] != "ARG"]
    ProcessedStore(config).write_observations(enforce_dtypes(pd.DataFrame(rows), "observations"))

    payload = build_dashboard_payload(config)

    assert [country["code"] for country in payload["countries"]] == ["CHL"]
    assert any("ARG" in warning for warning in payload["meta"]["warnings"])


def test_payload_is_deterministic_and_written_atomically(
    project: tuple[AppConfig, ProcessedStore], tmp_path: Path
) -> None:
    config, _ = project

    first = build_dashboard_payload(config)
    second = build_dashboard_payload(config)
    assert first == second
    assert first["meta"]["generated_at"] == first["meta"]["extracted_at"]

    target_a = tmp_path / "a" / "dashboard.json"
    target_b = tmp_path / "b" / "dashboard.json"
    write_dashboard_payload(config, target_a)
    write_dashboard_payload(config, target_b)
    assert target_a.read_bytes() == target_b.read_bytes()
    assert target_a.read_text(encoding="utf-8").endswith("\n")


def test_cli_export_dashboard_command(
    project: tuple[AppConfig, ProcessedStore], tmp_path: Path
) -> None:
    config, _ = project
    target = tmp_path / "cli-dashboard.json"

    exit_code = main(
        ["export-dashboard", "--config", str(config.config_path), "--out", str(target)]
    )

    assert exit_code == 0
    assert target.exists()
    assert '"series"' in target.read_text(encoding="utf-8")
