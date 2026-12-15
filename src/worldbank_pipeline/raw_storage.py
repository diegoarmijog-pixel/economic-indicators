"""Immutable raw API response archive (JSON) with safe atomic writes."""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import ProjectPaths
from .exceptions import StorageError


@dataclass
class RawFile:
    path: str  # relative to project root, POSIX style
    absolute_path: Path
    bytes_written: int
    reused_existing: bool


class RawArchive:
    """Stores original API response bytes under data/raw/<category>/<run_id>/..."""

    def __init__(self, paths: ProjectPaths, run_id: str, overwrite: bool = False) -> None:
        if "/" in run_id or "\\" in run_id or ".." in run_id:
            raise StorageError(f"Unsafe run_id for raw archive path: {run_id!r}")
        self.paths = paths
        self.run_id = run_id
        self.overwrite = overwrite
        self._lock = threading.Lock()

    def _relative(self, absolute: Path) -> str:
        return absolute.resolve().relative_to(self.paths.root.resolve()).as_posix()

    def _write_bytes(self, path: Path, content: bytes) -> tuple[int, bool]:
        with self._lock:
            if path.exists() and not self.overwrite:
                return path.stat().st_size, True
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(content)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp_name, path)
            except OSError as exc:
                with contextlib.suppress(OSError):
                    os.unlink(temp_name)
                raise StorageError(f"Unable to write raw archive file {path}: {exc}") from exc
            return len(content), False

    def metadata_page_path(self, endpoint: str, page: int) -> Path:
        safe_endpoint = "".join(ch for ch in endpoint if ch.isalnum() or ch in ("_", "-"))
        if not safe_endpoint:
            raise StorageError(f"Unsafe metadata endpoint name: {endpoint!r}")
        if page < 1:
            raise StorageError(f"Invalid page number: {page}")
        return self.paths.raw_metadata_dir / self.run_id / safe_endpoint / f"page-{page:04d}.json"

    def observation_page_path(self, source_id: str, request_index: int, page: int) -> Path:
        safe_source = "".join(ch for ch in str(source_id) if ch.isalnum() or ch in ("_", "-"))
        if not safe_source:
            raise StorageError(f"Unsafe source id: {source_id!r}")
        if request_index < 1 or page < 1:
            raise StorageError(
                f"Invalid observation raw path components: request={request_index}, page={page}"
            )
        return (
            self.paths.raw_observations_dir
            / self.run_id
            / f"source-{safe_source}"
            / f"request-{request_index:04d}"
            / f"page-{page:04d}.json"
        )

    def write_metadata_page(self, endpoint: str, page: int, content: bytes) -> RawFile:
        path = self.metadata_page_path(endpoint, page)
        size, reused = self._write_bytes(path, content)
        return RawFile(
            path=self._relative(path),
            absolute_path=path,
            bytes_written=size,
            reused_existing=reused,
        )

    def write_observation_page(
        self, source_id: str, request_index: int, page: int, content: bytes
    ) -> RawFile:
        path = self.observation_page_path(source_id, request_index, page)
        size, reused = self._write_bytes(path, content)
        return RawFile(
            path=self._relative(path),
            absolute_path=path,
            bytes_written=size,
            reused_existing=reused,
        )

    def write_request_info(
        self, source_id: str, request_index: int, info: dict[str, Any]
    ) -> RawFile:
        safe_source = "".join(ch for ch in str(source_id) if ch.isalnum() or ch in ("_", "-"))
        path = (
            self.paths.raw_observations_dir
            / self.run_id
            / f"source-{safe_source}"
            / f"request-{request_index:04d}"
            / "request.json"
        )
        content = json.dumps(info, indent=2, default=str, ensure_ascii=False).encode("utf-8")
        size, reused = self._write_bytes(path, content)
        return RawFile(
            path=self._relative(path),
            absolute_path=path,
            bytes_written=size,
            reused_existing=reused,
        )

    def category_stats(self) -> dict[str, Any]:
        """Count files and bytes currently under this run's raw directories."""

        metadata_root = self.paths.raw_metadata_dir / self.run_id
        observations_root = self.paths.raw_observations_dir / self.run_id
        stats: dict[str, Any] = {
            "metadata_files": 0,
            "metadata_bytes": 0,
            "observation_files": 0,
            "observation_bytes": 0,
            "observation_json_pages": 0,
        }
        for root, key_prefix in (
            (metadata_root, "metadata"),
            (observations_root, "observation"),
        ):
            if not root.exists():
                continue
            for path in root.rglob("*"):
                if not path.is_file():
                    continue
                size = path.stat().st_size
                stats[f"{key_prefix}_files"] += 1
                stats[f"{key_prefix}_bytes"] += size
                if (
                    key_prefix == "observation"
                    and path.parent.name.startswith("request-")
                    and path.name.startswith("page-")
                ):
                    stats["observation_json_pages"] += 1
        stats["total_files"] = stats["metadata_files"] + stats["observation_files"]
        stats["total_bytes"] = stats["metadata_bytes"] + stats["observation_bytes"]
        return stats
