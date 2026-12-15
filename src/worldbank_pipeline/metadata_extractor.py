"""Extract World Bank metadata catalogs, archive raw pages and build metadata tables."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pandas as pd

from .exceptions import MetadataError, MetadataNotFoundError
from .logging_utils import get_logger
from .raw_storage import RawArchive, RawFile
from .schemas import enforce_dtypes

if TYPE_CHECKING:
    from .config import AppConfig, ProjectPaths

METADATA_ENDPOINTS: list[tuple[str, str]] = [
    ("sources", "/sources"),
    ("countries", "/country"),
    ("indicators", "/indicator"),
    ("topics", "/topic"),
    ("regions", "/region"),
    ("incomelevels", "/incomelevel"),
    ("lendingtypes", "/lendingtype"),
]

METADATA_TABLE_NAMES = [
    "sources",
    "countries",
    "indicators",
    "topics",
    "regions",
    "classifications",
    "indicator_topics",
]


def _clean_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def _clean_float(value: Any) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _object(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _obj_id(obj: Any) -> str | None:
    return _clean_str(_object(obj).get("id"))


def _obj_value(obj: Any) -> str | None:
    data = _object(obj)
    return _clean_str(data.get("value") if data.get("value") is not None else data.get("name"))


def _obj_iso2(obj: Any) -> str | None:
    data = _object(obj)
    return _clean_str(
        data.get("iso2code") if data.get("iso2code") is not None else data.get("iso2Code")
    )


def build_sources_frame(records: list[dict[str, Any]]) -> pd.DataFrame:
    rows = [
        {
            "source_id": _clean_str(record.get("id")),
            "source_code": _clean_str(record.get("code")),
            "source_name": _clean_str(record.get("name")),
            "description": _clean_str(record.get("description")),
            "url": _clean_str(record.get("url")),
            "last_updated": _clean_str(record.get("lastupdated")),
            "data_availability": _clean_str(record.get("dataavailability")),
            "metadata_availability": _clean_str(record.get("metadataavailability")),
            "concepts": _clean_str(record.get("concepts")),
        }
        for record in records
    ]
    return enforce_dtypes(pd.DataFrame(rows), "sources")


def build_countries_frame(records: list[dict[str, Any]]) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for record in records:
        region = _object(record.get("region"))
        admin_region = _object(record.get("adminregion"))
        income_level = _object(record.get("incomeLevel"))
        lending_type = _object(record.get("lendingType"))
        region_id = _obj_id(region)
        region_name = _obj_value(region)
        is_aggregate = region_id == "NA" or (region_name or "").lower() == "aggregates"
        entity_code = _clean_str(record.get("id"))
        iso2 = _clean_str(record.get("iso2Code"))
        rows.append(
            {
                "entity_code": entity_code,
                "iso2_code": iso2,
                "iso3_code": entity_code if not is_aggregate else None,
                "name": _clean_str(record.get("name")),
                "entity_type": "aggregate" if is_aggregate else "country",
                "is_aggregate": is_aggregate,
                "region_id": region_id,
                "region_name": region_name,
                "admin_region_id": _obj_id(admin_region),
                "admin_region_iso2": _obj_iso2(admin_region),
                "admin_region_name": _obj_value(admin_region),
                "income_level_id": _obj_id(income_level),
                "income_level_name": _obj_value(income_level),
                "lending_type_id": _obj_id(lending_type),
                "lending_type_name": _obj_value(lending_type),
                "capital_city": _clean_str(record.get("capitalCity")),
                "longitude": _clean_float(record.get("longitude")),
                "latitude": _clean_float(record.get("latitude")),
            }
        )
    return enforce_dtypes(pd.DataFrame(rows), "countries")


def build_indicators_frames(
    records: list[dict[str, Any]],
) -> tuple[pd.DataFrame, pd.DataFrame]:
    indicator_rows: list[dict[str, Any]] = []
    topic_rows: list[dict[str, Any]] = []
    for record in records:
        code = _clean_str(record.get("id"))
        source = _object(record.get("source"))
        topics = record.get("topics") if isinstance(record.get("topics"), list) else []
        topic_ids: list[str] = []
        topic_names: list[str] = []
        for topic in topics:
            topic_obj = _object(topic)
            topic_id = _clean_str(topic_obj.get("id"))
            topic_name = _clean_str(topic_obj.get("value"))
            if topic_id:
                topic_ids.append(topic_id)
                topic_names.append(topic_name or "")
                if code:
                    topic_rows.append(
                        {
                            "indicator_code": code,
                            "topic_id": topic_id,
                            "topic_name": topic_name,
                        }
                    )
        indicator_rows.append(
            {
                "indicator_code": code,
                "indicator_name": _clean_str(record.get("name")),
                "unit": _clean_str(record.get("unit")),
                "source_id": _obj_id(source),
                "source_name": _obj_value(source),
                "source_note": _clean_str(record.get("sourceNote")),
                "source_organization": _clean_str(record.get("sourceOrganization")),
                "topic_ids": ";".join(topic_ids) if topic_ids else None,
                "topic_names": ";".join(topic_names) if topic_names else None,
                "topic_count": len(topic_ids),
            }
        )
    return (
        enforce_dtypes(pd.DataFrame(indicator_rows), "indicators"),
        enforce_dtypes(pd.DataFrame(topic_rows), "indicator_topics"),
    )


def build_topics_frame(records: list[dict[str, Any]]) -> pd.DataFrame:
    rows = [
        {
            "topic_id": _clean_str(record.get("id")),
            "topic_name": _clean_str(record.get("value") or record.get("name")),
            "source_note": _clean_str(record.get("sourceNote")),
        }
        for record in records
    ]
    return enforce_dtypes(pd.DataFrame(rows), "topics")


def build_regions_frame(
    region_records: list[dict[str, Any]], country_records: list[dict[str, Any]]
) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for record in region_records:
        code = _clean_str(record.get("code") or record.get("id"))
        if not code:
            continue
        key = ("region", code)
        if key in seen:
            continue
        seen.add(key)
        rows.append(
            {
                "region_type": "region",
                "region_code": code,
                "iso2_code": _clean_str(record.get("iso2code") or record.get("iso2Code")),
                "region_name": _clean_str(record.get("name") or record.get("value")),
            }
        )
    for record in country_records:
        admin_region = _object(record.get("adminregion"))
        code = _obj_id(admin_region)
        if not code:
            continue
        key = ("admin_region", code)
        if key in seen:
            continue
        seen.add(key)
        rows.append(
            {
                "region_type": "admin_region",
                "region_code": code,
                "iso2_code": _obj_iso2(admin_region),
                "region_name": _obj_value(admin_region),
            }
        )
    return enforce_dtypes(pd.DataFrame(rows), "regions")


def build_classifications_frame(
    income_records: list[dict[str, Any]], lending_records: list[dict[str, Any]]
) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for category, records in (("income_level", income_records), ("lending_type", lending_records)):
        for record in records:
            rows.append(
                {
                    "category": category,
                    "classification_id": _clean_str(record.get("id")),
                    "iso2_code": _clean_str(record.get("iso2code") or record.get("iso2Code")),
                    "name": _clean_str(record.get("value") or record.get("name")),
                }
            )
    return enforce_dtypes(pd.DataFrame(rows), "classifications")


@dataclass
class MetadataBundle:
    sources: pd.DataFrame
    countries: pd.DataFrame
    indicators: pd.DataFrame
    topics: pd.DataFrame
    regions: pd.DataFrame
    classifications: pd.DataFrame
    indicator_topics: pd.DataFrame
    snapshot: dict[str, Any] = field(default_factory=dict)

    def to_frames(self) -> dict[str, pd.DataFrame]:
        return {
            "sources": self.sources,
            "countries": self.countries,
            "indicators": self.indicators,
            "topics": self.topics,
            "regions": self.regions,
            "classifications": self.classifications,
            "indicator_topics": self.indicator_topics,
        }

    def counts(self) -> dict[str, int]:
        return {name: int(len(frame)) for name, frame in self.to_frames().items()}

    def indicator_lookup(self) -> dict[str, dict[str, Any]]:
        return {
            str(row["indicator_code"]): row
            for row in self.indicators.to_dict("records")
            if row.get("indicator_code")
        }

    def country_lookup(self) -> dict[str, dict[str, Any]]:
        lookup: dict[str, dict[str, Any]] = {}
        for row in self.countries.to_dict("records"):
            for key in ("entity_code", "iso2_code", "iso3_code"):
                value = row.get(key)
                if value:
                    lookup.setdefault(str(value).upper(), row)
        return lookup


@dataclass
class MetadataExtractionResult:
    bundle: MetadataBundle
    endpoint_stats: dict[str, Any]
    raw_files: list[dict[str, Any]]
    extracted_at: str


class MetadataExtractor:
    """Downloads every page of every metadata catalog and builds tables."""

    def __init__(
        self,
        client: Any,
        raw_archive: RawArchive,
        config: AppConfig,
        run_id: str,
    ) -> None:
        self.client = client
        self.raw_archive = raw_archive
        self.config = config
        self.run_id = run_id
        self.logger = get_logger("metadata_extractor")

    def extract(self) -> MetadataExtractionResult:
        records_by_endpoint: dict[str, list[dict[str, Any]]] = {}
        endpoint_stats: dict[str, Any] = {}
        raw_files: list[dict[str, Any]] = []
        extracted_at = datetime.now(UTC).isoformat()

        for name, endpoint in METADATA_ENDPOINTS:
            self.logger.info(
                "extracting metadata catalog",
                extra={"event": "metadata_start", "catalog": name, "endpoint": endpoint},
            )
            catalog_files: list[dict[str, Any]] = []
            page_metadata: list[dict[str, Any]] = []

            def archive_page(
                fetched: Any,
                catalog_name: str = name,
                catalog_files: list[dict[str, Any]] = catalog_files,
                page_metadata: list[dict[str, Any]] = page_metadata,
            ) -> None:
                meta = fetched.metadata
                response = fetched.response
                saved: RawFile = self.raw_archive.write_metadata_page(
                    catalog_name, meta.page, response.content
                )
                entry = {
                    "catalog": catalog_name,
                    "raw_file": saved.path,
                    "bytes": saved.bytes_written,
                    "reused_existing": saved.reused_existing,
                    "page_metadata": meta.to_dict(),
                    **response.manifest_dict(),
                }
                raw_files.append(entry)
                catalog_files.append(entry)
                page_metadata.append(meta.to_dict())

            try:
                result = self.client.get_all_pages(
                    endpoint, {"per_page": self.config.api.per_page}, on_page=archive_page
                )
            except Exception as exc:
                raise MetadataError(
                    f"Failed to extract metadata catalog {name} ({endpoint}): {exc}"
                ) from exc
            if result.is_empty:
                raise MetadataError(
                    f"Metadata catalog {name} ({endpoint}) returned zero records; refusing to treat as valid"
                )
            records_by_endpoint[name] = result.records
            endpoint_stats[name] = {
                "endpoint": endpoint,
                "pages_expected": result.expected_pages,
                "pages_retrieved": len(result.pages),
                "records": len(result.records),
                "page_metadata": page_metadata,
                "raw_files": [item["raw_file"] for item in catalog_files],
            }
            self.logger.info(
                "metadata catalog extracted",
                extra={
                    "event": "metadata_done",
                    "catalog": name,
                    "pages": len(result.pages),
                    "records": len(result.records),
                },
            )

        indicators, indicator_topics = build_indicators_frames(records_by_endpoint["indicators"])
        bundle = MetadataBundle(
            sources=build_sources_frame(records_by_endpoint["sources"]),
            countries=build_countries_frame(records_by_endpoint["countries"]),
            indicators=indicators,
            topics=build_topics_frame(records_by_endpoint["topics"]),
            regions=build_regions_frame(
                records_by_endpoint["regions"], records_by_endpoint["countries"]
            ),
            classifications=build_classifications_frame(
                records_by_endpoint["incomelevels"], records_by_endpoint["lendingtypes"]
            ),
            indicator_topics=indicator_topics,
        )
        snapshot = {
            "run_id": self.run_id,
            "extracted_at": extracted_at,
            "api_base_url": self.config.api.base_url,
            "endpoint_stats": endpoint_stats,
            "counts": bundle.counts(),
            "tables": {name: f"{name}.parquet" for name in METADATA_TABLE_NAMES},
        }
        bundle.snapshot = snapshot
        return MetadataExtractionResult(
            bundle=bundle,
            endpoint_stats=endpoint_stats,
            raw_files=raw_files,
            extracted_at=extracted_at,
        )


def load_metadata_bundle(paths: ProjectPaths) -> MetadataBundle:
    """Load the most recently published metadata snapshot from processed Parquet files."""

    snapshot_path = paths.processed_dir / "metadata_snapshot.json"
    if not snapshot_path.exists():
        raise MetadataNotFoundError(
            f"No metadata snapshot found at {snapshot_path}. Run `metadata` (or `run`) first."
        )
    try:
        snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise MetadataError(f"Unable to read metadata snapshot {snapshot_path}: {exc}") from exc

    frames: dict[str, pd.DataFrame] = {}
    for name in METADATA_TABLE_NAMES:
        path = paths.processed_dir / f"{name}.parquet"
        if not path.exists():
            raise MetadataNotFoundError(
                f"Metadata table {path} is missing. Run `metadata` (or `run`) first."
            )
        try:
            frame = pd.read_parquet(path)
        except Exception as exc:
            raise MetadataError(f"Unable to read metadata table {path}: {exc}") from exc
        frames[name] = enforce_dtypes(frame, name)

    return MetadataBundle(
        sources=frames["sources"],
        countries=frames["countries"],
        indicators=frames["indicators"],
        topics=frames["topics"],
        regions=frames["regions"],
        classifications=frames["classifications"],
        indicator_topics=frames["indicator_topics"],
        snapshot=snapshot,
    )


def build_metadata_snapshot(result: MetadataExtractionResult, config: AppConfig) -> dict[str, Any]:
    snapshot = dict(result.bundle.snapshot)
    snapshot.update(
        {
            "run_id": result.bundle.snapshot.get("run_id"),
            "extracted_at": result.extracted_at,
            "config_path": str(config.config_path),
            "raw_files": [item["raw_file"] for item in result.raw_files],
            "counts": result.bundle.counts(),
        }
    )
    return snapshot


def metadata_snapshot_path(paths: ProjectPaths) -> Path:
    return paths.processed_dir / "metadata_snapshot.json"
