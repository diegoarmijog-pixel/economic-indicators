"""Run manifests and human/machine-readable extraction reports."""

from __future__ import annotations

import json
from typing import Any

from .config import ProjectPaths
from .processed_storage import ProcessedStore


def _yes_no(value: Any) -> str:
    return "YES" if value else "NO"


def _get(data: dict[str, Any] | None, *keys: str, default: Any = None) -> Any:
    current: Any = data
    for key in keys:
        if not isinstance(current, dict) or key not in current:
            return default
        current = current[key]
    return current


def render_text_report(manifest: dict[str, Any]) -> str:
    """Render the text report entirely from actual manifest values."""

    scope = manifest.get("scope", {})
    requests = manifest.get("requests", {})
    processed = manifest.get("processed", {})
    cleaning = manifest.get("cleaning", {})
    validation = manifest.get("validation", {})
    summary = validation.get("summary", {})
    merge = processed.get("merge", {})
    metadata = manifest.get("metadata", {})
    files = manifest.get("files", {})
    raw_archive = manifest.get("raw_archive", {})

    lines: list[str] = []
    lines.append("WORLD BANK DATA EXTRACTION REPORT")
    lines.append("=================================")
    lines.append(f"Run ID: {manifest.get('run_id', '')}")
    lines.append(f"Command: {manifest.get('command', '')}")
    lines.append(f"Started: {manifest.get('started_at', '')}")
    lines.append(f"Finished: {manifest.get('finished_at', '')}")
    lines.append(f"Status: {manifest.get('status', '')}")
    lines.append("")
    lines.append(f"Sources requested: {scope.get('sources_requested', 0)}")
    lines.append(f"Entities requested: {scope.get('entities_requested', 0)}")
    lines.append(f"Indicators requested: {scope.get('indicators_requested', 0)}")
    lines.append(
        f"Requested period: {_get(scope, 'period', 'start', default='')} to "
        f"{_get(scope, 'period', 'end', default='')}"
    )
    lines.append("")
    lines.append(f"Requests completed: {requests.get('requests_completed', 0)}")
    lines.append(f"Requests failed: {requests.get('requests_failed', 0)}")
    lines.append(f"Pages retrieved: {requests.get('pages_retrieved', 0)}")
    lines.append(f"Raw records retrieved: {requests.get('raw_records_retrieved', 0)}")
    lines.append(
        f"Failed-request records discarded: {requests.get('failed_request_records_discarded', 0)}"
    )
    lines.append(f"Processed observations: {processed.get('observations', 0)}")
    lines.append(f"Observations cleaned (before merge): {cleaning.get('observations', 0)}")
    lines.append(
        f"Missing values: {summary.get('missing_values', cleaning.get('missing_values', 0))}"
    )
    lines.append(f"Duplicate keys: {summary.get('duplicate_keys', 0)}")
    lines.append(f"Unmapped indicators: {summary.get('unmapped_indicators', 0)}")
    lines.append(f"Unmapped entities: {summary.get('unmapped_entities', 0)}")
    lines.append("")
    lines.append(f"Raw archive created: {_yes_no(raw_archive.get('created'))}")
    lines.append(f"Processed Parquet created: {_yes_no(processed.get('parquet_created'))}")
    if validation.get("not_run"):
        lines.append("Validation passed: NOT RUN")
    else:
        lines.append(f"Validation passed: {_yes_no(validation.get('passed'))}")
    lines.append("")
    lines.append("Changes vs previous processed dataset:")
    lines.append(f"Inserted: {merge.get('inserted', 0)}")
    lines.append(f"Changed: {merge.get('changed', 0)}")
    lines.append(f"Unchanged: {merge.get('unchanged', 0)}")
    lines.append(f"Removed: {merge.get('removed', 0)}")
    lines.append(
        "Preserved rows for failed/out-of-scope scopes: "
        f"{merge.get('preserved_rows_for_failed_or_out_of_scope', 0)}"
    )
    lines.append("")
    lines.append(f"Metadata snapshot run ID: {metadata.get('run_id', '')}")
    endpoint_stats = metadata.get("endpoints", {})
    if endpoint_stats:
        parts = [
            f"{name}={stats.get('records', 0)} records/{stats.get('pages_retrieved', 0)} pages"
            for name, stats in endpoint_stats.items()
        ]
        lines.append("Metadata catalogs: " + "; ".join(parts))
    lines.append(f"Raw archive files: {raw_archive.get('total_files', 0)}")
    lines.append("")
    lines.append("Processed files:")
    for path in processed.get("files", []):
        lines.append(f"  - {path}")
    if files.get("data_dictionary"):
        lines.append(f"Data dictionary: {files['data_dictionary']}")
    lines.append("")
    lines.append("Validation checks:")
    checks = validation.get("checks", [])
    if checks:
        for check in checks:
            lines.append(
                f"[{check.get('status', '')}] {check.get('check')}: "
                f"{check.get('description', '')} -- {check.get('details', '')}"
            )
    else:
        lines.append("(none)")
    lines.append("")
    failed_details = [
        detail for detail in requests.get("details", []) if detail.get("status") == "failed"
    ]
    lines.append("Failed requests:")
    if failed_details:
        for detail in failed_details:
            lines.append(
                f"  - request {detail.get('index')} (source {detail.get('source_id')}): "
                f"{detail.get('error')}"
            )
    else:
        lines.append("  (none)")
    lines.append("")
    warnings = manifest.get("warnings", [])
    lines.append("Warnings:")
    if warnings:
        for warning in warnings:
            lines.append(f"  - {warning}")
    else:
        lines.append("  (none)")
    errors = manifest.get("errors", [])
    if errors:
        lines.append("")
        lines.append("Errors:")
        for error in errors:
            lines.append(f"  - {error}")
    lines.append("")
    lines.append("Files:")
    for key in ("manifest", "report_text", "report_json", "data_dictionary", "log"):
        if files.get(key):
            lines.append(f"  {key}: {files[key]}")
    lines.append("")
    lines.append("Limitations:")
    for limitation in manifest.get("limitations", []):
        lines.append(f"  - {limitation}")
    lines.append("")
    return "\n".join(lines)


def write_run_reports(manifest: dict[str, Any], paths: ProjectPaths) -> dict[str, str]:
    """Write manifest JSON, report JSON and report text, then update the latest pointer."""

    run_id = str(manifest["run_id"])
    manifest_path = paths.manifests_dir / f"{run_id}.json"
    report_json = paths.reports_dir / f"extraction_report_{run_id}.json"
    report_text = paths.reports_dir / f"extraction_report_{run_id}.txt"
    manifest.setdefault("files", {})
    manifest["files"]["manifest"] = (
        manifest_path.resolve().relative_to(paths.root.resolve()).as_posix()
    )
    manifest["files"]["report_json"] = (
        report_json.resolve().relative_to(paths.root.resolve()).as_posix()
    )
    manifest["files"]["report_text"] = (
        report_text.resolve().relative_to(paths.root.resolve()).as_posix()
    )
    manifest["files"]["log"] = (
        (paths.logs_dir / "pipeline.log").resolve().relative_to(paths.root.resolve()).as_posix()
    )

    ProcessedStore.write_json(manifest_path, manifest)
    ProcessedStore.write_json(report_json, manifest)
    report_text.parent.mkdir(parents=True, exist_ok=True)
    text = render_text_report(manifest)
    temp = report_text.with_suffix(report_text.suffix + ".tmp")
    temp.write_text(text, encoding="utf-8")
    temp.replace(report_text)

    latest = {
        "run_id": run_id,
        "status": manifest.get("status"),
        "finished_at": manifest.get("finished_at"),
        "manifest": manifest["files"]["manifest"],
        "report_text": manifest["files"]["report_text"],
        "report_json": manifest["files"]["report_json"],
    }
    ProcessedStore.write_json(paths.manifests_dir / "latest.json", latest)
    return {
        "manifest": manifest["files"]["manifest"],
        "report_json": manifest["files"]["report_json"],
        "report_text": manifest["files"]["report_text"],
        "latest": "data/manifests/latest.json",
    }


def read_latest_manifest(paths: ProjectPaths) -> dict[str, Any] | None:
    latest_path = paths.manifests_dir / "latest.json"
    if not latest_path.exists():
        return None
    try:
        latest = json.loads(latest_path.read_text(encoding="utf-8"))
        manifest_path = paths.root / latest["manifest"]
        return json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, KeyError, json.JSONDecodeError):
        return None
