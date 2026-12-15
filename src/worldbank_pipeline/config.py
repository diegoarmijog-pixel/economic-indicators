"""Pydantic configuration models and YAML loader."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .exceptions import ConfigError
from .periods import normalize_period, period_order_key

BASE_MODEL_CONFIG = ConfigDict(extra="forbid", validate_assignment=True)


class ApiConfig(BaseModel):
    model_config = BASE_MODEL_CONFIG

    base_url: str = "https://api.worldbank.org/v2"
    response_format: Literal["json"] = "json"
    per_page: int = Field(default=1000, ge=1, le=1000)
    timeout_seconds: float = Field(default=30.0, gt=0, le=300)
    max_retries: int = Field(default=5, ge=0, le=10)
    retry_backoff_seconds: float = Field(default=1.0, ge=0, le=60)
    max_concurrent_requests: int = Field(default=3, ge=1, le=10)
    request_delay_seconds: float = Field(default=0.2, ge=0, le=60)
    max_url_length: int = Field(default=2000, ge=200, le=8000)

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, value: str) -> str:
        cleaned = value.strip().rstrip("/")
        if not cleaned.startswith(("https://", "http://")):
            raise ValueError("api.base_url must start with https:// or http://")
        if "/v2" not in cleaned:
            raise ValueError("api.base_url must point to the World Bank Indicators API v2")
        return cleaned


class ExtractionConfig(BaseModel):
    model_config = BASE_MODEL_CONFIG

    countries: list[str] = Field(default_factory=list)
    all_entities: bool = False
    include_aggregates: bool = False
    start_period: str = "2000"
    end_period: str = "2025"
    requested_frequency: str | None = None
    indicators: list[str] = Field(default_factory=list)
    source_ids: list[int] | None = None
    include_footnotes: bool = True
    max_indicators_per_request: int = Field(default=60, ge=1, le=60)

    @field_validator("countries")
    @classmethod
    def _clean_countries(cls, values: list[str]) -> list[str]:
        cleaned: list[str] = []
        seen: set[str] = set()
        for value in values:
            code = str(value).strip().upper()
            if not code:
                raise ValueError("extraction.countries must not contain empty values")
            if not code.replace("_", "").isalnum() or len(code) > 10:
                raise ValueError(f"Invalid entity code {value!r}")
            if code in seen:
                raise ValueError(f"Duplicate entity code in extraction.countries: {code}")
            seen.add(code)
            cleaned.append(code)
        return cleaned

    @field_validator("indicators")
    @classmethod
    def _clean_indicators(cls, values: list[str]) -> list[str]:
        cleaned: list[str] = []
        seen: set[str] = set()
        for value in values:
            code = str(value).strip()
            if not code:
                raise ValueError("extraction.indicators must not contain empty values")
            if any(ch.isspace() for ch in code):
                raise ValueError(f"Invalid indicator code {value!r}")
            if code in seen:
                raise ValueError(f"Duplicate indicator code in extraction.indicators: {code}")
            seen.add(code)
            cleaned.append(code)
        if not cleaned:
            raise ValueError("extraction.indicators must contain at least one indicator code")
        return cleaned

    @field_validator("source_ids")
    @classmethod
    def _clean_source_ids(cls, values: list[int] | None) -> list[int] | None:
        if values is None:
            return None
        cleaned = sorted({int(v) for v in values})
        if any(v <= 0 for v in cleaned):
            raise ValueError("extraction.source_ids must contain positive integers")
        return cleaned

    @field_validator("start_period")
    @classmethod
    def _validate_start_period(cls, value: str) -> str:
        try:
            return normalize_period(value)
        except ValueError as exc:
            raise ValueError(f"Invalid period {value!r}: {exc}") from exc

    @field_validator("end_period")
    @classmethod
    def _validate_end_period(cls, value: str) -> str:
        if str(value).strip().lower() == "current":
            return str(datetime.now(UTC).year)
        try:
            return normalize_period(value)
        except ValueError as exc:
            raise ValueError(f"Invalid period {value!r}: {exc}") from exc

    @field_validator("requested_frequency")
    @classmethod
    def _clean_frequency(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = str(value).strip()
        if not cleaned:
            raise ValueError("extraction.requested_frequency must be null or a non-empty string")
        return cleaned

    @model_validator(mode="after")
    def _validate_scope(self) -> ExtractionConfig:
        if period_order_key(self.start_period) > period_order_key(self.end_period):
            raise ValueError(
                f"Invalid period range: start_period {self.start_period!r} is after "
                f"end_period {self.end_period!r}"
            )
        if self.all_entities and self.countries:
            raise ValueError(
                "extraction.countries must be empty when extraction.all_entities is true"
            )
        if not self.all_entities and not self.countries:
            raise ValueError(
                "extraction.countries must contain at least one entity code unless all_entities is true"
            )
        return self


class StorageConfig(BaseModel):
    model_config = BASE_MODEL_CONFIG

    raw_format: Literal["json"] = "json"
    processed_format: Literal["parquet"] = "parquet"
    export_csv: bool = True
    overwrite_raw: bool = False
    partition_processed_by: str | None = None

    @field_validator("partition_processed_by")
    @classmethod
    def _validate_partitioning(cls, value: str | None) -> str | None:
        if value is not None:
            raise ValueError(
                "storage.partition_processed_by is not supported in this implementation; "
                "leave it as null"
            )
        return value


class QualityConfig(BaseModel):
    model_config = BASE_MODEL_CONFIG

    fail_on_unmapped_indicator: bool = True
    fail_on_unmapped_entity: bool = True
    fail_on_unexpected_duplicates: bool = True
    warn_on_missing_values: bool = True


class LoggingConfig(BaseModel):
    model_config = BASE_MODEL_CONFIG

    level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"


class ExtractionSettings(BaseModel):
    model_config = BASE_MODEL_CONFIG

    api: ApiConfig = Field(default_factory=ApiConfig)
    extraction: ExtractionConfig
    storage: StorageConfig = Field(default_factory=StorageConfig)
    quality: QualityConfig = Field(default_factory=QualityConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)


class ProjectPaths(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    root: Path
    config_file: Path
    data_dir: Path
    raw_dir: Path
    raw_metadata_dir: Path
    raw_observations_dir: Path
    processed_dir: Path
    exports_dir: Path
    manifests_dir: Path
    logs_dir: Path
    reports_dir: Path

    @classmethod
    def from_root(cls, root: Path, config_file: Path) -> ProjectPaths:
        root = root.resolve()
        data_dir = root / "data"
        return cls(
            root=root,
            config_file=config_file.resolve(),
            data_dir=data_dir,
            raw_dir=data_dir / "raw",
            raw_metadata_dir=data_dir / "raw" / "metadata",
            raw_observations_dir=data_dir / "raw" / "observations",
            processed_dir=data_dir / "processed",
            exports_dir=data_dir / "exports",
            manifests_dir=data_dir / "manifests",
            logs_dir=root / "logs",
            reports_dir=root / "reports",
        )

    def ensure_directories(self) -> None:
        for directory in (
            self.data_dir,
            self.raw_dir,
            self.raw_metadata_dir,
            self.raw_observations_dir,
            self.processed_dir,
            self.exports_dir,
            self.manifests_dir,
            self.logs_dir,
            self.reports_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)


class AppConfig(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    api: ApiConfig
    extraction: ExtractionConfig
    storage: StorageConfig
    quality: QualityConfig
    logging: LoggingConfig
    paths: ProjectPaths
    config_path: Path
    config_sha256: str
    config_text: str = Field(exclude=True)

    def settings_dict(self) -> dict:
        """The exact YAML configuration as a JSON-serialisable dict."""

        return {
            "api": self.api.model_dump(mode="json"),
            "extraction": self.extraction.model_dump(mode="json"),
            "storage": self.storage.model_dump(mode="json"),
            "quality": self.quality.model_dump(mode="json"),
            "logging": self.logging.model_dump(mode="json"),
        }


def load_config(
    config_path: str | Path = "config/extraction_config.yaml",
    project_root: str | Path | None = None,
) -> AppConfig:
    """Load and validate the YAML extraction configuration."""

    path = Path(config_path)
    if not path.is_absolute():
        base = Path(project_root).resolve() if project_root is not None else Path.cwd().resolve()
        path = base / path
    if not path.exists():
        raise ConfigError(f"Configuration file not found: {path}")
    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"Unable to read configuration file {path}: {exc}") from exc
    try:
        raw_data = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise ConfigError(f"Invalid YAML in {path}: {exc}") from exc
    if not isinstance(raw_data, dict):
        raise ConfigError(f"Configuration root must be a YAML mapping: {path}")
    try:
        settings = ExtractionSettings.model_validate(raw_data)
    except Exception as exc:  # pydantic.ValidationError has a readable multi-line message
        raise ConfigError(f"Configuration validation failed for {path}:\n{exc}") from exc

    root = (
        Path(project_root).resolve() if project_root is not None else path.parent.parent.resolve()
    )
    paths = ProjectPaths.from_root(root, path)
    sha = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
    return AppConfig(
        api=settings.api,
        extraction=settings.extraction,
        storage=settings.storage,
        quality=settings.quality,
        logging=settings.logging,
        paths=paths,
        config_path=path,
        config_sha256=sha,
        config_text=raw_text,
    )
