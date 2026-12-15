"""Tests for Parquet/CSV serialization, idempotent merges, raw archive and dictionary."""

from __future__ import annotations

import json

import pandas as pd
import pyarrow.parquet as pq
import pytest

from conftest import make_bundle, make_config, make_raw_observation
from worldbank_pipeline.data_cleaner import clean_observations
from worldbank_pipeline.exceptions import StorageError
from worldbank_pipeline.processed_storage import ProcessedStore
from worldbank_pipeline.raw_storage import RawArchive
from worldbank_pipeline.schemas import build_data_dictionary


def observations_frame(tmp_path, raw, *, extraction=None, quality=None):
    bundle = make_bundle()
    config = make_config(tmp_path, extraction=extraction or {}, quality=quality or {})
    cleaned = clean_observations(raw, bundle, config, "run-1")
    return cleaned.frame, bundle, config


def test_parquet_and_csv_serialization(tmp_path, bundle):
    config = make_config(tmp_path)
    raw = [
        make_raw_observation(period="2020", value=10),
        make_raw_observation(period="2021", value=None),
    ]
    frame = clean_observations(raw, bundle, config, "run-1").frame
    store = ProcessedStore(config)
    result = store.write_observations(frame)
    parquet_path = config.paths.processed_dir / "observations.parquet"
    csv_path = config.paths.exports_dir / "observations.csv"
    assert parquet_path.exists()
    assert csv_path.exists()
    assert result["rows"] == 2
    assert result["files"]["parquet"] == "data/processed/observations.parquet"
    assert result["files"]["csv"] == "data/exports/observations.csv"

    loaded = pd.read_parquet(parquet_path)
    assert list(loaded.columns) == list(frame.columns)
    assert len(loaded) == 2
    assert loaded.loc[loaded["period"] == "2021", "value"].isna().all()
    assert loaded.loc[loaded["period"] == "2020", "value"].iloc[0] == 10.0
    compression = pq.ParquetFile(parquet_path).metadata.row_group(0).column(0).compression
    assert compression.upper() == "ZSTD"
    csv = pd.read_csv(csv_path)
    assert len(csv) == 2
    assert "country_code" in csv.columns


def test_metadata_tables_and_data_dictionary_serialization(tmp_path, bundle):
    config = make_config(tmp_path)
    store = ProcessedStore(config)
    results = store.write_metadata_tables(bundle.to_frames())
    assert set(results) == {
        "sources",
        "countries",
        "indicators",
        "topics",
        "regions",
        "classifications",
        "indicator_topics",
    }
    for name in results:
        assert (config.paths.processed_dir / f"{name}.parquet").exists()
        assert (config.paths.exports_dir / f"{name}.csv").exists()
    raw = [make_raw_observation(period="2020", value=5)]
    obs = clean_observations(raw, bundle, config, "run-1").frame
    data_dictionary = build_data_dictionary(
        frames={**bundle.to_frames(), "observations": obs},
        metadata_snapshot=bundle.snapshot,
        config=config.settings_dict(),
    )
    paths = store.write_data_dictionary(data_dictionary)
    assert paths == ["data/processed/data_dictionary.json", "data/exports/data_dictionary.json"]
    loaded = json.loads((config.paths.processed_dir / "data_dictionary.json").read_text())
    assert loaded["schema_version"] == "1.0.0"
    assert loaded["tables"]["observations"]["primary_key"] == [
        "source_id",
        "country_code",
        "indicator_code",
        "period",
    ]
    assert loaded["tables"]["observations"]["row_count"] == 1
    assert "value" in loaded["tables"]["observations"]["fields"]
    assert "country_code" in loaded["tables"]["observations"]["fields"]
    assert loaded["tables"]["countries"]["row_count"] == 3
    assert loaded["api"]["version"] == "v2"
    assert loaded["known_limitations"]
    assert loaded["cleaning_rules"]


def test_full_rerun_same_data_has_no_duplicates_and_reports_unchanged(tmp_path, bundle):
    config = make_config(tmp_path)
    raw = [
        make_raw_observation(period="2020", value=10),
        make_raw_observation(period="2021", value=11),
    ]
    frame = clean_observations(raw, bundle, config, "run-1").frame
    store = ProcessedStore(config)
    first, stats_first = store.merge_observations(None, frame, True, [])
    assert stats_first["inserted"] == 2
    assert stats_first["changed"] == 0
    assert stats_first["unchanged"] == 0
    assert stats_first["removed"] == 0
    assert len(first) == 2
    store.write_observations(first)

    existing = store.read_observations(required=True)
    second, stats_second = store.merge_observations(existing, frame, True, [])
    assert len(second) == 2
    assert stats_second["inserted"] == 0
    assert stats_second["changed"] == 0
    assert stats_second["unchanged"] == 2
    assert stats_second["removed"] == 0
    assert len(store.read_observations(required=True)) == 2


def test_merge_reports_changed_and_removed_rows(tmp_path, bundle):
    config = make_config(tmp_path)
    frame = clean_observations(
        [
            make_raw_observation(period="2020", value=10),
            make_raw_observation(period="2021", value=11),
        ],
        bundle,
        config,
        "run-1",
    ).frame
    store = ProcessedStore(config)
    existing, _ = store.merge_observations(None, frame, True, [])

    changed_input = frame.copy()
    changed_input.loc[changed_input["period"] == "2020", "value"] = 99.0
    output, stats = store.merge_observations(existing, changed_input, True, [])
    assert stats["changed"] == 1
    assert stats["unchanged"] == 1
    assert stats["inserted"] == 0
    assert stats["removed"] == 0
    assert len(output) == 2
    assert output.loc[output["period"] == "2020", "value"].iloc[0] == 99.0

    reduced = frame[frame["period"] == "2020"].reset_index(drop=True)
    output2, stats2 = store.merge_observations(existing, reduced, True, [])
    assert stats2["removed"] == 1
    assert stats2["unchanged"] == 1
    assert len(output2) == 1


def test_partial_merge_preserves_previous_rows_for_failed_scopes(tmp_path, bundle):
    config = make_config(tmp_path, extraction={"countries": ["CHL", "ARG"]})
    existing_raw = [
        make_raw_observation(country_id="CL", country_iso3="CHL", period="2020", value=10),
        make_raw_observation(
            country_id="AR", country_iso3="ARG", country_name="Argentina", period="2020", value=20
        ),
    ]
    existing_frame = clean_observations(existing_raw, bundle, config, "run-old").frame
    new_raw = [
        make_raw_observation(country_id="CL", country_iso3="CHL", period="2020", value=15),
    ]
    new_frame = clean_observations(new_raw, bundle, config, "run-new").frame
    store = ProcessedStore(config)
    scope = {
        "source_id": "2",
        "country_codes": ["CHL"],
        "indicator_codes": ["NY.GDP.MKTP.CD"],
        "start_period": "2020",
        "end_period": "2021",
    }
    published, stats = store.merge_observations(
        existing=existing_frame,
        new=new_frame,
        full_success=False,
        successful_scopes=[scope],
    )
    assert len(published) == 2
    chile = published[published["country_code"] == "CHL"].iloc[0]
    argentina = published[published["country_code"] == "ARG"].iloc[0]
    assert chile["value"] == 15.0
    assert chile["run_id"] == "run-new"
    assert argentina["value"] == 20.0
    assert argentina["run_id"] == "run-old"
    assert stats["preserved_rows_for_failed_or_out_of_scope"] == 1
    assert stats["changed"] == 1
    assert stats["removed"] == 0


def test_partial_merge_keeps_rows_outside_current_scope(tmp_path, bundle):
    config = make_config(tmp_path, extraction={"countries": ["CHL"]})
    existing_frame = clean_observations(
        [
            make_raw_observation(period="2020", value=10),
            make_raw_observation(period="2019", value=9),
        ],
        bundle,
        config,
        "run-old",
    ).frame
    new_frame = clean_observations(
        [make_raw_observation(period="2020", value=10)],
        bundle,
        config,
        "run-new",
    ).frame
    store = ProcessedStore(config)
    published, stats = store.merge_observations(
        existing=existing_frame,
        new=new_frame,
        full_success=False,
        successful_scopes=[
            {
                "source_id": "2",
                "country_codes": ["CHL"],
                "indicator_codes": ["NY.GDP.MKTP.CD"],
                "start_period": "2020",
                "end_period": "2020",
            }
        ],
    )
    assert len(published) == 2
    assert sorted(published["period"]) == ["2019", "2020"]
    assert stats["preserved_rows_for_failed_or_out_of_scope"] == 1


def test_raw_archive_is_immutable_without_overwrite(tmp_path):
    config = make_config(tmp_path)
    archive = RawArchive(config.paths, "run-1", overwrite=False)
    first = archive.write_metadata_page("sources", 1, b'{"original": true}')
    assert first.reused_existing is False
    assert first.bytes_written == len(b'{"original": true}')
    path = first.absolute_path
    assert path.read_text() == '{"original": true}'

    second = archive.write_metadata_page("sources", 1, b'{"changed": true}')
    assert second.reused_existing is True
    assert path.read_text() == '{"original": true}'

    overwrite_archive = RawArchive(config.paths, "run-1", overwrite=True)
    third = overwrite_archive.write_metadata_page("sources", 1, b'{"changed": true}')
    assert third.reused_existing is False
    assert path.read_text() == '{"changed": true}'


def test_raw_archive_observation_paths_request_info_and_stats(tmp_path):
    config = make_config(tmp_path)
    archive = RawArchive(config.paths, "run-2")
    page = archive.write_observation_page("2", 1, 1, b"[{}, []]")
    assert page.path == "data/raw/observations/run-2/source-2/request-0001/page-0001.json"
    info = archive.write_request_info("2", 1, {"endpoint": "/country/CHL/indicator/X"})
    assert info.path == "data/raw/observations/run-2/source-2/request-0001/request.json"
    stats = archive.category_stats()
    assert stats["observation_files"] == 2
    assert stats["observation_json_pages"] == 1
    assert stats["total_files"] == 2


def test_raw_archive_rejects_unsafe_run_id(tmp_path):
    config = make_config(tmp_path)
    with pytest.raises(StorageError):
        RawArchive(config.paths, "../escape")


def test_write_table_unknown_name_raises(tmp_path):
    config = make_config(tmp_path)
    store = ProcessedStore(config)
    with pytest.raises(StorageError):
        store.write_table("unknown", pd.DataFrame())
