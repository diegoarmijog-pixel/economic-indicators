"""End-to-end orchestration tests using in-memory API responses (no live API)."""

from __future__ import annotations

import json

import pandas as pd

import worldbank_pipeline.pipeline as pipeline_module
from conftest import (
    FakeClient,
    make_bundle,
    make_config,
    make_raw_observation,
    metadata_payloads,
)
from worldbank_pipeline.data_cleaner import clean_observations
from worldbank_pipeline.pipeline import Pipeline
from worldbank_pipeline.processed_storage import ProcessedStore


def preload_metadata(config):
    bundle = make_bundle()
    store = ProcessedStore(config)
    store.write_metadata_tables(bundle.to_frames())
    store.write_metadata_snapshot(bundle.snapshot)
    return bundle


def observation_payload(records, source_id="2", last_updated="2026-01-15"):
    return [
        {
            "page": 1,
            "pages": 1,
            "per_page": 1000,
            "total": len(records),
            "sourceid": source_id,
            "lastupdated": last_updated,
        },
        records,
    ]


def patch_client(monkeypatch, handler):
    fake = FakeClient(handler)
    monkeypatch.setattr(pipeline_module, "WorldBankClient", lambda config: fake)
    return fake


def test_full_run_writes_outputs_reports_and_provenance(tmp_path, monkeypatch):
    payloads = metadata_payloads()
    success_payload = observation_payload(
        [
            make_raw_observation(period="2020", value=10.0).record,
            make_raw_observation(period="2021", value=11.0).record,
        ]
    )

    def handler(endpoint, params):
        if endpoint in payloads:
            pages = payloads[endpoint]
            return pages[int(params.get("page", 1)) - 1]
        assert endpoint == "/country/CHL/indicator/NY.GDP.MKTP.CD"
        assert params["source"] == "2"
        assert params["date"] == "2020:2021"
        assert params["format"] == "json"
        return success_payload

    patch_client(monkeypatch, handler)
    config = make_config(
        tmp_path,
        extraction={
            "countries": ["CHL"],
            "indicators": ["NY.GDP.MKTP.CD"],
            "start_period": "2020",
            "end_period": "2021",
        },
    )
    result = Pipeline(config).run()

    assert result.status == "SUCCESS"
    assert result.exit_code == 0
    assert result.command == "run"
    manifest_path = tmp_path / result.manifest_path
    report_text_path = tmp_path / result.report_text
    report_json_path = tmp_path / result.report_json
    assert manifest_path.exists()
    assert report_text_path.exists()
    assert report_json_path.exists()

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["run_id"] == result.run_id
    assert manifest["status"] == "SUCCESS"
    assert manifest["command"] == "run"
    assert manifest["config_yaml"] == (tmp_path / "config" / "extraction_config.yaml").read_text(
        encoding="utf-8"
    )
    assert manifest["config_sha256"] == config.config_sha256
    assert manifest["metadata"]["refreshed"] is True
    assert manifest["scope"]["sources_requested"] == 1
    assert manifest["scope"]["entities_requested"] == 1
    assert manifest["scope"]["indicators_requested"] == 1
    assert manifest["requests"]["requests_completed"] == 1
    assert manifest["requests"]["requests_failed"] == 0
    assert manifest["requests"]["pages_retrieved"] == 1
    assert manifest["requests"]["raw_records_retrieved"] == 2
    assert manifest["cleaning"]["observations"] == 2
    assert manifest["processed"]["observations"] == 2
    assert manifest["processed"]["parquet_created"] is True
    assert manifest["raw_archive"]["created"] is True
    assert manifest["raw_archive"]["metadata_files"] == 8
    assert manifest["raw_archive"]["observation_json_pages"] == 1
    assert manifest["validation"]["status"] == "SUCCESS"
    assert manifest["validation"]["passed"] is True
    assert manifest["validation"]["summary"]["observations"] == 2
    assert manifest["validation"]["summary"]["requests_completed"] == 1
    assert manifest["validation"]["summary"]["requests_failed"] == 0
    assert all(check["status"] == "PASS" for check in manifest["validation"]["checks"])
    assert manifest["errors"] == []

    # Processed contract files.
    processed_dir = tmp_path / "data" / "processed"
    for table in (
        "sources",
        "countries",
        "indicators",
        "topics",
        "regions",
        "classifications",
        "indicator_topics",
        "observations",
    ):
        assert (processed_dir / f"{table}.parquet").exists()
        assert (tmp_path / "data" / "exports" / f"{table}.csv").exists()
    observations = pd.read_parquet(processed_dir / "observations.parquet")
    assert len(observations) == 2
    assert sorted(observations["period"]) == ["2020", "2021"]
    assert sorted(observations["value"]) == [10.0, 11.0]
    assert set(observations["run_id"]) == {result.run_id}
    assert pd.read_csv(tmp_path / "data" / "exports" / "observations.csv").shape[0] == 2

    # Data dictionary provenance.
    dictionary = json.loads((processed_dir / "data_dictionary.json").read_text(encoding="utf-8"))
    assert dictionary["provenance"]["run_id"] == result.run_id
    assert dictionary["provenance"]["api"]["version"] == "v2"
    assert dictionary["provenance"]["requested_period"] == {"start": "2020", "end": "2021"}
    assert dictionary["provenance"]["sources"] == [{"source_id": "2"}]
    assert dictionary["provenance"]["indicators"][0]["indicator_code"] == "NY.GDP.MKTP.CD"
    assert dictionary["tables"]["observations"]["row_count"] == 2

    # Raw archive layout and byte-level JSON content.
    raw_metadata = tmp_path / "data" / "raw" / "metadata" / result.run_id
    assert (raw_metadata / "sources" / "page-0001.json").exists()
    assert (raw_metadata / "indicators" / "page-0001.json").exists()
    assert (raw_metadata / "indicators" / "page-0002.json").exists()
    indicator_page1 = json.loads(
        (raw_metadata / "indicators" / "page-0001.json").read_text(encoding="utf-8")
    )
    assert indicator_page1 == payloads["/indicator"][0]
    raw_observation = (
        tmp_path
        / "data"
        / "raw"
        / "observations"
        / result.run_id
        / "source-2"
        / "request-0001"
        / "page-0001.json"
    )
    assert json.loads(raw_observation.read_text(encoding="utf-8")) == success_payload
    request_info = json.loads((raw_observation.parent / "request.json").read_text(encoding="utf-8"))
    assert request_info["source_id"] == "2"
    assert request_info["params"]["source"] == "2"
    assert request_info["request_index"] == 1

    # Text report is derived from actual manifest values.
    report_text = report_text_path.read_text(encoding="utf-8")
    assert f"Run ID: {result.run_id}" in report_text
    assert "Status: SUCCESS" in report_text
    assert "Sources requested: 1" in report_text
    assert "Entities requested: 1" in report_text
    assert "Indicators requested: 1" in report_text
    assert "Requested period: 2020 to 2021" in report_text
    assert "Requests completed: 1" in report_text
    assert "Requests failed: 0" in report_text
    assert "Pages retrieved: 1" in report_text
    assert "Raw records retrieved: 2" in report_text
    assert "Processed observations: 2" in report_text
    assert "Missing values: 0" in report_text
    assert "Duplicate keys: 0" in report_text
    assert "Unmapped indicators: 0" in report_text
    assert "Unmapped entities: 0" in report_text
    assert "Raw archive created: YES" in report_text
    assert "Processed Parquet created: YES" in report_text
    assert "Validation passed: YES" in report_text
    assert "Failed requests:\n  (none)" in report_text
    assert json.loads(report_json_path.read_text(encoding="utf-8")) == manifest

    latest = json.loads(
        (tmp_path / "data" / "manifests" / "latest.json").read_text(encoding="utf-8")
    )
    assert latest["run_id"] == result.run_id
    assert latest["manifest"] == result.manifest_path


def test_rerun_is_idempotent_and_reports_unchanged_rows(tmp_path, monkeypatch):
    success_payload = observation_payload(
        [
            make_raw_observation(period="2020", value=10.0).record,
            make_raw_observation(period="2021", value=11.0).record,
        ]
    )
    patch_client(monkeypatch, lambda endpoint, params: success_payload)
    config = make_config(
        tmp_path,
        extraction={
            "countries": ["CHL"],
            "indicators": ["NY.GDP.MKTP.CD"],
            "start_period": "2020",
            "end_period": "2021",
        },
    )
    preload_metadata(config)

    first = Pipeline(config).extract()
    assert first.status == "SUCCESS"
    assert first.run_id != ""
    second = Pipeline(config).extract()
    assert second.status == "SUCCESS"
    assert second.run_id != first.run_id

    second_manifest = json.loads((tmp_path / second.manifest_path).read_text(encoding="utf-8"))
    assert second_manifest["processed"]["merge"]["inserted"] == 0
    assert second_manifest["processed"]["merge"]["changed"] == 0
    assert second_manifest["processed"]["merge"]["unchanged"] == 2
    assert second_manifest["processed"]["merge"]["removed"] == 0
    assert second_manifest["processed"]["merge"]["preserved_rows_for_failed_or_out_of_scope"] == 0
    observations = pd.read_parquet(tmp_path / "data" / "processed" / "observations.parquet")
    assert len(observations) == 2
    assert (
        observations.duplicated(
            subset=["source_id", "country_code", "indicator_code", "period"]
        ).sum()
        == 0
    )
    # The fact rows were refreshed by the new run, but unchanged values were not duplicated.
    assert set(observations["run_id"]) == {second.run_id}
    # Each run owns a separate raw archive directory.
    assert (tmp_path / "data" / "raw" / "observations" / first.run_id).exists()
    assert (tmp_path / "data" / "raw" / "observations" / second.run_id).exists()


def test_partial_run_marks_partial_and_preserves_failed_scope(tmp_path, monkeypatch):
    metadata_bundle = preload_metadata(
        make_config(
            tmp_path,
            extraction={
                "countries": ["CHL"],
                "indicators": ["NY.GDP.MKTP.CD", "EN.TEST.MT"],
                "start_period": "2020",
                "end_period": "2020",
            },
        )
    )
    assert len(metadata_bundle.indicators) >= 2
    config = make_config(
        tmp_path,
        extraction={
            "countries": ["CHL"],
            "indicators": ["NY.GDP.MKTP.CD", "EN.TEST.MT"],
            "start_period": "2020",
            "end_period": "2020",
        },
    )
    assert config.config_sha256 != ""
    state = {"fail_source_57": False, "gdp_value": 10.0}

    def handler(endpoint, params):
        if "EN.TEST.MT" in endpoint:
            if state["fail_source_57"]:
                raise RuntimeError("source 57 unavailable")
            record = make_raw_observation(
                source_id="57",
                indicator_code="EN.TEST.MT",
                indicator_name="Test emissions",
                period="2020",
                value=5.0,
            ).record
            return observation_payload([record], source_id="57")
        assert "NY.GDP.MKTP.CD" in endpoint
        record = make_raw_observation(period="2020", value=state["gdp_value"]).record
        return observation_payload([record], source_id="2")

    patch_client(monkeypatch, handler)
    first = Pipeline(config).extract()
    assert first.status == "SUCCESS"
    assert first.exit_code == 0

    state["fail_source_57"] = True
    state["gdp_value"] = 20.0
    second = Pipeline(config).extract()
    assert second.status == "PARTIAL"
    assert second.exit_code == 2
    manifest = json.loads((tmp_path / second.manifest_path).read_text(encoding="utf-8"))
    assert manifest["requests"]["requests_completed"] == 1
    assert manifest["requests"]["requests_failed"] == 1
    assert manifest["validation"]["status"] == "PARTIAL"
    assert manifest["validation"]["passed"] is True
    request_check = next(
        check for check in manifest["validation"]["checks"] if check["check"] == "request_success"
    )
    assert request_check["status"] == "WARN"
    assert len(manifest["errors"]) == 1
    assert "source 57" in manifest["errors"][0]
    assert manifest["processed"]["merge"]["preserved_rows_for_failed_or_out_of_scope"] == 1
    assert manifest["processed"]["merge"]["changed"] == 1
    assert manifest["processed"]["merge"]["unchanged"] == 1
    assert manifest["processed"]["merge"]["removed"] == 0

    observations = pd.read_parquet(tmp_path / "data" / "processed" / "observations.parquet")
    assert len(observations) == 2
    gdp = observations[observations["indicator_code"] == "NY.GDP.MKTP.CD"].iloc[0]
    emissions = observations[observations["indicator_code"] == "EN.TEST.MT"].iloc[0]
    assert gdp["value"] == 20.0
    assert gdp["run_id"] == second.run_id
    assert emissions["value"] == 5.0
    assert emissions["run_id"] == first.run_id
    # The failed request's request metadata exists; no partial page was archived.
    failed_info = (
        tmp_path
        / "data"
        / "raw"
        / "observations"
        / second.run_id
        / "source-57"
        / "request-0002"
        / "request.json"
    )
    assert failed_info.exists()
    report = (tmp_path / second.report_text).read_text(encoding="utf-8")
    assert "Status: PARTIAL" in report
    assert "Requests failed: 1" in report
    assert "Processed Parquet created: YES" in report
    assert "Validation passed: YES" in report
    assert "source 57 unavailable" in report


def test_all_requests_failed_marks_failed_and_does_not_publish(tmp_path, monkeypatch):
    patch_client(monkeypatch, lambda endpoint, params: RuntimeError("API down"))
    config = make_config(
        tmp_path,
        extraction={
            "countries": ["CHL"],
            "indicators": ["NY.GDP.MKTP.CD"],
            "start_period": "2020",
            "end_period": "2021",
        },
    )
    preload_metadata(config)
    result = Pipeline(config).extract()
    assert result.status == "FAILED"
    assert result.exit_code == 1
    manifest = json.loads((tmp_path / result.manifest_path).read_text(encoding="utf-8"))
    assert manifest["requests"]["requests_completed"] == 0
    assert manifest["requests"]["requests_failed"] == 1
    assert manifest["validation"]["passed"] is False
    assert manifest["validation"]["status"] == "FAILED"
    assert manifest["processed"].get("parquet_created") is False
    assert manifest["processed"]["observations"] == 0
    assert any("API down" in error for error in manifest["errors"])
    assert not (tmp_path / "data" / "processed" / "observations.parquet").exists()
    raw_request = (
        tmp_path
        / "data"
        / "raw"
        / "observations"
        / result.run_id
        / "source-2"
        / "request-0001"
        / "request.json"
    )
    assert raw_request.exists()
    report = (tmp_path / result.report_text).read_text(encoding="utf-8")
    assert "Status: FAILED" in report
    assert "Requests completed: 0" in report
    assert "Requests failed: 1" in report
    assert "Processed Parquet created: NO" in report
    assert "Validation passed: NO" in report
    assert "API down" in report


def test_metadata_plan_and_validate_commands(tmp_path, monkeypatch):
    payloads = metadata_payloads()

    def handler(endpoint, params):
        pages = payloads[endpoint]
        return pages[int(params.get("page", 1)) - 1]

    patch_client(monkeypatch, handler)
    config = make_config(
        tmp_path,
        extraction={
            "countries": ["CHL"],
            "indicators": ["NY.GDP.MKTP.CD"],
            "start_period": "2020",
            "end_period": "2021",
        },
    )

    metadata_result = Pipeline(config).metadata()
    assert metadata_result.status == "SUCCESS"
    assert metadata_result.exit_code == 0
    metadata_manifest = json.loads(
        (tmp_path / metadata_result.manifest_path).read_text(encoding="utf-8")
    )
    assert metadata_manifest["metadata"]["refreshed"] is True
    assert metadata_manifest["metadata"]["counts"]["indicators"] == 3
    assert metadata_manifest["metadata"]["endpoints"]["indicators"]["pages_retrieved"] == 2
    assert metadata_manifest["validation"]["not_run"] is True
    assert metadata_manifest["raw_archive"]["metadata_files"] == 8
    assert (tmp_path / "data" / "processed" / "metadata_snapshot.json").exists()
    metadata_report = (tmp_path / metadata_result.report_text).read_text(encoding="utf-8")
    assert "Validation passed: NOT RUN" in metadata_report
    assert "Raw archive created: YES" in metadata_report

    plan_result = Pipeline(config).plan()
    assert plan_result.status == "SUCCESS"
    assert plan_result.exit_code == 0
    plan_manifest = json.loads((tmp_path / plan_result.manifest_path).read_text(encoding="utf-8"))
    planned = plan_manifest["plan"]
    assert planned["sources_requested"] == 1
    assert planned["entities_requested"] == 1
    assert planned["indicators_requested"] == 1
    assert planned["request_count"] == 1
    request = planned["requests"][0]
    assert request["source_id"] == "2"
    assert request["country_codes"] == ["CHL"]
    assert request["indicator_codes"] == ["NY.GDP.MKTP.CD"]
    assert request["params"]["source"] == "2"
    assert request["url_length"] == len(request["url"])
    assert plan_result.summary["plan"]["request_count"] == 1

    # Build a processed observations table and run standalone validation.
    bundle = make_bundle()
    cleaned = clean_observations(
        [make_raw_observation(period="2020", value=10.0)],
        bundle,
        config,
        "seed-run",
    )
    ProcessedStore(config).write_observations(cleaned.frame)
    validate_result = Pipeline(config).validate()
    assert validate_result.status == "SUCCESS"
    assert validate_result.exit_code == 0
    validate_manifest = json.loads(
        (tmp_path / validate_result.manifest_path).read_text(encoding="utf-8")
    )
    assert validate_manifest["validation"]["passed"] is True
    assert validate_manifest["validation"]["summary"]["observations"] == 1
    checks = {check["check"]: check for check in validate_manifest["validation"]["checks"]}
    assert checks["request_success"]["status"] == "SKIP"
    assert checks["duplicate_keys"]["status"] == "PASS"
    assert "Validation passed: YES" in (tmp_path / validate_result.report_text).read_text(
        encoding="utf-8"
    )


def test_validate_missing_processed_dataset_fails(tmp_path, monkeypatch):
    patch_client(
        monkeypatch,
        lambda endpoint, params: [{"page": 1, "pages": 1, "per_page": 1, "total": 0}, []],
    )
    config = make_config(tmp_path)
    preload_metadata(config)
    result = Pipeline(config).validate()
    assert result.status == "FAILED"
    assert result.exit_code == 1
    manifest = json.loads((tmp_path / result.manifest_path).read_text(encoding="utf-8"))
    assert any("observations.parquet" in error for error in manifest["errors"])
    assert not manifest["processed"].get("parquet_created", False)


def test_failed_metadata_refresh_marks_run_failed(tmp_path, monkeypatch):
    def handler(endpoint, params):
        if endpoint == "/sources":
            raise RuntimeError("metadata endpoint down")
        return [{"page": 1, "pages": 1, "per_page": 1000, "total": 0}, []]

    patch_client(monkeypatch, handler)
    config = make_config(tmp_path)
    result = Pipeline(config).run()
    assert result.status == "FAILED"
    assert result.exit_code == 1
    manifest = json.loads((tmp_path / result.manifest_path).read_text(encoding="utf-8"))
    assert manifest["validation"]["not_run"] is True
    assert manifest["processed"].get("parquet_created") is False
    assert any("metadata endpoint down" in error for error in manifest["errors"])
    report = (tmp_path / result.report_text).read_text(encoding="utf-8")
    assert "Status: FAILED" in report
    assert "Validation passed: NOT RUN" in report
