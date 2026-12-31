"""Tests for the endpoints that previously had no coverage."""

import pytest
from fastapi.testclient import TestClient

from src.api.app import app, verify_api_key

client = TestClient(app)


@pytest.fixture(autouse=True)
def auth():
    app.dependency_overrides[verify_api_key] = lambda: "test-key"
    yield
    app.dependency_overrides.clear()


def test_health_supports_get_and_head():
    assert client.get("/api/v1/health").status_code == 200
    assert client.head("/api/v1/health").status_code == 200


def test_version():
    response = client.get("/api/v1/version")
    assert response.status_code == 200
    body = response.json()
    assert body["version"]
    assert body["data_store_year_min"] == 2021
    assert body["data_store_year_max"] >= 2028


def test_status_reports_utc_timestamp():
    response = client.get("/api/v1/status")
    assert response.status_code == 200
    assert response.json()["timestamp"].endswith("+00:00")


def test_coverage():
    response = client.get("/api/v1/coverage?year=2026")
    assert response.status_code == 200
    assert response.json() == {"year": 2026, "coverage": "ok"}


def test_master_calendar_is_public():
    # No API key is sent: the endpoint must not require one.
    response = client.get("/api/v1/master_calendar")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/calendar")
    assert "BEGIN:VCALENDAR" in response.text


def test_check_holiday():
    hit = client.get("/api/v1/check_holiday?year=2026&month=1&day=15")
    assert hit.status_code == 200
    assert hit.json()["response"] is True

    miss = client.get("/api/v1/check_holiday?year=2026&month=1&day=16")
    assert miss.status_code == 200
    assert miss.json()["response"] is False


def test_holiday_info():
    hit = client.get("/api/v1/holiday_info?year=2026&month=1&day=15")
    assert hit.status_code == 200
    assert hit.json()["response"]["is_holiday"] is True

    miss = client.get("/api/v1/holiday_info?year=2026&month=1&day=16")
    assert miss.status_code == 200
    assert miss.json()["response"]["is_holiday"] is False


def test_holidays_reads_real_data():
    response = client.get("/api/v1/holidays?year=2026")
    assert response.status_code == 200
    assert len(response.json()["holidays"]) == 30


def test_holidays_simple_format():
    response = client.get("/api/v1/holidays?year=2026&month=1&format=simple")
    assert response.status_code == 200
    dates = response.json()["holidays"]
    assert dates
    assert all(isinstance(value, str) for value in dates)
    assert len(dates) == len(set(dates))
