"""Tests for pagination parsing and completeness checks."""

from __future__ import annotations

import json

import pytest

from conftest import FakeClient
from worldbank_pipeline.exceptions import PaginationError, ResponseShapeError
from worldbank_pipeline.pagination import (
    fetch_all_pages,
    parse_paginated_payload,
)


def test_parse_valid_page_payload(fixtures_dir):
    payload = json.loads((fixtures_dir / "api_page_two.json").read_text())
    meta, records = parse_paginated_payload(payload)
    assert meta.page == 1
    assert meta.pages == 2
    assert meta.per_page == 2
    assert meta.total == 4
    assert meta.source_id == "2"
    assert meta.last_updated == "2026-01-15"
    assert len(records) == 2
    assert records[0]["date"] == "2021"


def test_parse_valid_empty_result(fixtures_dir):
    payload = json.loads((fixtures_dir / "empty_result.json").read_text())
    meta, records = parse_paginated_payload(payload)
    assert meta.total == 0
    assert records == []


def test_parse_empty_records_null_allowed_when_total_zero():
    meta, records = parse_paginated_payload(
        [{"page": 1, "pages": 1, "per_page": 10, "total": 0}, None]
    )
    assert meta.total == 0
    assert records == []


@pytest.mark.parametrize(
    "payload",
    [
        {"message": [{"id": "120"}]},
        [{"message": [{"id": "120", "key": "Invalid", "value": "bad"}]}],
        "not-json",
        123,
        [],
        [{"page": 1, "pages": 1, "per_page": 10, "total": 0}],
        [{"page": 1, "pages": 1, "per_page": 10}, []],
        [{"page": "x", "pages": 1, "per_page": 10, "total": 0}, []],
        [{"page": 1, "pages": 1, "per_page": 0, "total": 0}, []],
        [{"page": 1, "pages": 1, "per_page": 10, "total": 0}, {"not": "a list"}],
        [{"page": 1, "pages": 1, "per_page": 10, "total": 0}, ["not-a-dict"]],
        [{"page": 1, "pages": 1, "per_page": 10, "total": 0}, [{"a": 1}]],
        [["not-a-dict"], []],
    ],
)
def test_parse_malformed_payloads_raise(payload):
    with pytest.raises(ResponseShapeError):
        parse_paginated_payload(payload)


def test_parse_null_records_with_positive_total_raises():
    with pytest.raises(ResponseShapeError):
        parse_paginated_payload([{"page": 1, "pages": 1, "per_page": 10, "total": 1}, None])


def test_fetch_all_pages_combines_pages_without_duplicates(fixtures_dir):
    page1 = json.loads((fixtures_dir / "api_page_two.json").read_text())
    page2 = json.loads((fixtures_dir / "api_page_two_second.json").read_text())

    def handler(endpoint, params):
        if params.get("page") == 2:
            return page2
        return page1

    client = FakeClient(handler)
    seen_pages = []
    result = fetch_all_pages(
        client,
        "/country/CHL;ARG/indicator/X",
        {"per_page": 2},
        on_page=lambda p: seen_pages.append(p.metadata.page),
    )
    assert result.expected_pages == 2
    assert result.expected_total == 4
    assert len(result.pages) == 2
    assert len(result.records) == 4
    assert [m.page for m in result.page_metadata] == [1, 2]
    assert seen_pages == [1, 2]
    assert [call[1].get("page") for call in client.calls] == [None, 2]
    assert all(call[1]["format"] == "json" for call in client.calls)
    assert not result.is_empty
    dates = [record["date"] for record in result.records]
    assert dates == ["2021", "2020", "2021", "2020"]


def test_fetch_all_pages_empty_result(fixtures_dir):
    empty = json.loads((fixtures_dir / "empty_result.json").read_text())
    client = FakeClient(lambda endpoint, params: empty)
    result = fetch_all_pages(client, "/country/CHL/indicator/X", {"per_page": 100})
    assert result.is_empty
    assert result.records == []
    assert result.expected_pages == 1
    assert result.expected_total == 0
    assert len(client.calls) == 1


def test_fetch_all_pages_raises_when_total_not_reached(fixtures_dir):
    first = json.loads((fixtures_dir / "api_page_two.json").read_text())
    first[0]["pages"] = 3
    first[0]["total"] = 6

    def handler(endpoint, params):
        if params.get("page") == 2:
            second = json.loads((fixtures_dir / "api_page_two_second.json").read_text())
            second[0]["pages"] = 3
            second[0]["total"] = 6
            return second
        return first

    client = FakeClient(handler)
    with pytest.raises(PaginationError):
        fetch_all_pages(client, "/country/CHL/indicator/X", {"per_page": 2})


def test_fetch_all_pages_raises_on_wrong_page_number(fixtures_dir):
    page1 = json.loads((fixtures_dir / "api_page_two.json").read_text())
    page2 = json.loads((fixtures_dir / "api_page_two_second.json").read_text())
    page2[0]["page"] = 1

    def handler(endpoint, params):
        return page2 if params.get("page") == 2 else page1

    with pytest.raises(PaginationError, match="returned page 1"):
        fetch_all_pages(FakeClient(handler), "/country/CHL/indicator/X", {"per_page": 2})


def test_fetch_all_pages_raises_when_total_changes(fixtures_dir):
    page1 = json.loads((fixtures_dir / "api_page_two.json").read_text())
    page2 = json.loads((fixtures_dir / "api_page_two_second.json").read_text())
    page2[0]["total"] = 5

    def handler(endpoint, params):
        return page2 if params.get("page") == 2 else page1

    with pytest.raises(PaginationError, match="total changed"):
        fetch_all_pages(FakeClient(handler), "/country/CHL/indicator/X", {"per_page": 2})


def test_fetch_all_pages_propagates_single_page_failure(fixtures_dir):
    page1 = json.loads((fixtures_dir / "api_page_two.json").read_text())
    error = RuntimeError("page 2 exploded")

    def handler(endpoint, params):
        return error if params.get("page") == 2 else page1

    archived = []
    with pytest.raises(RuntimeError):
        fetch_all_pages(
            FakeClient(handler),
            "/country/CHL/indicator/X",
            {"per_page": 2},
            on_page=lambda page: archived.append(page.metadata.page),
        )
    # Page 1 is delivered to the archive callback before page 2 fails.
    assert archived == [1]
