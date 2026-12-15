"""Tests for observation request execution, raw archiving and failure handling."""

from __future__ import annotations

import json

from conftest import FakeClient, make_config
from worldbank_pipeline.observation_extractor import ObservationExtractor
from worldbank_pipeline.raw_storage import RawArchive
from worldbank_pipeline.request_builder import build_plan


def single_record_payload(country_id="CL", country_iso3="CHL", date="2020", value=10.0):
    return [
        {
            "page": 1,
            "pages": 1,
            "per_page": 1000,
            "total": 1,
            "sourceid": "2",
            "lastupdated": "2026-01-15",
        },
        [
            {
                "indicator": {"id": "NY.GDP.MKTP.CD", "value": "GDP (current US$)"},
                "country": {"id": country_id, "value": "Chile"},
                "countryiso3code": country_iso3,
                "date": date,
                "value": value,
                "unit": "",
                "obs_status": "",
                "decimal": 0,
            }
        ],
    ]


def test_observation_extractor_retrieves_pages_and_archives_raw(tmp_path, bundle, fixtures_dir):
    page1 = json.loads((fixtures_dir / "api_page_two.json").read_text())
    page2 = json.loads((fixtures_dir / "api_page_two_second.json").read_text())

    def handler(endpoint, params):
        return page2 if params.get("page") == 2 else page1

    config = make_config(
        tmp_path,
        extraction={
            "countries": ["CHL"],
            "indicators": ["NY.GDP.MKTP.CD"],
            "start_period": "2020",
            "end_period": "2021",
        },
    )
    plan = build_plan(config, bundle)
    run_id = "obs-run-1"
    raw_archive = RawArchive(config.paths, run_id)
    client = FakeClient(handler)
    result = ObservationExtractor(client, raw_archive, config, run_id).extract(plan)
    assert result.status == "success"
    assert result.requests_completed == 1
    assert result.requests_failed == 0
    assert result.pages_retrieved == 2
    assert result.raw_records_retrieved == 4
    request_result = result.request_results[0]
    assert request_result.status == "success"
    assert request_result.pages_expected == 2
    assert request_result.pages_retrieved == 2
    assert request_result.expected_total == 4
    assert request_result.records_retrieved == 4
    assert request_result.error is None
    assert len(request_result.page_metadata) == 2
    assert request_result.page_metadata[0]["page"] == 1
    assert request_result.page_metadata[1]["page"] == 2

    assert len(result.raw_observations) == 4
    first = result.raw_observations[0]
    assert first.source_id == "2"
    assert first.request_index == 1
    assert first.page == 1
    assert first.source_last_updated == "2026-01-15"
    assert first.record["date"] in {"2020", "2021"}

    request_dir = config.paths.raw_observations_dir / run_id / "source-2" / "request-0001"
    raw_page1 = request_dir / "page-0001.json"
    raw_page2 = request_dir / "page-0002.json"
    request_info = request_dir / "request.json"
    assert raw_page1.exists()
    assert raw_page2.exists()
    assert request_info.exists()
    assert json.loads(raw_page1.read_text()) == page1
    assert json.loads(raw_page2.read_text()) == page2
    info = json.loads(request_info.read_text())
    assert info["source_id"] == "2"
    assert info["request_index"] == 1
    assert info["params"]["source"] == "2"
    assert "url" in info
    assert len(request_result.raw_files) == 3
    assert result.successful_scopes == [
        {
            "source_id": "2",
            "country_codes": ["CHL"],
            "indicator_codes": ["NY.GDP.MKTP.CD"],
            "start_period": "2020",
            "end_period": "2021",
        }
    ]


def test_observation_extractor_partial_page_failure_discards_request_records(
    tmp_path, bundle, fixtures_dir
):
    page1 = json.loads((fixtures_dir / "api_page_two.json").read_text())

    def handler(endpoint, params):
        if params.get("page") == 2:
            raise RuntimeError("page 2 exploded")
        return page1

    config = make_config(tmp_path)
    plan = build_plan(config, bundle)
    run_id = "obs-run-partial-page"
    raw_archive = RawArchive(config.paths, run_id)
    result = ObservationExtractor(FakeClient(handler), raw_archive, config, run_id).extract(plan)
    assert result.status == "failed"
    assert result.requests_completed == 0
    assert result.requests_failed == 1
    request_result = result.request_results[0]
    assert request_result.status == "failed"
    assert request_result.pages_retrieved == 1
    assert request_result.records_retrieved == 2
    assert request_result.partial_records_discarded == 2
    assert "page 2 exploded" in (request_result.error or "")
    assert result.raw_observations == []
    assert result.raw_records_retrieved == 0
    assert result.failed_request_records_discarded == 2
    # Page 1 was archived before page 2 failed.
    assert (
        config.paths.raw_observations_dir / run_id / "source-2" / "request-0001" / "page-0001.json"
    ).exists()
    assert not (
        config.paths.raw_observations_dir / run_id / "source-2" / "request-0001" / "page-0002.json"
    ).exists()


def test_observation_extractor_partial_across_sources(tmp_path, bundle):
    def handler(endpoint, params):
        if "EN.TEST.MT" in endpoint:
            raise RuntimeError("source 57 unavailable")
        return single_record_payload()

    config = make_config(
        tmp_path,
        extraction={
            "countries": ["CHL"],
            "indicators": ["NY.GDP.MKTP.CD", "EN.TEST.MT"],
            "start_period": "2020",
            "end_period": "2020",
        },
    )
    plan = build_plan(config, bundle)
    assert len(plan.requests) == 2
    run_id = "obs-run-source-partial"
    raw_archive = RawArchive(config.paths, run_id)
    result = ObservationExtractor(FakeClient(handler), raw_archive, config, run_id).extract(plan)
    assert result.status == "partial"
    assert result.requests_completed == 1
    assert result.requests_failed == 1
    assert result.pages_retrieved == 1
    assert result.raw_records_retrieved == 1
    assert len(result.raw_observations) == 1
    assert result.raw_observations[0].source_id == "2"
    assert len(result.successful_scopes) == 1
    assert result.successful_scopes[0]["source_id"] == "2"
    failed = [item for item in result.request_results if item.status == "failed"]
    assert len(failed) == 1
    assert failed[0].request.source_id == "57"
    assert "source 57 unavailable" in (failed[0].error or "")


def test_observation_extractor_empty_result_is_successful_but_empty(tmp_path, bundle, fixtures_dir):
    empty = json.loads((fixtures_dir / "empty_result.json").read_text())
    config = make_config(tmp_path)
    plan = build_plan(config, bundle)
    run_id = "obs-run-empty"
    result = ObservationExtractor(
        FakeClient(lambda endpoint, params: empty), RawArchive(config.paths, run_id), config, run_id
    ).extract(plan)
    assert result.status == "success"
    assert result.requests_completed == 1
    assert result.raw_records_retrieved == 0
    assert result.raw_observations == []
    assert len(result.successful_scopes) == 1
    assert result.request_results[0].expected_total == 0
