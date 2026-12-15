"""Execute planned observation requests, archive raw pages and collect records."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from .logging_utils import get_logger
from .raw_storage import RawArchive, RawFile

if TYPE_CHECKING:
    from .config import AppConfig
    from .request_builder import ExtractionPlan, ObservationRequest


@dataclass
class RawObservation:
    source_id: str
    request_index: int
    page: int
    source_last_updated: str | None
    extracted_at: str
    record: dict[str, Any]


@dataclass
class RequestResult:
    request: ObservationRequest
    status: str
    pages_expected: int | None
    pages_retrieved: int
    expected_total: int | None
    records_retrieved: int
    partial_records_discarded: int
    error: str | None
    raw_files: list[str] = field(default_factory=list)
    page_metadata: list[dict[str, Any]] = field(default_factory=list)
    retries: int = 0
    started_at: str = ""
    finished_at: str = ""
    duration_seconds: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.request.index,
            "source_id": self.request.source_id,
            "country_count": len(self.request.country_codes),
            "indicator_count": len(self.request.indicator_codes),
            "country_codes": list(self.request.country_codes),
            "indicator_codes": list(self.request.indicator_codes),
            "status": self.status,
            "pages_expected": self.pages_expected,
            "pages_retrieved": self.pages_retrieved,
            "expected_total": self.expected_total,
            "records_retrieved": self.records_retrieved,
            "partial_records_discarded": self.partial_records_discarded,
            "retries": self.retries,
            "duration_seconds": round(self.duration_seconds, 3),
            "error": self.error,
            "raw_files": list(self.raw_files),
            "page_metadata": list(self.page_metadata),
            "params": dict(self.request.params),
            "url": self.request.url,
        }


@dataclass
class ExtractionResult:
    request_results: list[RequestResult]
    raw_observations: list[RawObservation]
    successful_scopes: list[dict[str, Any]]

    @property
    def requests_completed(self) -> int:
        return sum(1 for result in self.request_results if result.status == "success")

    @property
    def requests_failed(self) -> int:
        return sum(1 for result in self.request_results if result.status == "failed")

    @property
    def pages_retrieved(self) -> int:
        return sum(result.pages_retrieved for result in self.request_results)

    @property
    def raw_records_retrieved(self) -> int:
        return sum(
            result.records_retrieved
            for result in self.request_results
            if result.status == "success"
        )

    @property
    def failed_request_records_discarded(self) -> int:
        return sum(result.partial_records_discarded for result in self.request_results)

    @property
    def retries(self) -> int:
        return sum(result.retries for result in self.request_results)

    @property
    def status(self) -> str:
        if self.requests_completed == 0:
            return "failed"
        if self.requests_failed:
            return "partial"
        return "success"

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "requests_completed": self.requests_completed,
            "requests_failed": self.requests_failed,
            "pages_retrieved": self.pages_retrieved,
            "raw_records_retrieved": self.raw_records_retrieved,
            "failed_request_records_discarded": self.failed_request_records_discarded,
            "retries": self.retries,
            "details": [result.to_dict() for result in self.request_results],
        }


class ObservationExtractor:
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
        self.logger = get_logger("observation_extractor")
        self._collected_observations: list[RawObservation] = []
        self._collect_lock = threading.Lock()

    def extract(self, plan: ExtractionPlan) -> ExtractionResult:
        self.logger.info(
            "starting observation extraction",
            extra={
                "event": "observations_start",
                "requests": len(plan.requests),
                "max_concurrent_requests": self.config.api.max_concurrent_requests,
            },
        )
        self._collected_observations = []
        results: list[RequestResult] = []
        max_workers = max(1, min(self.config.api.max_concurrent_requests, len(plan.requests)))
        with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="wb-request") as pool:
            futures = {
                pool.submit(self._execute_request, request): request for request in plan.requests
            }
            for future in as_completed(futures):
                result = future.result()
                results.append(result)
                self.logger.info(
                    "observation request finished",
                    extra={
                        "event": "request_finished",
                        "request_index": result.request.index,
                        "source_id": result.request.source_id,
                        "status": result.status,
                        "pages": result.pages_retrieved,
                        "records": result.records_retrieved,
                        "duration_seconds": round(result.duration_seconds, 3),
                        "error": result.error,
                    },
                )

        results.sort(key=lambda item: item.request.index)
        raw_observations: list[RawObservation] = []
        successful_scopes: list[dict[str, Any]] = []
        for result in results:
            if result.status != "success":
                continue
            successful_scopes.append(
                {
                    "source_id": result.request.source_id,
                    "country_codes": list(result.request.country_codes),
                    "indicator_codes": list(result.request.indicator_codes),
                    "start_period": result.request.start_period,
                    "end_period": result.request.end_period,
                }
            )
        raw_observations = list(self._collected_observations)
        raw_observations.sort(
            key=lambda item: (item.request_index, item.page, str(item.record.get("date")))
        )
        extraction = ExtractionResult(
            request_results=results,
            raw_observations=raw_observations,
            successful_scopes=successful_scopes,
        )
        self.logger.info(
            "observation extraction finished",
            extra={
                "event": "observations_done",
                "status": extraction.status,
                "requests_completed": extraction.requests_completed,
                "requests_failed": extraction.requests_failed,
                "pages": extraction.pages_retrieved,
                "raw_records": extraction.raw_records_retrieved,
            },
        )
        return extraction

    def _execute_request(self, request: ObservationRequest) -> RequestResult:
        started_at = datetime.now(UTC).isoformat()
        started_monotonic = time.monotonic()
        raw_files: list[str] = []
        page_metadata: list[dict[str, Any]] = []
        collected: list[RawObservation] = []
        retries = 0
        error: str | None = None
        pages_expected: int | None = None
        expected_total: int | None = None
        pages_retrieved = 0
        records_retrieved = 0

        request_info = {
            "request_index": request.index,
            "source_id": request.source_id,
            "country_codes": list(request.country_codes),
            "indicator_codes": list(request.indicator_codes),
            "start_period": request.start_period,
            "end_period": request.end_period,
            "endpoint": request.endpoint,
            "params": dict(request.params),
            "url": request.url,
            "run_id": self.run_id,
            "started_at": started_at,
        }
        info_file = self.raw_archive.write_request_info(
            request.source_id, request.index, request_info
        )
        raw_files.append(info_file.path)

        def archive_page(fetched: Any) -> None:
            nonlocal retries
            meta = fetched.metadata
            response = fetched.response
            retries += int(response.retry_count)
            saved: RawFile = self.raw_archive.write_observation_page(
                request.source_id, request.index, meta.page, response.content
            )
            raw_files.append(saved.path)
            page_metadata.append(
                {
                    "page": meta.page,
                    "pages": meta.pages,
                    "per_page": meta.per_page,
                    "total": meta.total,
                    "source_id": meta.source_id,
                    "last_updated": meta.last_updated,
                    **response.manifest_dict(),
                }
            )
            for record in fetched.records:
                collected.append(
                    RawObservation(
                        source_id=request.source_id,
                        request_index=request.index,
                        page=meta.page,
                        source_last_updated=meta.last_updated,
                        extracted_at=started_at,
                        record=record,
                    )
                )

        try:
            result = self.client.get_all_pages(
                request.endpoint, request.params, on_page=archive_page
            )
            pages_expected = result.expected_pages
            expected_total = result.expected_total
            pages_retrieved = len(result.pages)
            records_retrieved = len(result.records)
            status = "success"
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            status = "failed"
            pages_retrieved = len(page_metadata)
            records_retrieved = len(collected)
            self.logger.error(
                "observation request failed",
                extra={
                    "event": "request_failed",
                    "request_index": request.index,
                    "source_id": request.source_id,
                    "error": error,
                    "pages_retrieved": pages_retrieved,
                    "partial_records": records_retrieved,
                },
            )

        finished_at = datetime.now(UTC).isoformat()
        duration = time.monotonic() - started_monotonic
        result_obj = RequestResult(
            request=request,
            status=status,
            pages_expected=pages_expected,
            pages_retrieved=pages_retrieved,
            expected_total=expected_total,
            records_retrieved=records_retrieved,
            partial_records_discarded=records_retrieved if status == "failed" else 0,
            error=error,
            raw_files=raw_files,
            page_metadata=page_metadata,
            retries=retries,
            started_at=started_at,
            finished_at=finished_at,
            duration_seconds=duration,
        )
        if status == "success":
            # Successful request observations are appended under a lock because
            # worker callbacks run concurrently.
            with self._collect_lock:
                self._collected_observations.extend(collected)
        return result_obj
