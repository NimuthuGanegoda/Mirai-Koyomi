"""URL validation coverage beyond the original IPv4 prefix checks."""

import socket

import pytest
from fastapi import HTTPException

from src.api.app import validate_ics_url


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/calendar.ics",
        "http://192.168.1.1/calendar.ics",
        "http://10.0.0.1/calendar.ics",
        "http://172.16.0.1/calendar.ics",
        "http://172.31.255.255/calendar.ics",
        "http://0.0.0.0/calendar.ics",
        "http://169.254.169.254/latest/meta-data",
        "http://100.64.0.1/calendar.ics",  # CGNAT
        "http://198.18.0.1/calendar.ics",  # benchmarking range
        "http://[::1]/calendar.ics",
        "http://[fe80::1]/calendar.ics",
        "http://[fc00::1]/calendar.ics",
        "ftp://example.com/calendar.ics",
        "file:///etc/passwd",
    ],
)
def test_non_global_urls_are_rejected(url):
    with pytest.raises(HTTPException) as exc_info:
        validate_ics_url(url)
    assert exc_info.value.status_code == 400


def test_public_addresses_are_allowed():
    # 172.32.0.0/10 is public; the old "172." prefix check blocked it.
    assert validate_ics_url("http://172.32.0.1/calendar.ics") == "http://172.32.0.1/calendar.ics"
    assert validate_ics_url("https://8.8.8.8/calendar.ics") == "https://8.8.8.8/calendar.ics"


def test_hostname_resolving_to_private_ipv4_is_rejected(monkeypatch):
    monkeypatch.setattr(socket, "gethostbyname", lambda host: "10.1.2.3")
    with pytest.raises(HTTPException) as exc_info:
        validate_ics_url("http://internal.example.com/calendar.ics")
    assert exc_info.value.status_code == 400


def test_any_private_resolved_address_blocks_the_request(monkeypatch):
    """A host with one public and one private address must be rejected."""
    monkeypatch.setattr(socket, "gethostbyname", lambda host: "93.184.216.34")
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0)),
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("fd00::1", 0, 0, 0)),
        ],
    )
    with pytest.raises(HTTPException) as exc_info:
        validate_ics_url("http://mixed.example.com/calendar.ics")
    assert exc_info.value.status_code == 400
