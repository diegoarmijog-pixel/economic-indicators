"""Tests for metadata catalog extraction, raw archiving and table round-trips."""

from __future__ import annotations

import json

import pandas as pd
import pytest

from conftest import FakeClient, make_bundle, make_config, metadata_payloads
from worldbank_pipeline.exceptions import MetadataError, MetadataNotFoundError
from worldbank_pipeline.metadata_extractor import (
    MetadataExtractor,
    build_indicators_frames,
    load_metadata_bundle,
)
from worldbank_pipeline.processed_storage import ProcessedStore
from worldbank_pipeline.raw_storage import RawArchive


def test_metadata_extractor_retrieves_all_pages_and_archives_raw(tmp_path):
    payloads = metadata_payloads()

    def handler(endpoint, params):
        pages = payloads[endpoint]
        page_number = int(params.get("page", 1))
        return pages[page_number - 1]

    config = make_config(tmp_path)
    run_id = "2026-01-15T000000Z_testrun"
    raw_archive = RawArchive(config.paths, run_id)
    result = MetadataExtractor(FakeClient(handler), raw_archive, config, run_id).extract()
    bundle = result.bundle
    assert len(bundle.sources) == 2
    assert len(bundle.countries) == 2
    assert len(bundle.indicators) == 3
    assert len(bundle.topics) == 1
    assert len(bundle.classifications) == 2
    assert len(bundle.indicator_topics) == 4
    assert result.endpoint_stats["indicators"]["pages_retrieved"] == 2
    assert result.endpoint_stats["indicators"]["pages_expected"] == 2
    assert result.endpoint_stats["indicators"]["records"] == 3

    indicator_row = bundle.indicators.set_index("indicator_code").loc["EN.TEST.MT"]
    assert indicator_row["unit"] == "metric tons"
    assert indicator_row["source_id"] == "57"
    assert indicator_row["source_name"] == "Archives"
    assert indicator_row["topic_ids"] == "6"
    assert indicator_row["topic_count"] == 1

    chile = bundle.countries.set_index("entity_code").loc["CHL"]
    assert chile["iso2_code"] == "CL"
    assert chile["iso3_code"] == "CHL"
    assert chile["entity_type"] == "country"
    assert not bool(chile["is_aggregate"])
    assert chile["latitude"] == pytest.approx(-33.475)
    world = bundle.countries.set_index("entity_code").loc["WLD"]
    assert world["entity_type"] == "aggregate"
    assert bool(world["is_aggregate"])
    assert pd.isna(world["iso3_code"])
    assert pd.isna(world["capital_city"])

    raw_dir = config.paths.raw_metadata_dir / run_id
    page1 = raw_dir / "indicators" / "page-0001.json"
    page2 = raw_dir / "indicators" / "page-0002.json"
    assert page1.exists()
    assert page2.exists()
    assert json.loads(page1.read_text()) == payloads["/indicator"][0]
    assert json.loads(page2.read_text()) == payloads["/indicator"][1]
    assert (raw_dir / "sources" / "page-0001.json").exists()
    assert len(result.raw_files) == 8
    assert all(item["raw_file"].startswith("data/raw/metadata/") for item in result.raw_files)
    assert result.bundle.snapshot["counts"]["indicators"] == 3


def test_metadata_extractor_empty_catalog_raises(tmp_path):
    payloads = metadata_payloads()
    payloads["/indicator"] = [[{"page": 1, "pages": 1, "per_page": 1000, "total": 0}, []]]

    def handler(endpoint, params):
        return payloads[endpoint][0]

    config = make_config(tmp_path)
    raw_archive = RawArchive(config.paths, "run-empty")
    with pytest.raises(MetadataError, match="zero records"):
        MetadataExtractor(FakeClient(handler), raw_archive, config, "run-empty").extract()


def test_metadata_extractor_wraps_request_failure(tmp_path):
    payloads = metadata_payloads()

    def handler(endpoint, params):
        if endpoint == "/topic":
            return RuntimeError("network down")
        pages = payloads[endpoint]
        page_number = int(params.get("page", 1))
        return pages[page_number - 1]

    config = make_config(tmp_path)
    raw_archive = RawArchive(config.paths, "run-fail")
    with pytest.raises(MetadataError, match="/topic"):
        MetadataExtractor(FakeClient(handler), raw_archive, config, "run-fail").extract()
    # Pages archived before the failed catalog remain immutable in the raw archive.
    assert (config.paths.raw_metadata_dir / "run-fail" / "sources" / "page-0001.json").exists()


def test_build_indicators_preserves_nulls_and_empty_topics():
    indicators, topics = build_indicators_frames(
        [
            {
                "id": "NO.SOURCE",
                "name": "No source",
                "unit": "",
                "topics": [],
            }
        ]
    )
    row = indicators.iloc[0]
    assert pd.isna(row["unit"])
    assert pd.isna(row["source_id"])
    assert pd.isna(row["topic_ids"])
    assert int(row["topic_count"]) == 0
    assert topics.empty


def test_load_metadata_bundle_roundtrip(tmp_path):
    bundle = make_bundle()
    config = make_config(tmp_path)
    store = ProcessedStore(config)
    store.write_metadata_tables(bundle.to_frames())
    store.write_metadata_snapshot(bundle.snapshot)
    loaded = load_metadata_bundle(config.paths)
    assert loaded.counts() == bundle.counts()
    assert loaded.snapshot["run_id"] == "metadata-run-1"
    assert set(loaded.indicator_lookup()) == {"NY.GDP.MKTP.CD", "SP.POP.TOTL", "EN.TEST.MT"}
    assert loaded.country_lookup()["CL"]["entity_code"] == "CHL"


def test_load_metadata_bundle_missing_snapshot_raises(tmp_path):
    config = make_config(tmp_path)
    with pytest.raises(MetadataNotFoundError):
        load_metadata_bundle(config.paths)
