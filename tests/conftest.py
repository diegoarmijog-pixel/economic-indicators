"""Shared test helpers and deterministic fixtures (no live API access)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from worldbank_pipeline.api_client import ApiResponse
from worldbank_pipeline.config import AppConfig, load_config
from worldbank_pipeline.metadata_extractor import (
    MetadataBundle,
    build_classifications_frame,
    build_countries_frame,
    build_indicators_frames,
    build_regions_frame,
    build_sources_frame,
    build_topics_frame,
)
from worldbank_pipeline.observation_extractor import RawObservation, RequestResult
from worldbank_pipeline.request_builder import ObservationRequest

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def base_settings() -> dict[str, Any]:
    return {
        "api": {
            "base_url": "https://api.worldbank.org/v2",
            "response_format": "json",
            "per_page": 1000,
            "timeout_seconds": 5,
            "max_retries": 2,
            "retry_backoff_seconds": 0,
            "max_concurrent_requests": 2,
            "request_delay_seconds": 0,
            "max_url_length": 2000,
        },
        "extraction": {
            "countries": ["CHL"],
            "all_entities": False,
            "include_aggregates": False,
            "start_period": "2020",
            "end_period": "2021",
            "requested_frequency": None,
            "indicators": ["NY.GDP.MKTP.CD"],
            "source_ids": None,
            "include_footnotes": True,
            "max_indicators_per_request": 60,
        },
        "storage": {
            "raw_format": "json",
            "processed_format": "parquet",
            "export_csv": True,
            "overwrite_raw": False,
            "partition_processed_by": None,
        },
        "quality": {
            "fail_on_unmapped_indicator": True,
            "fail_on_unmapped_entity": True,
            "fail_on_unexpected_duplicates": True,
            "warn_on_missing_values": True,
        },
        "logging": {"level": "INFO"},
    }


def deep_update(target: dict[str, Any], updates: dict[str, Any]) -> dict[str, Any]:
    for key, value in updates.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            deep_update(target[key], value)
        else:
            target[key] = value
    return target


def write_config_file(
    tmp_path: Path,
    *,
    api: dict[str, Any] | None = None,
    extraction: dict[str, Any] | None = None,
    storage: dict[str, Any] | None = None,
    quality: dict[str, Any] | None = None,
    name: str = "extraction_config.yaml",
) -> Path:
    settings = base_settings()
    deep_update(settings, {"api": api or {}})
    deep_update(settings, {"extraction": extraction or {}})
    deep_update(settings, {"storage": storage or {}})
    deep_update(settings, {"quality": quality or {}})
    config_path = tmp_path / "config" / name
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(yaml.safe_dump(settings, sort_keys=False), encoding="utf-8")
    return config_path


def make_config(
    tmp_path: Path,
    *,
    api: dict[str, Any] | None = None,
    extraction: dict[str, Any] | None = None,
    storage: dict[str, Any] | None = None,
    quality: dict[str, Any] | None = None,
    name: str = "extraction_config.yaml",
) -> AppConfig:
    path = write_config_file(
        tmp_path, api=api, extraction=extraction, storage=storage, quality=quality, name=name
    )
    return load_config(path)


def make_bundle(
    extra_indicators: list[dict[str, Any]] | None = None,
    extra_countries: list[dict[str, Any]] | None = None,
) -> MetadataBundle:
    source_records = [
        {
            "id": "2",
            "lastupdated": "2026-01-15",
            "name": "World Development Indicators",
            "code": "WDI",
            "description": "WDI",
            "url": "https://data.worldbank.org",
            "dataavailability": "Y",
            "metadataavailability": "Y",
            "concepts": "3",
        },
        {
            "id": "57",
            "lastupdated": "2025-10-29",
            "name": "WDI Database Archives",
            "code": "WDA",
            "description": "",
            "url": "",
            "dataavailability": "Y",
            "metadataavailability": "Y",
            "concepts": "4",
        },
    ]
    country_records = [
        {
            "id": "CHL",
            "iso2Code": "CL",
            "name": "Chile",
            "region": {"id": "LCN", "iso2code": "ZJ", "value": "Latin America & Caribbean "},
            "adminregion": {"id": "", "iso2code": "", "value": ""},
            "incomeLevel": {"id": "HIC", "iso2code": "XD", "value": "High income"},
            "lendingType": {"id": "IBD", "iso2code": "XF", "value": "IBRD"},
            "capitalCity": "Santiago",
            "longitude": "-70.6475",
            "latitude": "-33.475",
        },
        {
            "id": "ARG",
            "iso2Code": "AR",
            "name": "Argentina",
            "region": {"id": "LCN", "iso2code": "ZJ", "value": "Latin America & Caribbean "},
            "adminregion": {"id": "", "iso2code": "", "value": ""},
            "incomeLevel": {"id": "UMC", "iso2code": "XT", "value": "Upper middle income"},
            "lendingType": {"id": "IBD", "iso2code": "XF", "value": "IBRD"},
            "capitalCity": "Buenos Aires",
            "longitude": "-58.4173",
            "latitude": "-34.6118",
        },
        {
            "id": "WLD",
            "iso2Code": "1W",
            "name": "World",
            "region": {"id": "NA", "iso2code": "NA", "value": "Aggregates"},
            "adminregion": {"id": "", "iso2code": "", "value": ""},
            "incomeLevel": {"id": "NA", "iso2code": "NA", "value": "Aggregates"},
            "lendingType": {"id": "", "iso2code": "", "value": "Aggregates"},
            "capitalCity": "",
            "longitude": "",
            "latitude": "",
        },
    ]
    if extra_countries:
        country_records.extend(extra_countries)

    indicator_records = [
        {
            "id": "NY.GDP.MKTP.CD",
            "name": "GDP (current US$)",
            "unit": "",
            "source": {"id": "2", "value": "World Development Indicators"},
            "sourceNote": "GDP at purchaser's prices.",
            "sourceOrganization": "World Bank",
            "topics": [{"id": "3", "value": "Economy & Growth"}],
        },
        {
            "id": "SP.POP.TOTL",
            "name": "Population, total",
            "unit": "",
            "source": {"id": "2", "value": "World Development Indicators"},
            "sourceNote": "Total population.",
            "sourceOrganization": "World Bank",
            "topics": [
                {"id": "19", "value": "Climate Change"},
                {"id": "8", "value": "Health "},
            ],
        },
        {
            "id": "EN.TEST.MT",
            "name": "Test emissions",
            "unit": "metric tons",
            "source": {"id": "57", "value": "WDI Database Archives"},
            "sourceNote": "Test indicator.",
            "sourceOrganization": "World Bank",
            "topics": [{"id": "6", "value": "Environment "}],
        },
    ]
    if extra_indicators:
        indicator_records.extend(extra_indicators)
    indicators, indicator_topics = build_indicators_frames(indicator_records)
    topic_records = [
        {"id": "3", "value": "Economy & Growth", "sourceNote": "Economy topics"},
        {"id": "6", "value": "Environment ", "sourceNote": "Environment topics"},
        {"id": "8", "value": "Health ", "sourceNote": "Health topics"},
        {"id": "19", "value": "Climate Change", "sourceNote": "Climate topics"},
    ]
    region_records = [
        {"id": "", "code": "LCN", "iso2code": "ZJ", "name": "Latin America & Caribbean"},
        {"id": "", "code": "WLD", "iso2code": "1W", "name": "World"},
    ]
    income_records = [
        {"id": "HIC", "iso2code": "XD", "value": "High income"},
        {"id": "UMC", "iso2code": "XT", "value": "Upper middle income"},
    ]
    lending_records = [
        {"id": "IBD", "iso2code": "XF", "value": "IBRD"},
    ]
    bundle = MetadataBundle(
        sources=build_sources_frame(source_records),
        countries=build_countries_frame(country_records),
        indicators=indicators,
        topics=build_topics_frame(topic_records),
        regions=build_regions_frame(region_records, country_records),
        classifications=build_classifications_frame(income_records, lending_records),
        indicator_topics=indicator_topics,
    )
    bundle.snapshot = {
        "run_id": "metadata-run-1",
        "extracted_at": "2026-01-15T00:00:00+00:00",
        "counts": bundle.counts(),
        "endpoint_stats": {
            "sources": {"pages_expected": 1, "pages_retrieved": 1, "records": len(source_records)},
            "countries": {
                "pages_expected": 1,
                "pages_retrieved": 1,
                "records": len(country_records),
            },
            "indicators": {
                "pages_expected": 1,
                "pages_retrieved": 1,
                "records": len(indicator_records),
            },
        },
    }
    return bundle


def make_raw_observation(
    *,
    source_id: str = "2",
    indicator_code: str = "NY.GDP.MKTP.CD",
    indicator_name: str | None = "GDP (current US$)",
    country_id: str = "CL",
    country_name: str = "Chile",
    country_iso3: str = "CHL",
    period: str = "2020",
    value: Any = 1000.0,
    unit: str = "",
    obs_status: str = "",
    decimal: Any = 0,
    footnote: str | None = None,
    request_index: int = 1,
    page: int = 1,
    source_last_updated: str | None = "2026-01-15",
    extracted_at: str = "2026-01-16T00:00:00+00:00",
    record_overrides: dict[str, Any] | None = None,
) -> RawObservation:
    record: dict[str, Any] = {
        "indicator": {"id": indicator_code, "value": indicator_name},
        "country": {"id": country_id, "value": country_name},
        "countryiso3code": country_iso3,
        "date": period,
        "value": value,
        "unit": unit,
        "obs_status": obs_status,
        "decimal": decimal,
    }
    if footnote is not None:
        record["footnote"] = footnote
    if record_overrides:
        for key, override in record_overrides.items():
            if isinstance(override, dict) and isinstance(record.get(key), dict):
                record[key].update(override)
            else:
                record[key] = override
    return RawObservation(
        source_id=source_id,
        request_index=request_index,
        page=page,
        source_last_updated=source_last_updated,
        extracted_at=extracted_at,
        record=record,
    )


class FakeClient:
    """In-memory client mimicking WorldBankClient.get_json/get_all_pages."""

    def __init__(self, handler: Any) -> None:
        self.handler = handler
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def __enter__(self) -> FakeClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        return None

    def get_json(self, endpoint: str, params: dict[str, Any] | None = None) -> ApiResponse:
        request_params = dict(params or {})
        request_params.setdefault("format", "json")
        self.calls.append((endpoint, request_params))
        result = self.handler(endpoint, request_params)
        if isinstance(result, Exception):
            raise result
        payload = result
        content = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        return ApiResponse(
            endpoint=endpoint,
            params=request_params,
            url=f"https://api.worldbank.org/v2{endpoint}",
            status_code=200,
            content_type="application/json",
            content=content,
            payload=payload,
            elapsed_ms=1.0,
            retrieved_at="2026-01-16T00:00:00+00:00",
            retry_count=0,
        )

    def get_all_pages(
        self, endpoint: str, params: dict[str, Any] | None = None, on_page: Any = None
    ) -> Any:
        from worldbank_pipeline.pagination import fetch_all_pages

        request_params = dict(params or {})
        request_params.setdefault("per_page", 1000)
        return fetch_all_pages(self, endpoint, request_params, on_page=on_page)


def make_request_result(
    *,
    index: int = 1,
    source_id: str = "2",
    status: str = "success",
    pages_expected: int | None = 1,
    pages_retrieved: int = 1,
    expected_total: int | None = 2,
    records_retrieved: int = 2,
    error: str | None = None,
) -> RequestResult:
    request = ObservationRequest(
        index=index,
        source_id=source_id,
        country_codes=("CHL",),
        indicator_codes=("NY.GDP.MKTP.CD",),
        start_period="2020",
        end_period="2021",
        params={"source": source_id, "date": "2020:2021", "format": "json", "per_page": 1000},
        url=f"https://api.worldbank.org/v2/country/CHL/indicator/NY.GDP.MKTP.CD?source={source_id}",
        url_length=90,
    )
    return RequestResult(
        request=request,
        status=status,
        pages_expected=pages_expected,
        pages_retrieved=pages_retrieved,
        expected_total=expected_total,
        records_retrieved=records_retrieved,
        partial_records_discarded=records_retrieved if status == "failed" else 0,
        error=error,
        started_at="2026-01-16T00:00:00+00:00",
        finished_at="2026-01-16T00:00:01+00:00",
        duration_seconds=1.0,
    )


def metadata_payloads() -> dict[str, list[list]]:
    sources = [
        {
            "id": "2",
            "lastupdated": "2026-01-15",
            "name": "WDI",
            "code": "WDI",
            "description": "",
            "url": "",
            "dataavailability": "Y",
            "metadataavailability": "Y",
            "concepts": "3",
        },
        {
            "id": "57",
            "lastupdated": "2025-10-29",
            "name": "Archives",
            "code": "WDA",
            "description": "Archived",
            "url": "",
            "dataavailability": "Y",
            "metadataavailability": "Y",
            "concepts": "4",
        },
    ]
    countries = [
        {
            "id": "CHL",
            "iso2Code": "CL",
            "name": "Chile",
            "region": {"id": "LCN", "iso2code": "ZJ", "value": "Latin America & Caribbean "},
            "adminregion": {"id": "", "iso2code": "", "value": ""},
            "incomeLevel": {"id": "HIC", "iso2code": "XD", "value": "High income"},
            "lendingType": {"id": "IBD", "iso2code": "XF", "value": "IBRD"},
            "capitalCity": "Santiago",
            "longitude": "-70.6475",
            "latitude": "-33.475",
        },
        {
            "id": "WLD",
            "iso2Code": "1W",
            "name": "World",
            "region": {"id": "NA", "iso2code": "NA", "value": "Aggregates"},
            "adminregion": {"id": "", "iso2code": "", "value": ""},
            "incomeLevel": {"id": "NA", "iso2code": "NA", "value": "Aggregates"},
            "lendingType": {"id": "", "iso2code": "", "value": "Aggregates"},
            "capitalCity": "",
            "longitude": "",
            "latitude": "",
        },
    ]
    indicators_page1 = [
        {
            "id": "NY.GDP.MKTP.CD",
            "name": "GDP",
            "unit": "",
            "source": {"id": "2", "value": "WDI"},
            "sourceNote": "Note",
            "sourceOrganization": "WB",
            "topics": [{"id": "3", "value": "Economy"}],
        },
        {
            "id": "SP.POP.TOTL",
            "name": "Population",
            "unit": "",
            "source": {"id": "2", "value": "WDI"},
            "sourceNote": "Note",
            "sourceOrganization": "WB",
            "topics": [{"id": "3", "value": "Economy"}, {"id": "8", "value": "Health"}],
        },
    ]
    indicators_page2 = [
        {
            "id": "EN.TEST.MT",
            "name": "Emissions",
            "unit": "metric tons",
            "source": {"id": "57", "value": "Archives"},
            "sourceNote": "Note",
            "sourceOrganization": "WB",
            "topics": [{"id": "6", "value": "Environment"}],
        },
    ]
    topics = [{"id": "3", "value": "Economy", "sourceNote": "Economy note"}]
    regions = [{"id": "", "code": "LCN", "iso2code": "ZJ", "name": "Latin America & Caribbean"}]
    incomelevels = [{"id": "HIC", "iso2code": "XD", "value": "High income"}]
    lendingtypes = [{"id": "IBD", "iso2code": "XF", "value": "IBRD"}]

    def page(records, page_no=1, pages=1, total=None):
        return [
            {
                "page": page_no,
                "pages": pages,
                "per_page": len(records) if pages > 1 else max(len(records), 1),
                "total": len(records) if total is None else total,
            },
            records,
        ]

    return {
        "/sources": [page(sources)],
        "/country": [page(countries)],
        "/indicator": [
            page(indicators_page1, page_no=1, pages=2, total=3),
            page(indicators_page2, page_no=2, pages=2, total=3),
        ],
        "/topic": [page(topics)],
        "/region": [page(regions)],
        "/incomelevel": [page(incomelevels)],
        "/lendingtype": [page(lendingtypes)],
    }


@pytest.fixture
def bundle() -> MetadataBundle:
    return make_bundle()


@pytest.fixture
def fixtures_dir() -> Path:
    return FIXTURES_DIR


@pytest.fixture
def sample_page_payload() -> list[Any]:
    return json.loads((FIXTURES_DIR / "api_page_two.json").read_text(encoding="utf-8"))
