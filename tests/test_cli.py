"""CLI parsing, command dispatch and exit-code tests."""

from __future__ import annotations

import json

import worldbank_pipeline.cli as cli_module
from worldbank_pipeline.cli import build_parser, main
from worldbank_pipeline.pipeline import RunResult


class StubPipeline:
    calls: list[tuple[str, object]] = []
    status = "SUCCESS"
    exit_code = 0

    def __init__(self, config):
        self.config = config

    def _result(self, command: str, summary=None) -> RunResult:
        return RunResult(
            run_id="run-test",
            command=command,
            status=self.status,
            exit_code=self.exit_code,
            manifest_path="data/manifests/run-test.json",
            report_text="reports/extraction_report_run-test.txt",
            report_json="reports/extraction_report_run-test.json",
            summary=summary or {},
        )

    def metadata(self):
        self.calls.append(("metadata", None))
        return self._result("metadata", {"counts": {"sources": 1}})

    def plan(self):
        self.calls.append(("plan", None))
        return self._result("plan", {"plan": {"request_count": 0, "requests": [], "warnings": []}})

    def extract(self):
        self.calls.append(("extract", None))
        return self._result(
            "extract", {"observations": 1, "requests_completed": 1, "requests_failed": 0}
        )

    def run(self, refresh_metadata=True):
        self.calls.append(("run", refresh_metadata))
        return self._result(
            "run", {"observations": 1, "requests_completed": 1, "requests_failed": 0}
        )

    def validate(self):
        self.calls.append(("validate", None))
        return self._result("validate", {"observations": 1})


def install_stub(monkeypatch, *, status="SUCCESS", exit_code=0):
    StubPipeline.calls = []
    StubPipeline.status = status
    StubPipeline.exit_code = exit_code
    monkeypatch.setattr(cli_module, "Pipeline", StubPipeline)
    return StubPipeline


def test_parser_exposes_required_commands_and_help():
    parser = build_parser()
    help_text = parser.format_help()
    for command in ("metadata", "plan", "extract", "run", "validate"):
        assert command in help_text
    args = parser.parse_args(["run", "--no-refresh-metadata", "--config", "custom.yaml"])
    assert args.command == "run"
    assert args.no_refresh_metadata is True
    assert args.config == "custom.yaml"
    args = parser.parse_args(["metadata", "--config", "custom.yaml"])
    assert args.command == "metadata"
    assert args.config == "custom.yaml"


def test_cli_dispatches_each_command_and_returns_exit_code(tmp_path, monkeypatch, capsys):
    install_stub(monkeypatch)
    config_path = tmp_path / "config" / "extraction_config.yaml"
    config_path.parent.mkdir()
    config_path.write_text(
        """
api:
  base_url: "https://api.worldbank.org/v2"
extraction:
  countries: ["CHL"]
  indicators: ["NY.GDP.MKTP.CD"]
""",
        encoding="utf-8",
    )
    for command in ("metadata", "plan", "extract", "run", "validate"):
        exit_code = main(["--config", str(config_path), command])
        assert exit_code == 0
        captured = capsys.readouterr()
        assert "Run ID: run-test" in captured.out
    assert [call[0] for call in StubPipeline.calls] == [
        "metadata",
        "plan",
        "extract",
        "run",
        "validate",
    ]
    assert StubPipeline.calls[3] == ("run", True)

    exit_code = main(["--config", str(config_path), "run", "--no-refresh-metadata"])
    assert exit_code == 0
    assert StubPipeline.calls[-1] == ("run", False)


def test_cli_returns_partial_and_failed_exit_codes(tmp_path, monkeypatch, capsys):
    config_path = tmp_path / "config" / "extraction_config.yaml"
    config_path.parent.mkdir()
    config_path.write_text(
        """
api:
  base_url: "https://api.worldbank.org/v2"
extraction:
  countries: ["CHL"]
  indicators: ["NY.GDP.MKTP.CD"]
""",
        encoding="utf-8",
    )
    install_stub(monkeypatch, status="PARTIAL", exit_code=2)
    assert main(["--config", str(config_path), "run"]) == 2
    assert "Status: PARTIAL" in capsys.readouterr().out

    install_stub(monkeypatch, status="FAILED", exit_code=1)
    # _print_result reads the manifest relative to config_path.parent.parent when relative.
    manifest_dir = tmp_path / "data" / "manifests"
    manifest_dir.mkdir(parents=True)
    (manifest_dir / "run-test.json").write_text(
        json.dumps({"errors": ["simulated failure"]}), encoding="utf-8"
    )
    assert main(["--config", str(config_path), "extract"]) == 1
    captured = capsys.readouterr()
    assert "Status: FAILED" in captured.out
    assert "ERROR: simulated failure" in captured.err


def test_cli_configuration_error_returns_failure(tmp_path, capsys):
    missing = tmp_path / "does-not-exist.yaml"
    assert main(["--config", str(missing), "plan"]) == 1
    captured = capsys.readouterr()
    assert "Configuration error" in captured.err
