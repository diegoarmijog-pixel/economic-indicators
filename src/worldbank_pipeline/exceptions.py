"""Shared exception hierarchy for the World Bank pipeline."""

from __future__ import annotations

from typing import Any


class PipelineError(Exception):
    """Base class for all pipeline errors."""


class ConfigError(PipelineError):
    """Raised when the YAML configuration is missing or invalid."""


class ApiClientError(PipelineError):
    """Base class for World Bank API client errors."""


class ApiHttpError(ApiClientError):
    """Raised for a non-successful HTTP response after retries."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class ApiConnectionError(ApiClientError):
    """Raised for network/timeout errors after retries."""


class ApiResponseError(ApiClientError):
    """Raised when the API returns an API-level error payload with HTTP 200."""

    def __init__(self, message: str, payload: Any = None) -> None:
        super().__init__(message)
        self.payload = payload


class InvalidResponseError(ApiClientError):
    """Raised for malformed JSON, bad content type, or unexpected payloads."""


class ResponseShapeError(InvalidResponseError):
    """Raised when a JSON response does not match the expected paginated shape."""


class PaginationError(ApiClientError):
    """Raised when paginated retrieval is incomplete or inconsistent."""


class MetadataError(PipelineError):
    """Raised when metadata extraction or loading fails."""


class MetadataNotFoundError(MetadataError):
    """Raised when no local metadata snapshot is available."""


class ObservationExtractionError(PipelineError):
    """Raised when observation extraction cannot proceed."""


class CleaningError(PipelineError):
    """Raised when raw observations cannot be normalized."""


class DuplicateObservationError(CleaningError):
    """Raised when conflicting duplicate observation keys are found."""

    def __init__(self, message: str, conflicts: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message)
        self.conflicts = conflicts or []


class StorageError(PipelineError):
    """Raised when reading or writing processed/raw artifacts fails."""
