"""Atomic Parquet/CSV/JSON publishing and idempotent observation replacement."""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

import pandas as pd

from .config import AppConfig, ProjectPaths
from .exceptions import StorageError
from .periods import period_numeric_key
from .schemas import (
    TABLE_DTYPES,
    TABLE_PRIMARY_KEYS,
    empty_frame,
    enforce_dtypes,
)

OBSERVATION_KEY = TABLE_PRIMARY_KEYS["observations"]
PROVENANCE_COLUMNS = {"extracted_at", "run_id", "request_index", "raw_page"}
OBSERVATION_COMPARE_COLUMNS = [
    column for column in TABLE_DTYPES["observations"] if column not in PROVENANCE_COLUMNS
]


def _atomic_replace(temp_path: Path, target_path: Path) -> None:
    try:
        os.replace(temp_path, target_path)
    except OSError as exc:
        with contextlib.suppress(OSError):
            temp_path.unlink(missing_ok=True)
        raise StorageError(f"Unable to publish {target_path}: {exc}") from exc


class ProcessedStore:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.paths: ProjectPaths = config.paths

    def _parquet_path(self, table_name: str) -> Path:
        return self.paths.processed_dir / f"{table_name}.parquet"

    def _csv_path(self, table_name: str) -> Path:
        return self.paths.exports_dir / f"{table_name}.csv"

    def write_table(
        self, table_name: str, frame: pd.DataFrame, export_csv: bool | None = None
    ) -> dict[str, Any]:
        """Atomically write a documented table as Parquet and optionally CSV."""

        if table_name not in TABLE_DTYPES:
            raise StorageError(f"Unknown processed table: {table_name}")
        target = self._parquet_path(table_name)
        target.parent.mkdir(parents=True, exist_ok=True)
        cleaned = enforce_dtypes(frame, table_name)
        fd, temp_name = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=target.parent)
        os.close(fd)
        temp_path = Path(temp_name)
        try:
            cleaned.to_parquet(temp_path, engine="pyarrow", compression="zstd", index=False)
            _atomic_replace(temp_path, target)
        except StorageError:
            raise
        except Exception as exc:
            temp_path.unlink(missing_ok=True)
            raise StorageError(f"Unable to write Parquet table {target}: {exc}") from exc

        files = {"parquet": target}
        should_export = self.config.storage.export_csv if export_csv is None else export_csv
        if should_export:
            csv_target = self._csv_path(table_name)
            csv_target.parent.mkdir(parents=True, exist_ok=True)
            fd, csv_temp_name = tempfile.mkstemp(
                prefix=csv_target.name + ".", suffix=".tmp", dir=csv_target.parent
            )
            os.close(fd)
            csv_temp = Path(csv_temp_name)
            try:
                cleaned.to_csv(csv_temp, index=False, encoding="utf-8")
                _atomic_replace(csv_temp, csv_target)
            except StorageError:
                raise
            except Exception as exc:
                csv_temp.unlink(missing_ok=True)
                raise StorageError(f"Unable to write CSV export {csv_target}: {exc}") from exc
            files["csv"] = csv_target
        return {
            "table": table_name,
            "rows": int(len(cleaned)),
            "files": {
                kind: path.resolve().relative_to(self.paths.root.resolve()).as_posix()
                for kind, path in files.items()
            },
        }

    def write_metadata_tables(self, frames: dict[str, pd.DataFrame]) -> dict[str, Any]:
        results: dict[str, Any] = {}
        for name in (
            "sources",
            "countries",
            "indicators",
            "topics",
            "regions",
            "classifications",
            "indicator_topics",
        ):
            results[name] = self.write_table(name, frames.get(name, empty_frame(name)))
        return results

    def write_metadata_snapshot(self, snapshot: dict[str, Any]) -> str:
        path = self.paths.processed_dir / "metadata_snapshot.json"
        self.write_json(path, snapshot)
        return path.resolve().relative_to(self.paths.root.resolve()).as_posix()

    def write_observations(self, frame: pd.DataFrame) -> dict[str, Any]:
        return self.write_table("observations", frame)

    def write_data_dictionary(self, data_dictionary: dict[str, Any]) -> list[str]:
        processed = self.paths.processed_dir / "data_dictionary.json"
        exported = self.paths.exports_dir / "data_dictionary.json"
        self.write_json(processed, data_dictionary)
        self.write_json(exported, data_dictionary)
        return [
            processed.resolve().relative_to(self.paths.root.resolve()).as_posix(),
            exported.resolve().relative_to(self.paths.root.resolve()).as_posix(),
        ]

    @staticmethod
    def write_json(path: Path, payload: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
        temp_path = Path(temp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, ensure_ascii=False, default=str)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            _atomic_replace(temp_path, path)
        except StorageError:
            raise
        except Exception as exc:
            temp_path.unlink(missing_ok=True)
            raise StorageError(f"Unable to write JSON file {path}: {exc}") from exc

    def read_table(self, table_name: str, required: bool = False) -> pd.DataFrame | None:
        path = self._parquet_path(table_name)
        if not path.exists():
            if required:
                raise StorageError(f"Processed table does not exist: {path}")
            return None
        try:
            frame = pd.read_parquet(path)
        except Exception as exc:
            raise StorageError(f"Unable to read processed table {path}: {exc}") from exc
        return enforce_dtypes(frame, table_name)

    def read_observations(self, required: bool = False) -> pd.DataFrame | None:
        return self.read_table("observations", required=required)

    def merge_observations(
        self,
        existing: pd.DataFrame | None,
        new: pd.DataFrame,
        full_success: bool,
        successful_scopes: list[dict[str, Any]],
    ) -> tuple[pd.DataFrame, dict[str, Any]]:
        """Replace current-scope rows and preserve previous rows for failed scopes.

        On a fully successful run the published dataset is exactly the current
        configured extraction scope. On a partial run, previous rows covered by
        successful request scopes are replaced, while rows for failed scopes (and
        rows outside the current scope) are preserved and reported.
        """

        new_frame = enforce_dtypes(new, "observations")
        existing_frame = (
            enforce_dtypes(existing, "observations")
            if existing is not None and not existing.empty
            else empty_frame("observations")
        )

        preserved_rows = 0
        if existing_frame.empty or full_success:
            published = new_frame
        else:
            covered = self._covered_by_successful_scopes(existing_frame, successful_scopes)
            preserved = existing_frame[~covered]
            preserved_rows = len(preserved)
            published = pd.concat([preserved, new_frame], ignore_index=True)
            # New rows take precedence if a scope calculation unexpectedly overlaps.
            published = published.drop_duplicates(subset=OBSERVATION_KEY, keep="last")

        published = enforce_dtypes(published, "observations")
        published = published.sort_values(
            by=["source_id", "country_code", "indicator_code", "period"], kind="stable"
        ).reset_index(drop=True)
        stats = self.compare_observation_sets(existing_frame, published)
        stats["preserved_rows_for_failed_or_out_of_scope"] = int(preserved_rows)
        stats["published_rows"] = int(len(published))
        return published, stats

    @staticmethod
    def _covered_by_successful_scopes(
        frame: pd.DataFrame, scopes: list[dict[str, Any]]
    ) -> pd.Series:
        if frame.empty or not scopes:
            return pd.Series(False, index=frame.index)
        mask = pd.Series(False, index=frame.index)
        period_keys = frame["period"].map(period_numeric_key)
        for scope in scopes:
            start_key = period_numeric_key(scope["start_period"])
            end_key = period_numeric_key(scope["end_period"])
            scope_mask = (
                (frame["source_id"].astype("string") == str(scope["source_id"]))
                & frame["country_code"].isin(list(scope["country_codes"]))
                & frame["indicator_code"].isin(list(scope["indicator_codes"]))
                & period_keys.between(start_key, end_key)
            )
            mask = mask | scope_mask.fillna(False)
        return mask

    @staticmethod
    def compare_observation_sets(
        existing: pd.DataFrame | None, published: pd.DataFrame
    ) -> dict[str, Any]:
        """Report inserted, changed, unchanged and removed observation keys."""

        existing_frame = existing if existing is not None else empty_frame("observations")
        if existing_frame.empty and published.empty:
            return {
                "existing_rows": 0,
                "inserted": 0,
                "changed": 0,
                "unchanged": 0,
                "removed": 0,
            }

        def key_series(frame: pd.DataFrame) -> pd.Series:
            if frame.empty:
                return pd.Series(dtype="string")
            parts = [frame[column].astype("string").fillna("") for column in OBSERVATION_KEY]
            return parts[0].str.cat(parts[1:], sep="|")

        def signature_map(frame: pd.DataFrame) -> dict[str, int]:
            if frame.empty:
                return {}
            normalized = frame[OBSERVATION_COMPARE_COLUMNS].astype(object)
            normalized = normalized.where(frame[OBSERVATION_COMPARE_COLUMNS].notna(), None)
            hashes = pd.util.hash_pandas_object(normalized, index=False)
            keys = key_series(frame)
            return {str(key): int(value) for key, value in zip(keys, hashes, strict=True)}

        existing_map = signature_map(existing_frame)
        published_map = signature_map(published)
        existing_keys = set(existing_map)
        published_keys = set(published_map)
        common = existing_keys & published_keys
        changed = sum(1 for key in common if existing_map[key] != published_map[key])
        unchanged = len(common) - changed
        return {
            "existing_rows": int(len(existing_frame)),
            "inserted": int(len(published_keys - existing_keys)),
            "changed": int(changed),
            "unchanged": int(unchanged),
            "removed": int(len(existing_keys - published_keys)),
        }
