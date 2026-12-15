"""Pipeline orchestration: metadata, planning, extraction, cleaning, validation, publishing."""

from __future__ import annotations

import platform
import secrets
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version
from typing import Any

import pandas as pd

from .api_client import WorldBankClient
from .config import AppConfig
from .data_cleaner import CleanResult, clean_observations
from .data_validator import ValidationReport, validate_observations
from .exceptions import PipelineError
from .logging_utils import get_logger, setup_logging
from .metadata_extractor import (
    MetadataBundle,
    MetadataExtractionResult,
    MetadataExtractor,
    build_metadata_snapshot,
    load_metadata_bundle,
)
from .observation_extractor import ExtractionResult, ObservationExtractor
from .processed_storage import ProcessedStore
from .raw_storage import RawArchive
from .reporting import read_latest_manifest, write_run_reports
from .request_builder import ExtractionPlan, build_plan
from .schemas import build_data_dictionary, empty_frame

DATA_CHECK_IDS = {
    "schema",
    "indicator_mapping",
    "entity_mapping",
    "data_types",
    "missing_observations",
    "duplicate_keys",
    "units",
    "period_range",
    "aggregates",
    "source_consistency",
    "observations_present",
}

EXIT_CODES = {"SUCCESS": 0, "PARTIAL": 2, "FAILED": 1}

LIMITATIONS = [
    "Only annual/quarterly/monthly period strings in the forms YYYY, YYYYQ#, YYYYM## are parsed.",
    "Partitioned Parquet output is not implemented; one file per table is published.",
    "A partial run preserves previous observations for failed scopes and rows outside the current scope.",
    "The pipeline does not schedule itself; use an external cron/automation job for monthly refreshes.",
    "World Bank aggregates are retained only when extraction.include_aggregates is true.",
]


@dataclass
class RunResult:
    run_id: str
    command: str
    status: str
    exit_code: int
    manifest_path: str
    report_text: str
    report_json: str
    summary: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "command": self.command,
            "status": self.status,
            "exit_code": self.exit_code,
            "manifest_path": self.manifest_path,
            "report_text": self.report_text,
            "report_json": self.report_json,
            "summary": self.summary,
        }


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _new_run_id() -> str:
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H%M%SZ")
    return f"{stamp}_{secrets.token_hex(4)}"


def _relative(paths: Any, path: Any) -> str:
    from pathlib import Path

    return Path(path).resolve().relative_to(Path(paths.root).resolve()).as_posix()


def _environment() -> dict[str, Any]:
    packages = ["httpx", "pandas", "pyarrow", "pydantic", "PyYAML", "tenacity", "duckdb"]
    versions: dict[str, str] = {}
    for package in packages:
        try:
            versions[package] = version(package)
        except PackageNotFoundError:
            versions[package] = "not installed"
    return {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "packages": versions,
    }


def _validation_status(checks: list[Any]) -> str:
    has_fail = any(check.status == "FAIL" for check in checks)
    if has_fail:
        return "FAILED"
    has_material_warn = any(
        check.status == "WARN" and check.check_id not in {"missing_observations"}
        for check in checks
    )
    return "PARTIAL" if has_material_warn else "SUCCESS"


def _combine_validations(
    primary: ValidationReport, published: ValidationReport
) -> ValidationReport:
    """Use request/reconciliation checks from the new scope and data checks from the published table."""

    checks = [check for check in primary.checks if check.check_id not in DATA_CHECK_IDS]
    checks.extend(check for check in published.checks if check.check_id in DATA_CHECK_IDS)
    summary = dict(published.summary)
    for key in (
        "requests_completed",
        "requests_failed",
        "pages_retrieved",
        "raw_records_retrieved",
        "failed_request_records_discarded",
        "requested_indicators",
        "requested_entities",
        "requested_sources",
    ):
        summary[key] = primary.summary.get(key)
    status = _validation_status(checks)
    return ValidationReport(
        checks=checks,
        summary=summary,
        status=status,
        passed=not any(check.status == "FAIL" for check in checks),
    )


class Pipeline:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.paths = config.paths
        self.paths.ensure_directories()
        self.logger = get_logger("pipeline")

    def _start(self, command: str) -> tuple[str, str]:
        run_id = _new_run_id()
        setup_logging(
            self.config.logging.level, self.paths.logs_dir / "pipeline.log", run_id=run_id
        )
        self.logger = get_logger("pipeline")
        started_at = _now()
        self.logger.info(
            "pipeline run started",
            extra={"event": "run_start", "command": command, "run_id": run_id},
        )
        return run_id, started_at

    def _finalize(self, manifest: dict[str, Any], command: str, run_id: str) -> RunResult:
        manifest["status"] = manifest.get("status", "FAILED")
        manifest.setdefault("files", {})
        written = write_run_reports(manifest, self.paths)
        exit_code = EXIT_CODES.get(manifest["status"], 1)
        self.logger.info(
            "pipeline run finished",
            extra={
                "event": "run_finished",
                "command": command,
                "status": manifest["status"],
                "exit_code": exit_code,
            },
        )
        return RunResult(
            run_id=run_id,
            command=command,
            status=manifest["status"],
            exit_code=exit_code,
            manifest_path=written["manifest"],
            report_text=written["report_text"],
            report_json=written["report_json"],
            summary=manifest.get("summary", {}),
        )

    def _base_manifest(
        self,
        run_id: str,
        command: str,
        started_at: str,
        *,
        metadata_info: dict[str, Any] | None = None,
        plan: ExtractionPlan | None = None,
        extraction: ExtractionResult | None = None,
        cleaning: CleanResult | None = None,
        validation: ValidationReport | None = None,
        raw_archive: RawArchive | None = None,
        processed: dict[str, Any] | None = None,
        warnings: list[str] | None = None,
        errors: list[str] | None = None,
        summary: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        finished_at = _now()
        started_dt = datetime.fromisoformat(started_at)
        finished_dt = datetime.fromisoformat(finished_at)
        scope = self._scope_dict(plan)
        requests = (
            extraction.to_dict()
            if extraction is not None
            else {
                "status": "not_run",
                "requests_completed": 0,
                "requests_failed": 0,
                "pages_retrieved": 0,
                "raw_records_retrieved": 0,
                "failed_request_records_discarded": 0,
                "retries": 0,
                "details": [],
            }
        )
        raw_stats: dict[str, Any] = {}
        if raw_archive is not None:
            raw_stats = raw_archive.category_stats()
            raw_stats["created"] = raw_stats.get("total_files", 0) > 0
            raw_stats["metadata_root"] = _relative(self.paths, self.paths.raw_metadata_dir / run_id)
            raw_stats["observations_root"] = _relative(
                self.paths, self.paths.raw_observations_dir / run_id
            )
        else:
            raw_stats = {"created": False, "total_files": 0}

        manifest = {
            "run_id": run_id,
            "command": command,
            "status": "FAILED",
            "started_at": started_at,
            "finished_at": finished_at,
            "duration_seconds": round((finished_dt - started_dt).total_seconds(), 3),
            "config": self.config.settings_dict(),
            "config_path": str(self.config.config_path),
            "config_sha256": self.config.config_sha256,
            "config_yaml": self.config.config_text,
            "metadata": metadata_info or {},
            "scope": scope,
            "plan": plan.to_dict() if plan is not None else {},
            "requests": requests,
            "raw_archive": raw_stats,
            "cleaning": cleaning.stats if cleaning is not None else {},
            "processed": processed or {},
            "validation": validation.to_dict()
            if validation is not None
            else {
                "status": "NOT_RUN",
                "passed": None,
                "summary": {},
                "checks": [],
                "not_run": True,
            },
            "warnings": warnings or [],
            "errors": errors or [],
            "limitations": LIMITATIONS,
            "environment": _environment(),
            "files": {},
            "summary": summary or {},
        }
        if manifest["validation"].get("passed") is None:
            manifest["validation"]["not_run"] = True
        return manifest

    def _scope_dict(self, plan: ExtractionPlan | None) -> dict[str, Any]:
        if plan is not None:
            return {
                "sources_requested": plan.sources_requested,
                "source_ids": plan.source_ids,
                "entities_requested": plan.entities_requested,
                "entity_codes": [entity.entity_code for entity in plan.entities],
                "indicators_requested": plan.indicators_requested,
                "indicator_codes": [indicator.indicator_code for indicator in plan.indicators],
                "period": {
                    "start": self.config.extraction.start_period,
                    "end": self.config.extraction.end_period,
                },
                "include_aggregates": self.config.extraction.include_aggregates,
                "requested_frequency": self.config.extraction.requested_frequency,
            }
        return {
            "sources_requested": 0,
            "source_ids": self.config.extraction.source_ids or [],
            "entities_requested": len(self.config.extraction.countries),
            "entity_codes": self.config.extraction.countries,
            "indicators_requested": len(self.config.extraction.indicators),
            "indicator_codes": self.config.extraction.indicators,
            "period": {
                "start": self.config.extraction.start_period,
                "end": self.config.extraction.end_period,
            },
            "include_aggregates": self.config.extraction.include_aggregates,
            "requested_frequency": self.config.extraction.requested_frequency,
        }

    def _metadata_info(
        self, result: MetadataExtractionResult | None, snapshot: dict[str, Any] | None
    ) -> dict[str, Any]:
        if result is not None:
            return {
                "run_id": result.bundle.snapshot.get("run_id"),
                "refreshed": True,
                "extracted_at": result.extracted_at,
                "counts": result.bundle.counts(),
                "endpoints": result.endpoint_stats,
                "snapshot": "data/processed/metadata_snapshot.json",
            }
        snapshot = snapshot or {}
        return {
            "run_id": snapshot.get("run_id"),
            "refreshed": False,
            "extracted_at": snapshot.get("extracted_at"),
            "counts": snapshot.get("counts", {}),
            "endpoints": snapshot.get("endpoint_stats", {}),
            "snapshot": "data/processed/metadata_snapshot.json",
        }

    def _write_metadata(
        self, bundle: MetadataBundle, result: MetadataExtractionResult | None
    ) -> dict[str, Any]:
        store = ProcessedStore(self.config)
        table_results = store.write_metadata_tables(bundle.to_frames())
        snapshot = (
            build_metadata_snapshot(result, self.config)
            if result is not None
            else dict(bundle.snapshot)
        )
        snapshot_path = store.write_metadata_snapshot(snapshot)
        files: list[str] = []
        csv_files: list[str] = []
        for table_result in table_results.values():
            files.append(table_result["files"]["parquet"])
            if "csv" in table_result["files"]:
                csv_files.append(table_result["files"]["csv"])
        return {
            "table_results": table_results,
            "snapshot_path": snapshot_path,
            "files": files,
            "csv_files": csv_files,
            "counts": bundle.counts(),
        }

    def _data_dictionary(
        self,
        bundle: MetadataBundle,
        observations: pd.DataFrame,
        metadata_info: dict[str, Any],
        plan: ExtractionPlan | None,
        run_id: str,
        started_at: str,
        extraction: ExtractionResult | None,
    ) -> list[str]:
        frames = bundle.to_frames()
        frames["observations"] = observations
        failed_requests = []
        if extraction is not None:
            failed_requests = [
                {"index": result.request.index, "error": result.error}
                for result in extraction.request_results
                if result.status == "failed"
            ]
        provenance = {
            "run_id": run_id,
            "started_at": started_at,
            "metadata_snapshot_run_id": metadata_info.get("run_id"),
            "metadata_extracted_at": metadata_info.get("extracted_at"),
            "api": {
                "name": "World Bank Indicators API",
                "version": "v2",
                "base_url": self.config.api.base_url,
            },
            "requested_period": {
                "start": self.config.extraction.start_period,
                "end": self.config.extraction.end_period,
            },
            "sources": [
                {"source_id": source_id}
                for source_id in (plan.source_ids if plan is not None else [])
            ],
            "indicators": [
                {
                    "indicator_code": indicator.indicator_code,
                    "indicator_name": indicator.indicator_name,
                    "unit": indicator.unit,
                    "source_id": indicator.source_id,
                }
                for indicator in (plan.indicators if plan is not None else [])
            ],
            "entities": [
                {
                    "entity_code": entity.entity_code,
                    "name": entity.name,
                    "entity_type": entity.entity_type,
                }
                for entity in (plan.entities if plan is not None else [])
            ],
            "failed_requests": failed_requests,
            "source_last_updated": (
                sorted(
                    {str(value) for value in observations["source_last_updated"].dropna().unique()}
                )
                if "source_last_updated" in observations.columns
                else []
            ),
        }
        data_dictionary = build_data_dictionary(
            frames=frames,
            metadata_snapshot=bundle.snapshot,
            config=self.config.settings_dict(),
            provenance=provenance,
            generated_at=_now(),
        )
        return ProcessedStore(self.config).write_data_dictionary(data_dictionary)

    def metadata(self) -> RunResult:
        run_id, started_at = self._start("metadata")
        raw_archive = RawArchive(self.paths, run_id, overwrite=self.config.storage.overwrite_raw)
        try:
            with WorldBankClient(self.config.api) as client:
                result = MetadataExtractor(
                    client=client,
                    raw_archive=raw_archive,
                    config=self.config,
                    run_id=run_id,
                ).extract()
            written = self._write_metadata(result.bundle, result)
            dd_paths = self._data_dictionary(
                result.bundle,
                pd.DataFrame(),
                self._metadata_info(result, None),
                None,
                run_id,
                started_at,
                None,
            )
            processed = {
                "parquet_created": True,
                "observations": 0,
                "files": written["files"],
                "csv_files": written["csv_files"],
                "counts": written["counts"],
                "data_dictionary": dd_paths,
                "merge": {},
            }
            processed["files"].extend(dd_paths)
            manifest = self._base_manifest(
                run_id,
                "metadata",
                started_at,
                metadata_info=self._metadata_info(result, None),
                raw_archive=raw_archive,
                processed=processed,
                summary={"counts": written["counts"], "run_id": run_id},
            )
            manifest["files"]["data_dictionary"] = dd_paths[0]
            manifest["status"] = "SUCCESS"
            return self._finalize(manifest, "metadata", run_id)
        except Exception as exc:
            self.logger.exception("metadata command failed")
            manifest = self._base_manifest(
                run_id,
                "metadata",
                started_at,
                raw_archive=raw_archive,
                errors=[f"{type(exc).__name__}: {exc}"],
            )
            manifest["status"] = "FAILED"
            return self._finalize(manifest, "metadata", run_id)

    def plan(self) -> RunResult:
        run_id, started_at = self._start("plan")
        try:
            bundle = load_metadata_bundle(self.paths)
            plan = build_plan(self.config, bundle)
            metadata_info = self._metadata_info(None, bundle.snapshot)
            manifest = self._base_manifest(
                run_id,
                "plan",
                started_at,
                metadata_info=metadata_info,
                plan=plan,
                warnings=plan.warnings,
                summary={
                    "run_id": run_id,
                    "plan": plan.to_dict(),
                },
            )
            manifest["status"] = "SUCCESS"
            return self._finalize(manifest, "plan", run_id)
        except Exception as exc:
            self.logger.exception("plan command failed")
            manifest = self._base_manifest(
                run_id,
                "plan",
                started_at,
                errors=[f"{type(exc).__name__}: {exc}"],
            )
            manifest["status"] = "FAILED"
            return self._finalize(manifest, "plan", run_id)

    def run(self, refresh_metadata: bool = True) -> RunResult:
        return self._run("run", refresh_metadata=refresh_metadata)

    def extract(self) -> RunResult:
        return self._run("extract", refresh_metadata=False)

    def _run(self, command: str, refresh_metadata: bool) -> RunResult:
        run_id, started_at = self._start(command)
        raw_archive = RawArchive(self.paths, run_id, overwrite=self.config.storage.overwrite_raw)
        bundle: MetadataBundle | None = None
        metadata_result: MetadataExtractionResult | None = None
        metadata_written: dict[str, Any] | None = None
        metadata_info: dict[str, Any] = {}
        plan: ExtractionPlan | None = None
        extraction: ExtractionResult | None = None
        cleaning: CleanResult | None = None
        primary_validation: ValidationReport | None = None
        final_validation: ValidationReport | None = None
        published: pd.DataFrame | None = None
        merge_stats: dict[str, Any] = {}
        observation_write: dict[str, Any] | None = None
        data_dictionary_paths: list[str] = []
        warnings: list[str] = []
        errors: list[str] = []

        try:
            # 1. Metadata: refresh for `run`, use existing snapshot for `extract`.
            if refresh_metadata:
                with WorldBankClient(self.config.api) as client:
                    metadata_result = MetadataExtractor(
                        client=client,
                        raw_archive=raw_archive,
                        config=self.config,
                        run_id=run_id,
                    ).extract()
                metadata_written = self._write_metadata(metadata_result.bundle, metadata_result)
                bundle = metadata_result.bundle
                metadata_info = self._metadata_info(metadata_result, None)
            else:
                bundle = load_metadata_bundle(self.paths)
                metadata_info = self._metadata_info(None, bundle.snapshot)
            warnings.extend(self._metadata_warnings(metadata_info))

            # 2. Validate the configured scope and build the request plan.
            plan = build_plan(self.config, bundle)
            warnings.extend(plan.warnings)
            if not plan.requests:
                raise PipelineError("The configured scope produced zero observation requests")

            # 3. Extract observations.
            with WorldBankClient(self.config.api) as client:
                extraction = ObservationExtractor(
                    client=client,
                    raw_archive=raw_archive,
                    config=self.config,
                    run_id=run_id,
                ).extract(plan)
            for result in extraction.request_results:
                if result.error:
                    errors.append(
                        f"Request {result.request.index} (source {result.request.source_id}) failed: {result.error}"
                    )

            # 4. Clean and normalize.
            cleaning = clean_observations(extraction.raw_observations, bundle, self.config, run_id)

            # 5. Validate the newly cleaned scope before publishing.
            primary_validation = validate_observations(
                cleaning.frame,
                bundle,
                self.config,
                extraction=extraction,
                cleaning_stats=cleaning.stats,
                plan=plan,
            )
            publish_allowed = primary_validation.passed and extraction.requests_completed > 0

            store = ProcessedStore(self.config)
            if publish_allowed:
                existing = store.read_observations()
                published, merge_stats = store.merge_observations(
                    existing=existing,
                    new=cleaning.frame,
                    full_success=extraction.requests_failed == 0,
                    successful_scopes=extraction.successful_scopes,
                )
                observation_write = store.write_observations(published)
                published_validation = validate_observations(
                    published,
                    bundle,
                    self.config,
                    extraction=None,
                    cleaning_stats=None,
                    plan=plan,
                )
                final_validation = _combine_validations(primary_validation, published_validation)
            else:
                final_validation = primary_validation
                published = None

            # 6. Data dictionary and provenance.
            data_dictionary_paths = self._data_dictionary(
                bundle,
                published if published is not None else empty_frame("observations"),
                metadata_info,
                plan,
                run_id,
                started_at,
                extraction,
            )

            # 7. Assemble processed output description.
            files: list[str] = []
            csv_files: list[str] = []
            if metadata_written is not None:
                files.extend(metadata_written["files"])
                csv_files.extend(metadata_written["csv_files"])
            if observation_write is not None:
                files.append(observation_write["files"]["parquet"])
                if "csv" in observation_write["files"]:
                    csv_files.append(observation_write["files"]["csv"])
            files.extend(data_dictionary_paths)

            processed = {
                "parquet_created": observation_write is not None,
                "observations": int(len(published)) if published is not None else 0,
                "cleaned_observations": int(len(cleaning.frame)) if cleaning is not None else 0,
                "files": files,
                "csv_files": csv_files,
                "counts": {
                    **(metadata_written["counts"] if metadata_written is not None else {}),
                    "observations": int(len(published)) if published is not None else 0,
                },
                "merge": merge_stats,
                "data_dictionary": data_dictionary_paths,
                "observation_write": observation_write or {},
            }
            warnings.extend(
                f"[{check.status}] {check.check_id}: {check.details}"
                for check in final_validation.checks
                if check.status == "WARN"
            )
            status = "FAILED"
            if extraction.requests_completed > 0 and final_validation.passed:
                if extraction.requests_failed > 0 or final_validation.status == "PARTIAL":
                    status = "PARTIAL"
                else:
                    status = "SUCCESS"
            manifest = self._base_manifest(
                run_id,
                command,
                started_at,
                metadata_info=metadata_info,
                plan=plan,
                extraction=extraction,
                cleaning=cleaning,
                validation=final_validation,
                raw_archive=raw_archive,
                processed=processed,
                warnings=warnings,
                errors=errors,
                summary={
                    "run_id": run_id,
                    "observations": int(len(published)) if published is not None else 0,
                    "requests_completed": extraction.requests_completed,
                    "requests_failed": extraction.requests_failed,
                    "validation_status": final_validation.status,
                    "merge": merge_stats,
                },
            )
            manifest["files"]["data_dictionary"] = (
                data_dictionary_paths[0] if data_dictionary_paths else ""
            )
            manifest["files"]["parquet"] = [path for path in files if path.endswith(".parquet")]
            manifest["files"]["csv"] = csv_files
            manifest["status"] = status
            return self._finalize(manifest, command, run_id)
        except Exception as exc:
            self.logger.exception("%s command failed", command)
            errors.append(f"{type(exc).__name__}: {exc}")
            processed = {
                "parquet_created": observation_write is not None,
                "observations": int(len(published)) if published is not None else 0,
                "cleaned_observations": int(len(cleaning.frame)) if cleaning is not None else 0,
                "files": data_dictionary_paths,
                "csv_files": [],
                "counts": {},
                "merge": merge_stats,
                "data_dictionary": data_dictionary_paths,
            }
            manifest = self._base_manifest(
                run_id,
                command,
                started_at,
                metadata_info=metadata_info,
                plan=plan,
                extraction=extraction,
                cleaning=cleaning,
                validation=final_validation or primary_validation,
                raw_archive=raw_archive,
                processed=processed,
                warnings=warnings,
                errors=errors,
            )
            manifest["status"] = "FAILED"
            return self._finalize(manifest, command, run_id)

    @staticmethod
    def _metadata_warnings(metadata_info: dict[str, Any]) -> list[str]:
        warnings: list[str] = []
        counts = metadata_info.get("counts", {})
        for name, count in counts.items():
            if int(count) == 0:
                warnings.append(f"Metadata catalog {name} is empty")
        return warnings

    def validate(self) -> RunResult:
        run_id, started_at = self._start("validate")
        try:
            bundle = load_metadata_bundle(self.paths)
            store = ProcessedStore(self.config)
            observations = store.read_observations(required=True)
            report = validate_observations(
                observations,
                bundle,
                self.config,
                extraction=None,
                cleaning_stats=None,
                plan=None,
            )
            warnings: list[str] = []
            latest = read_latest_manifest(self.paths)
            if latest is not None and latest.get("config_sha256") != self.config.config_sha256:
                warnings.append(
                    "The current configuration differs from the configuration recorded in the latest run manifest"
                )
            warnings.extend(
                f"[{check.status}] {check.check_id}: {check.details}"
                for check in report.checks
                if check.status == "WARN"
            )
            processed = {
                "parquet_created": True,
                "observations": int(len(observations)),
                "files": ["data/processed/observations.parquet"],
                "csv_files": [],
                "counts": {"observations": int(len(observations))},
                "merge": {},
            }
            manifest = self._base_manifest(
                run_id,
                "validate",
                started_at,
                metadata_info=self._metadata_info(None, bundle.snapshot),
                validation=report,
                processed=processed,
                warnings=warnings,
                summary={"run_id": run_id, "observations": int(len(observations))},
            )
            manifest["status"] = report.status
            return self._finalize(manifest, "validate", run_id)
        except Exception as exc:
            self.logger.exception("validate command failed")
            manifest = self._base_manifest(
                run_id,
                "validate",
                started_at,
                errors=[f"{type(exc).__name__}: {exc}"],
            )
            manifest["status"] = "FAILED"
            return self._finalize(manifest, "validate", run_id)
