"""Tests for the HTTP client: retries, errors, API-level errors and pagination."""

from __future__ import annotations

import json

import httpx
import pytest

from conftest import FakeClient
from worldbank_pipeline.api_client import (
    WorldBankClient,
    _parse_retry_after,
    sanitize_params,
)
from worldbank_pipeline.config import ApiConfig
from worldbank_pipeline.exceptions import (
    ApiConnectionError,
    ApiHttpError,
    ApiResponseError,
    InvalidResponseError,
)


def api_config(**overrides) -> ApiConfig:
    values = {
        "base_url": "https://api.worldbank.org/v2",
        "response_format": "json",
        "per_page": 1000,
        "timeout_seconds": 5,
        "max_retries": 2,
        "retry_backoff_seconds": 0,
        "max_concurrent_requests": 1,
        "request_delay_seconds": 0,
        "max_url_length": 2000,
    }
    values.update(overrides)
    return ApiConfig(**values)


def make_client(handler, *, sleep_fn=None, config=None) -> tuple[WorldBankClient, list[float]]:
    sleeps: list[float] = []

    def record_sleep(value: float) -> None:
        sleeps.append(value)
        if sleep_fn is not None:
            sleep_fn(value)

    transport = httpx.MockTransport(handler)
    http_client = httpx.Client(transport=transport)
    client = WorldBankClient(
        config or api_config(),
        http_client=http_client,
        sleep_fn=record_sleep,
    )
    return client, sleeps


def json_response(payload, status_code=200, headers=None) -> httpx.Response:
    return httpx.Response(
        status_code,
        content=json.dumps(payload).encode("utf-8"),
        headers={"content-type": "application/json", **(headers or {})},
    )


def test_successful_request_sets_format_json_and_returns_raw_content():
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return json_response([{"page": 1, "pages": 1, "per_page": 1000, "total": 0}, []])

    client, sleeps = make_client(handler)
    result = client.get_json("/country/CHL/indicator/X", {"per_page": 1000})
    assert result.status_code == 200
    assert result.payload[0]["page"] == 1
    assert result.retry_count == 0
    assert result.content == b'[{"page": 1, "pages": 1, "per_page": 1000, "total": 0}, []]'
    assert "format=json" in str(requests[0].url)
    assert requests[0].url.host == "api.worldbank.org"
    assert requests[0].url.path == "/v2/country/CHL/indicator/X"
    assert sleeps == []
    client.close()


def test_retry_429_respects_retry_after_header():
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] == 1:
            return json_response(
                {"message": [{"id": "429", "key": "Too Many Requests", "value": "slow down"}]},
                status_code=429,
                headers={"retry-after": "0.25"},
            )
        return json_response([{"page": 1, "pages": 1, "per_page": 1000, "total": 0}, []])

    client, sleeps = make_client(handler)
    result = client.get_json("/country/CHL/indicator/X")
    assert result.retry_count == 1
    assert attempts["count"] == 2
    assert sleeps == [0.25]


def test_retry_503_then_success():
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] < 3:
            return httpx.Response(
                503, text="Service Unavailable", headers={"content-type": "text/plain"}
            )
        return json_response([])

    client, sleeps = make_client(handler)
    result = client.get_json("/sources")
    assert result.retry_count == 2
    assert attempts["count"] == 3
    assert sleeps == [0.0, 0.0]


def test_retry_timeout_then_success():
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise httpx.ReadTimeout("timed out", request=request)
        return json_response([{"ok": True}])

    client, sleeps = make_client(handler)
    result = client.get_json("/sources")
    assert result.retry_count == 1
    assert result.payload == [{"ok": True}]
    assert sleeps == [0.0]


def test_retry_connection_error_then_success():
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise httpx.ConnectError("connection refused", request=request)
        return json_response([{"ok": True}])

    client, _ = make_client(handler)
    result = client.get_json("/sources")
    assert result.retry_count == 1


def test_permanent_400_is_not_retried():
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        return json_response(
            {"message": [{"id": "120", "key": "Invalid value", "value": "bad parameter"}]},
            status_code=400,
        )

    client, sleeps = make_client(handler)
    with pytest.raises(ApiHttpError, match="HTTP 400"):
        client.get_json("/country/BAD/indicator/X")
    assert attempts["count"] == 1
    assert sleeps == []


def test_retries_exhausted_raise_http_error():
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        return httpx.Response(500, text="Internal Server Error")

    client, sleeps = make_client(handler, config=api_config(max_retries=2))
    with pytest.raises(ApiHttpError, match="after 3 attempt"):
        client.get_json("/sources")
    assert attempts["count"] == 3
    assert len(sleeps) == 2


def test_retries_exhausted_connection_error():
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        raise httpx.ReadTimeout("timeout", request=request)

    client, _ = make_client(handler, config=api_config(max_retries=1))
    with pytest.raises(ApiConnectionError, match="after 2 attempt"):
        client.get_json("/sources")
    assert attempts["count"] == 2


def test_zero_retries_does_not_retry():
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        return httpx.Response(503, text="unavailable")

    client, _ = make_client(handler, config=api_config(max_retries=0))
    with pytest.raises(ApiHttpError):
        client.get_json("/sources")
    assert attempts["count"] == 1


def test_api_level_error_on_http_200_is_not_treated_as_success():
    def handler(request: httpx.Request) -> httpx.Response:
        return json_response(
            [{"message": [{"id": "120", "key": "Invalid value", "value": "bad parameter"}]}]
        )

    client, _ = make_client(handler)
    with pytest.raises(ApiResponseError, match=r"\[120\] Invalid value: bad parameter"):
        client.get_json("/country/BAD/indicator/X")


def test_api_level_error_dict_payload():
    def handler(request: httpx.Request) -> httpx.Response:
        return json_response(
            {"message": [{"id": "175", "key": "Invalid format", "value": "deleted"}]}
        )

    client, _ = make_client(handler)
    with pytest.raises(ApiResponseError, match="deleted"):
        client.get_json("/country/CHL/indicator/OLD")


def test_malformed_json_raises_invalid_response():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, content=b"{not valid json", headers={"content-type": "application/json"}
        )

    client, _ = make_client(handler)
    with pytest.raises(InvalidResponseError, match="Malformed"):
        client.get_json("/sources")


def test_non_json_content_type_raises_invalid_response():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>oops</html>", headers={"content-type": "text/html"})

    client, _ = make_client(handler)
    with pytest.raises(InvalidResponseError, match="content-type"):
        client.get_json("/sources")


def test_get_all_pages_uses_configured_per_page_and_fetches_all_pages(fixtures_dir):
    page1 = [{"page": 1, "pages": 2, "per_page": 2, "total": 4}, [{"a": 1}, {"a": 2}]]
    page2 = [{"page": 2, "pages": 2, "per_page": 2, "total": 4}, [{"a": 3}, {"a": 4}]]

    def handler(request: httpx.Request) -> httpx.Response:
        page = request.url.params.get("page")
        return json_response(page2 if page == "2" else page1)

    client, _ = make_client(handler)
    result = client.get_all_pages("/country/CHL/indicator/X")
    assert result.expected_pages == 2
    assert len(result.records) == 4
    assert len(result.pages) == 2


def test_parse_retry_after_seconds_and_date():
    assert _parse_retry_after("2.5") == 2.5
    assert _parse_retry_after("0") == 0.0
    assert _parse_retry_after("not-a-date") is None
    assert _parse_retry_after(None) is None
    parsed = _parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT")
    assert parsed == 0.0


def test_sanitize_params_hides_sensitive_values():
    cleaned = sanitize_params({"format": "json", "api_key": "secret", "token": "abc"})
    assert cleaned == {"format": "json", "api_key": "***", "token": "***"}


def test_context_manager_closes_owned_client():
    client_config = api_config()
    client = WorldBankClient(client_config)
    with client as entered:
        assert entered is client
    assert client._client.is_closed


def test_fake_client_helper_available():
    # Sanity check for the in-memory client used by other test modules.
    fake = FakeClient(lambda endpoint, params: [endpoint, params])
    response = fake.get_json("/sources", {"per_page": 1})
    assert response.payload[0] == "/sources"
    assert response.params["format"] == "json"
