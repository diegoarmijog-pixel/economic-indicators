"""Reusable HTTP client for the World Bank Indicators API v2."""

from __future__ import annotations

import random
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import httpx
from tenacity import Retrying, retry_if_exception_type, stop_after_attempt

from .exceptions import (
    ApiClientError,
    ApiConnectionError,
    ApiHttpError,
    ApiResponseError,
    InvalidResponseError,
)
from .logging_utils import get_logger
from .pagination import PaginatedResponse, fetch_all_pages

RETRYABLE_STATUS_CODES = {408, 425, 429, 500, 502, 503, 504}
SENSITIVE_PARAM_KEYS = {"key", "token", "apikey", "api_key", "authorization", "password", "secret"}
MAX_BACKOFF_SECONDS = 60.0
MAX_RETRY_AFTER_SECONDS = 300.0


@dataclass
class ApiResponse:
    endpoint: str
    params: dict[str, Any]
    url: str
    status_code: int
    content_type: str
    content: bytes
    payload: Any
    elapsed_ms: float
    retrieved_at: str
    retry_count: int

    def manifest_dict(self) -> dict[str, Any]:
        return {
            "endpoint": self.endpoint,
            "params": sanitize_params(self.params),
            "url": self.url,
            "status_code": self.status_code,
            "content_type": self.content_type,
            "elapsed_ms": round(self.elapsed_ms, 2),
            "retrieved_at": self.retrieved_at,
            "retry_count": self.retry_count,
        }


class _RetryableHttpError(Exception):
    def __init__(self, message: str, status_code: int, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after


class _RetryableConnectionError(Exception):
    pass


def sanitize_params(params: dict[str, Any] | None) -> dict[str, Any]:
    """Remove credentials from query parameters before logging/archiving."""

    if not params:
        return {}
    cleaned: dict[str, Any] = {}
    for key, value in params.items():
        if str(key).lower() in SENSITIVE_PARAM_KEYS:
            cleaned[key] = "***"
        else:
            cleaned[key] = value
    return cleaned


def _parse_retry_after(header_value: str | None) -> float | None:
    if not header_value:
        return None
    value = header_value.strip()
    try:
        seconds = float(value)
        return max(0.0, seconds)
    except ValueError:
        pass
    try:
        parsed = parsedate_to_datetime(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return max(0.0, (parsed - datetime.now(UTC)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return None


def _format_api_error(payload: Any) -> str | None:
    """Return a readable message when a JSON payload is an API-level error."""

    messages: list[Any] = []
    if isinstance(payload, dict) and "message" in payload:
        messages = (
            payload["message"] if isinstance(payload["message"], list) else [payload["message"]]
        )
    elif (
        isinstance(payload, list)
        and payload
        and isinstance(payload[0], dict)
        and "message" in payload[0]
    ):
        first = payload[0]["message"]
        messages = first if isinstance(first, list) else [first]
    if not messages:
        return None

    parts: list[str] = []
    for item in messages:
        if isinstance(item, dict):
            item_id = item.get("id")
            key = item.get("key")
            value = item.get("value")
            prefix = f"[{item_id}] " if item_id is not None else ""
            middle = f"{key}: " if key else ""
            parts.append(f"{prefix}{middle}{value}" if value is not None else f"{prefix}{key}")
        else:
            parts.append(str(item))
    return "; ".join(parts) if parts else "Unknown API error"


class WorldBankClient:
    """Throttled, retrying HTTP client for the World Bank API v2."""

    def __init__(
        self,
        config: Any,
        http_client: httpx.Client | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
    ) -> None:
        self.config = config
        self._sleep = sleep_fn
        self._rng = rng or random.Random()
        self._logger = get_logger("api_client")
        self._base_url = config.base_url.rstrip("/")
        self._delay = float(config.request_delay_seconds)
        self._throttle_lock = threading.Lock()
        self._next_start = 0.0
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(
            timeout=httpx.Timeout(float(config.timeout_seconds)),
            follow_redirects=True,
            headers={
                "Accept": "application/json",
                "User-Agent": "worldbank-data-pipeline/1.0 (+https://api.worldbank.org/v2)",
            },
        )

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> WorldBankClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _throttle(self) -> None:
        if self._delay <= 0:
            return
        with self._throttle_lock:
            now = time.monotonic()
            wait = self._next_start - now
            if wait > 0:
                self._sleep(wait)
            self._next_start = time.monotonic() + self._delay

    def _wait_strategy(self, retry_state: Any) -> float:
        outcome = retry_state.outcome
        exc = outcome.exception() if outcome is not None else None
        retry_after = getattr(exc, "retry_after", None)
        if retry_after is not None:
            return min(float(retry_after), MAX_RETRY_AFTER_SECONDS)
        attempt = max(1, int(retry_state.attempt_number))
        base = float(self.config.retry_backoff_seconds)
        if base <= 0:
            return 0.0
        exponential = min(MAX_BACKOFF_SECONDS, base * (2 ** (attempt - 1)))
        jitter = self._rng.uniform(0.0, base * 0.25)
        return min(MAX_BACKOFF_SECONDS, exponential + jitter)

    def _before_sleep(self, retry_state: Any) -> None:
        exc = retry_state.outcome.exception() if retry_state.outcome is not None else None
        self._logger.warning(
            "retrying API request",
            extra={
                "event": "api_retry",
                "attempt": retry_state.attempt_number,
                "max_retries": self.config.max_retries,
                "error": str(exc),
            },
        )

    def _perform_request(self, endpoint: str, params: dict[str, Any]) -> ApiResponse:
        self._throttle()
        absolute_url = f"{self._base_url}/{endpoint.lstrip('/')}"
        started = time.monotonic()
        try:
            response = self._client.get(absolute_url, params=params)
        except httpx.TransportError as exc:
            elapsed_ms = (time.monotonic() - started) * 1000
            self._logger.warning(
                "API transport error",
                extra={
                    "event": "api_transport_error",
                    "endpoint": endpoint,
                    "params": sanitize_params(params),
                    "elapsed_ms": round(elapsed_ms, 2),
                    "error": str(exc),
                },
            )
            raise _RetryableConnectionError(f"{endpoint}: {exc}") from exc
        elapsed_ms = (time.monotonic() - started) * 1000
        status_code = response.status_code
        content_type = response.headers.get("content-type", "")
        retrieved_at = datetime.now(UTC).isoformat()

        if status_code in RETRYABLE_STATUS_CODES:
            retry_after = _parse_retry_after(response.headers.get("retry-after"))
            detail = _format_api_error(self._safe_json(response)) or response.reason_phrase
            raise _RetryableHttpError(
                f"HTTP {status_code} for {endpoint}: {detail}",
                status_code=status_code,
                retry_after=retry_after,
            )
        if status_code < 200 or status_code >= 300:
            detail = _format_api_error(self._safe_json(response)) or response.reason_phrase
            self._logger.error(
                "API HTTP error",
                extra={
                    "event": "api_http_error",
                    "endpoint": endpoint,
                    "params": sanitize_params(params),
                    "status": status_code,
                    "elapsed_ms": round(elapsed_ms, 2),
                },
            )
            raise ApiHttpError(
                f"HTTP {status_code} for {endpoint}: {detail}",
                status_code=status_code,
            )

        if (
            content_type
            and "json" not in content_type.lower()
            and "javascript" not in content_type.lower()
        ):
            raise InvalidResponseError(
                f"Expected JSON response from {endpoint}, got content-type {content_type!r}"
            )

        try:
            payload = response.json()
        except (ValueError, TypeError) as exc:
            raise InvalidResponseError(
                f"Malformed or empty JSON response from {endpoint} (HTTP {status_code})"
            ) from exc

        api_error = _format_api_error(payload)
        if api_error is not None:
            self._logger.error(
                "API-level error payload",
                extra={
                    "event": "api_level_error",
                    "endpoint": endpoint,
                    "params": sanitize_params(params),
                    "status": status_code,
                    "api_error": api_error,
                },
            )
            raise ApiResponseError(
                f"World Bank API error for {endpoint}: {api_error}", payload=payload
            )

        self._logger.info(
            "API request completed",
            extra={
                "event": "api_request",
                "endpoint": endpoint,
                "params": sanitize_params(params),
                "page": params.get("page", 1),
                "status": status_code,
                "elapsed_ms": round(elapsed_ms, 2),
                "retry_count": 0,
            },
        )
        return ApiResponse(
            endpoint=endpoint,
            params=dict(params),
            url=str(response.request.url) if response.request is not None else absolute_url,
            status_code=status_code,
            content_type=content_type,
            content=response.content,
            payload=payload,
            elapsed_ms=elapsed_ms,
            retrieved_at=retrieved_at,
            retry_count=0,
        )

    @staticmethod
    def _safe_json(response: httpx.Response) -> Any:
        try:
            return response.json()
        except (ValueError, TypeError):
            return None

    def get_json(self, endpoint: str, params: dict[str, Any] | None = None) -> ApiResponse:
        """Execute one GET request with retries and return the parsed JSON response."""

        request_params: dict[str, Any] = dict(params or {})
        request_params.setdefault("format", self.config.response_format)

        attempts = 0
        retrying = Retrying(
            stop=stop_after_attempt(self.config.max_retries + 1),
            wait=self._wait_strategy,
            retry=retry_if_exception_type((_RetryableHttpError, _RetryableConnectionError)),
            reraise=True,
            sleep=self._sleep,
            before_sleep=self._before_sleep,
        )
        try:
            for attempt in retrying:
                with attempt:
                    attempts += 1
                    result = self._perform_request(endpoint, request_params)
                    result.retry_count = attempts - 1
                    if result.retry_count:
                        self._logger.info(
                            "API request succeeded after retries",
                            extra={
                                "event": "api_request_success",
                                "endpoint": endpoint,
                                "params": sanitize_params(request_params),
                                "status": result.status_code,
                                "elapsed_ms": round(result.elapsed_ms, 2),
                                "retry_count": result.retry_count,
                            },
                        )
                    return result
        except _RetryableHttpError as exc:
            self._logger.error(
                "API HTTP request failed after retries",
                extra={
                    "event": "api_http_failed",
                    "endpoint": endpoint,
                    "params": sanitize_params(request_params),
                    "status": exc.status_code,
                    "attempts": attempts,
                },
            )
            raise ApiHttpError(
                f"{exc} (after {attempts} attempt(s))", status_code=exc.status_code
            ) from exc
        except _RetryableConnectionError as exc:
            self._logger.error(
                "API connection failed after retries",
                extra={
                    "event": "api_connection_failed",
                    "endpoint": endpoint,
                    "params": sanitize_params(request_params),
                    "attempts": attempts,
                },
            )
            raise ApiConnectionError(
                f"Connection/timeout error for {endpoint} after {attempts} attempt(s): {exc}"
            ) from exc
        raise ApiClientError(f"Unexpected retry state for {endpoint}")  # pragma: no cover

    def get_all_pages(
        self,
        endpoint: str,
        params: dict[str, Any] | None = None,
        on_page: Callable[[Any], None] | None = None,
    ) -> PaginatedResponse:
        """Fetch every page reported by the API for a paginated endpoint."""

        request_params: dict[str, Any] = dict(params or {})
        request_params.setdefault("per_page", self.config.per_page)
        return fetch_all_pages(self, endpoint, request_params, on_page=on_page)
