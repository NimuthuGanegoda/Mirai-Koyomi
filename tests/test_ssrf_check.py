import pytest
from fastapi.testclient import TestClient
from src.api.app import app, verify_api_key
import socket
from unittest.mock import patch

client = TestClient(app)

@pytest.fixture
def mock_dns_resolve():
    with patch("socket.gethostbyname") as mock:
        yield mock

def test_combined_calendar_local_ip_127(mock_dns_resolve):
    mock_dns_resolve.return_value = "127.0.0.1"
    response = client.get("/api/v1/combined_calendar?ics_url=http://example.com/test.ics")
    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid URL provided"

def test_combined_calendar_local_ip_192(mock_dns_resolve):
    mock_dns_resolve.return_value = "192.168.1.1"
    response = client.get("/api/v1/combined_calendar?ics_url=http://example.com/test.ics")
    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid URL provided"

def test_combined_calendar_local_ip_10(mock_dns_resolve):
    mock_dns_resolve.return_value = "10.0.0.1"
    response = client.get("/api/v1/combined_calendar?ics_url=http://example.com/test.ics")
    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid URL provided"

def test_combined_calendar_local_ip_172(mock_dns_resolve):
    mock_dns_resolve.return_value = "172.16.0.1"
    response = client.get("/api/v1/combined_calendar?ics_url=http://example.com/test.ics")
    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid URL provided"

def test_combined_calendar_local_ip_0(mock_dns_resolve):
    mock_dns_resolve.return_value = "0.0.0.0"
    response = client.get("/api/v1/combined_calendar?ics_url=http://example.com/test.ics")
    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid URL provided"

def test_combined_calendar_local_ip_169(mock_dns_resolve):
    mock_dns_resolve.return_value = "169.254.169.254"
    response = client.get("/api/v1/combined_calendar?ics_url=http://example.com/test.ics")
    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid URL provided"

def test_combined_calendar_invalid_scheme():
    response = client.get("/api/v1/combined_calendar?ics_url=ftp://example.com/test.ics")
    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid URL scheme. Must be http or https."

def test_combined_calendar_unknown_host(mock_dns_resolve):
    mock_dns_resolve.side_effect = socket.gaierror
    response = client.get("/api/v1/combined_calendar?ics_url=http://unknown-host.invalid/test.ics")
    assert response.status_code == 400
    assert response.json()["detail"] == "Failed to fetch the provided ICS URL"


def test_second_dns_lookup_failure_fails_closed(mock_dns_resolve):
    # gethostbyname succeeds with a public address, but getaddrinfo fails.
    # The validator must refuse rather than skip the IP checks.
    mock_dns_resolve.return_value = "93.184.216.34"
    with patch("socket.getaddrinfo", side_effect=socket.gaierror):
        response = client.get("/api/v1/combined_calendar?ics_url=http://example.com/test.ics")
    assert response.status_code == 400
    assert response.json()["detail"] == "Failed to fetch the provided ICS URL"


@pytest.fixture(autouse=True)
def bypass_api_key():
    from src.api.app import app, verify_api_key
    app.dependency_overrides[verify_api_key] = lambda: "test"
    yield
    app.dependency_overrides.clear()
