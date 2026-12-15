"""World Bank API pagination parsing and retrieval."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .exceptions import PaginationError, ResponseShapeError

if TYPE_CHECKING:
    from .api_client import ApiResponse


@dataclass
class PageMetadata:
    page: int
    pages: int
    per_page: int
    total: int
    source_id: str | None = None
    last_updated: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "page": self.page,
            "pages": self.pages,
            "per_page": self.per_page,
            "total": self.total,
            "source_id": self.source_id,
            "last_updated": self.last_updated,
        }


@dataclass
class FetchedPage:
    response: ApiResponse
    metadata: PageMetadata
    records: list[dict[str, Any]]


@dataclass
class PaginatedResponse:
    pages: list[FetchedPage]
    records: list[dict[str, Any]]
    page_metadata: list[PageMetadata]
    expected_total: int
    expected_pages: int
    is_empty: bool


def _to_int(value: Any, field_name: str) -> int:
    try:
        if value is None:
            raise ValueError
        return int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise ResponseShapeError(
            f"Pagination metadata field {field_name!r} is missing or not an integer: {value!r}"
        ) from exc


def parse_paginated_payload(payload: Any) -> tuple[PageMetadata, list[dict[str, Any]]]:
    """Parse the standard World Bank ``[pagination_meta, records]`` JSON payload.

    Raises ResponseShapeError for unexpected shapes. An explicitly empty result
    (total 0, records []) is returned as a valid empty page.
    """

    if isinstance(payload, dict):
        if "message" in payload:
            # Normally the client raises ApiResponseError before reaching here.
            raise ResponseShapeError(f"API-level error payload encountered: {payload}")
        raise ResponseShapeError(
            "Expected a JSON array [pagination_metadata, records], got an object"
        )
    if not isinstance(payload, list):
        raise ResponseShapeError(
            f"Expected a JSON array [pagination_metadata, records], got {type(payload).__name__}"
        )
    if len(payload) == 1 and isinstance(payload[0], dict) and "message" in payload[0]:
        raise ResponseShapeError(f"API-level error payload encountered: {payload[0]}")
    if len(payload) != 2:
        raise ResponseShapeError(
            f"Expected a 2-element JSON array [pagination_metadata, records], got {len(payload)} elements"
        )
    meta_raw, records_raw = payload
    if not isinstance(meta_raw, dict):
        raise ResponseShapeError(
            f"First JSON element must be pagination metadata object, got {type(meta_raw).__name__}"
        )
    if "message" in meta_raw:
        raise ResponseShapeError(f"API-level error payload encountered: {meta_raw}")

    for required in ("page", "pages", "per_page", "total"):
        if required not in meta_raw:
            raise ResponseShapeError(
                f"Pagination metadata is missing required field {required!r}: {meta_raw}"
            )

    page = _to_int(meta_raw.get("page"), "page")
    pages = _to_int(meta_raw.get("pages"), "pages")
    per_page = _to_int(meta_raw.get("per_page"), "per_page")
    total = _to_int(meta_raw.get("total"), "total")
    if page < 0 or pages < 0:
        raise ResponseShapeError(f"Invalid pagination values: page={page}, pages={pages}")
    if page == 0 and pages > 0:
        raise ResponseShapeError(f"Invalid pagination values: page={page}, pages={pages}")
    if per_page <= 0:
        raise ResponseShapeError(f"Invalid per_page value in pagination metadata: {per_page}")
    if total < 0:
        raise ResponseShapeError(f"Invalid total value in pagination metadata: {total}")

    if records_raw is None:
        if total == 0:
            records_raw = []
        else:
            raise ResponseShapeError(
                f"Records element is null although pagination metadata reports total={total}"
            )
    if not isinstance(records_raw, list):
        raise ResponseShapeError(
            f"Second JSON element must be a list of records, got {type(records_raw).__name__}"
        )
    if any(not isinstance(record, dict) for record in records_raw):
        raise ResponseShapeError("Every record in the second JSON element must be a JSON object")

    source_id = meta_raw.get("sourceid")
    last_updated = meta_raw.get("lastupdated")
    metadata = PageMetadata(
        page=page,
        pages=pages,
        per_page=per_page,
        total=total,
        source_id=str(source_id) if source_id is not None else None,
        last_updated=str(last_updated) if last_updated is not None else None,
        raw=dict(meta_raw),
    )
    if total == 0 and records_raw:
        raise ResponseShapeError(
            f"Pagination metadata reports total=0 but {len(records_raw)} records were returned"
        )
    return metadata, list(records_raw)


def fetch_all_pages(
    client: Any,
    endpoint: str,
    params: dict[str, Any] | None = None,
    per_page: int | None = None,
    on_page: Callable[[FetchedPage], None] | None = None,
) -> PaginatedResponse:
    """Fetch page 1 and every page reported by the API, with consistency checks.

    ``on_page`` is called as soon as each page is parsed, so callers can archive
    raw responses even when a later page fails.
    """

    base_params: dict[str, Any] = dict(params or {})
    if per_page is not None:
        base_params.setdefault("per_page", per_page)

    first_response = client.get_json(endpoint, base_params)
    first_meta, first_records = parse_paginated_payload(first_response.payload)

    expected_pages = first_meta.pages
    if expected_pages < 1:
        if first_meta.total == 0 and not first_records:
            expected_pages = 1
        else:
            raise PaginationError(
                f"API reported pages={expected_pages} with total={first_meta.total} for {endpoint}"
            )

    first_page = FetchedPage(response=first_response, metadata=first_meta, records=first_records)
    pages: list[FetchedPage] = [first_page]
    all_records: list[dict[str, Any]] = list(first_records)
    if on_page is not None:
        on_page(first_page)
    seen_pages: set[int] = set()
    if first_meta.page:
        seen_pages.add(first_meta.page)

    for expected_page in range(2, expected_pages + 1):
        page_params = dict(base_params)
        page_params["page"] = expected_page
        response = client.get_json(endpoint, page_params)
        meta, records = parse_paginated_payload(response.payload)
        if meta.page != expected_page:
            raise PaginationError(
                f"Requested page {expected_page} for {endpoint} but API returned page {meta.page}"
            )
        if meta.pages != expected_pages:
            raise PaginationError(
                f"Pagination changed while fetching {endpoint}: expected {expected_pages} pages, "
                f"page {expected_page} reported {meta.pages}"
            )
        if meta.total != first_meta.total:
            raise PaginationError(
                f"Pagination total changed while fetching {endpoint}: expected {first_meta.total}, "
                f"page {expected_page} reported {meta.total}"
            )
        if meta.page in seen_pages:
            raise PaginationError(f"Page {meta.page} was returned more than once for {endpoint}")
        seen_pages.add(meta.page)
        fetched = FetchedPage(response=response, metadata=meta, records=records)
        pages.append(fetched)
        all_records.extend(records)
        if on_page is not None:
            on_page(fetched)

    if len(all_records) != first_meta.total:
        raise PaginationError(
            f"Incomplete pagination for {endpoint}: retrieved {len(all_records)} records "
            f"across {len(pages)} pages but API reported total={first_meta.total}"
        )

    return PaginatedResponse(
        pages=pages,
        records=all_records,
        page_metadata=[page.metadata for page in pages],
        expected_total=first_meta.total,
        expected_pages=expected_pages,
        is_empty=first_meta.total == 0,
    )
