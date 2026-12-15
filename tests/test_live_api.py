"""Optional live integration check against the public World Bank API.

Skipped by default so the normal test suite is fully mocked. To enable:

    RUN_LIVE_TESTS=1 .venv/bin/pytest -m live tests/test_live_api.py
"""

from __future__ import annotations

import os

import pytest

from worldbank_pipeline.api_client import WorldBankClient
from worldbank_pipeline.config import ApiConfig

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.getenv("RUN_LIVE_TESTS") != "1",
        reason="Set RUN_LIVE_TESTS=1 to run the optional live World Bank API check",
    ),
]


def test_live_small_observation_request():
    config = ApiConfig(
        base_url="https://api.worldbank.org/v2",
        response_format="json",
        per_page=1000,
        timeout_seconds=20,
        max_retries=1,
        retry_backoff_seconds=0.5,
        max_concurrent_requests=1,
        request_delay_seconds=0,
        max_url_length=2000,
    )
    with WorldBankClient(config) as client:
        result = client.get_all_pages(
            "/country/CHL/indicator/NY.GDP.MKTP.CD",
            {"date": "2020:2021", "per_page": 1000},
        )
    assert result.expected_pages >= 1
    assert result.expected_total == len(result.records)
    assert result.expected_total > 0
    assert {record["date"] for record in result.records} <= {"2020", "2021"}
    assert all(record["indicator"]["id"] == "NY.GDP.MKTP.CD" for record in result.records)
