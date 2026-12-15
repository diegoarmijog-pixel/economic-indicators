"""Command-line interface for the World Bank extraction pipeline."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .config import load_config
from .exceptions import ConfigError
from .pipeline import Pipeline, RunResult


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m worldbank_pipeline",
        description=(
            "Extract, validate and publish World Bank Indicators API v2 datasets. "
            "Exit codes: 0=SUCCESS, 2=PARTIAL, 1=FAILED."
        ),
    )
    parser.add_argument(
        "--config",
        default="config/extraction_config.yaml",
        help="Path to the YAML extraction configuration (default: config/extraction_config.yaml)",
    )
    subparsers = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    metadata = subparsers.add_parser(
        "metadata", help="Download/refresh metadata catalogs and publish metadata tables"
    )
    metadata.add_argument("--config", default=argparse.SUPPRESS, help=argparse.SUPPRESS)

    plan = subparsers.add_parser(
        "plan", help="Preview the validated request plan without downloading observations"
    )
    plan.add_argument("--config", default=argparse.SUPPRESS, help=argparse.SUPPRESS)

    extract = subparsers.add_parser(
        "extract",
        help="Extract observations using the existing metadata snapshot, validate and publish",
    )
    extract.add_argument("--config", default=argparse.SUPPRESS, help=argparse.SUPPRESS)

    run = subparsers.add_parser(
        "run", help="Refresh metadata, extract observations, validate and publish"
    )
    run.add_argument(
        "--no-refresh-metadata",
        action="store_true",
        help="Reuse the existing metadata snapshot instead of refreshing metadata",
    )
    run.add_argument("--config", default=argparse.SUPPRESS, help=argparse.SUPPRESS)

    validate = subparsers.add_parser("validate", help="Validate the most recent processed dataset")
    validate.add_argument("--config", default=argparse.SUPPRESS, help=argparse.SUPPRESS)

    export_dashboard = subparsers.add_parser(
        "export-dashboard",
        help="Export the processed tables as the static dashboard JSON payload",
    )
    export_dashboard.add_argument(
        "--out",
        default=None,
        help="Output path (default: dashboard/public/data/dashboard.json)",
    )
    export_dashboard.add_argument("--config", default=argparse.SUPPRESS, help=argparse.SUPPRESS)

    return parser


def _print_plan(result: RunResult) -> None:
    plan = result.summary.get("plan", {})
    print(f"Run ID: {result.run_id}")
    print(f"Status: {result.status}")
    print(f"Sources: {plan.get('sources_requested', 0)}")
    print(f"Entities: {plan.get('entities_requested', 0)}")
    print(f"Indicators: {plan.get('indicators_requested', 0)}")
    print(f"Planned requests: {plan.get('request_count', 0)}")
    for request in plan.get("requests", []):
        print(
            f"  [{request['index']}] source={request['source_id']} "
            f"countries={request['country_count']} indicators={request['indicator_count']} "
            f"url_length={request['url_length']}"
        )
        print(f"      {request['url']}")
    for warning in plan.get("warnings", []):
        print(f"WARNING: {warning}")
    print(f"Manifest: {result.manifest_path}")
    print(f"Report: {result.report_text}")


def _print_result(result: RunResult, config_path: Path) -> None:
    print(f"Run ID: {result.run_id}")
    print(f"Command: {result.command}")
    print(f"Status: {result.status}")
    summary = result.summary
    if "observations" in summary:
        print(f"Processed observations: {summary['observations']}")
    if "requests_completed" in summary:
        print(f"Requests completed: {summary['requests_completed']}")
        print(f"Requests failed: {summary['requests_failed']}")
    if "counts" in summary:
        print("Metadata counts: " + ", ".join(f"{k}={v}" for k, v in summary["counts"].items()))
    print(f"Manifest: {result.manifest_path}")
    print(f"Report (text): {result.report_text}")
    print(f"Report (JSON): {result.report_json}")
    if result.status == "FAILED":
        manifest_path = Path(result.manifest_path)
        if not manifest_path.is_absolute():
            manifest_path = config_path.parent.parent / manifest_path
        try:
            manifest: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
            for error in manifest.get("errors", []):
                print(f"ERROR: {error}", file=sys.stderr)
        except (OSError, json.JSONDecodeError):
            pass


def _export_dashboard(config: Any, destination: str | None) -> int:
    from .dashboard_export import write_dashboard_payload

    try:
        target = write_dashboard_payload(
            config, Path(destination).expanduser().resolve() if destination else None
        )
    except Exception as exc:  # noqa: BLE001 - surface a clean CLI error
        print(f"Dashboard export failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(f"Dashboard payload: {target}")
    print("Next: cd dashboard && npm install && npm run dev")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1

    if args.command == "export-dashboard":
        return _export_dashboard(config, args.out)

    pipeline = Pipeline(config)
    try:
        if args.command == "metadata":
            result = pipeline.metadata()
            _print_result(result, config.config_path)
        elif args.command == "plan":
            result = pipeline.plan()
            _print_plan(result)
        elif args.command == "extract":
            result = pipeline.extract()
            _print_result(result, config.config_path)
        elif args.command == "run":
            result = pipeline.run(refresh_metadata=not args.no_refresh_metadata)
            _print_result(result, config.config_path)
        elif args.command == "validate":
            result = pipeline.validate()
            _print_result(result, config.config_path)
        else:  # pragma: no cover - argparse enforces a command
            parser.error(f"Unknown command: {args.command}")
            return 1
    except Exception as exc:  # Defensive: pipeline normally writes a failure report.
        print(f"Unexpected error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return result.exit_code
