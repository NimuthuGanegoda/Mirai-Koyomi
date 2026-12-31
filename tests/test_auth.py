"""Authentication behaviour, including the Redis failure paths."""

import hashlib

import pytest
from fastapi.testclient import TestClient

import src.api.app as app_module
from src.api.app import app, verify_api_key

client = TestClient(app)


@pytest.fixture(autouse=True)
def _restore_redis():
    saved_client = app_module.REDIS_CLIENT
    saved_keys = app_module.FALLBACK_API_KEYS
    yield
    app_module.REDIS_CLIENT = saved_client
    app_module.FALLBACK_API_KEYS = saved_keys


def test_authenticated_endpoints_require_a_key():
    for path in ("/api/v1/status", "/api/v1/version", "/api/v1/holidays?year=2026"):
        assert client.get(path).status_code == 401


def test_empty_key_is_rejected():
    response = client.get("/api/v1/version", headers={"X-API-Key": ""})
    assert response.status_code == 401


def test_header_key_is_accepted(monkeypatch):
    monkeypatch.setattr(app_module, "FALLBACK_API_KEYS", ["secret"])
    response = client.get("/api/v1/version", headers={"X-API-Key": "secret"})
    assert response.status_code == 200


def test_query_key_is_accepted(monkeypatch):
    monkeypatch.setattr(app_module, "FALLBACK_API_KEYS", ["secret"])
    response = client.get("/api/v1/version?api_key=secret")
    assert response.status_code == 200


def test_unknown_key_is_rejected(monkeypatch):
    monkeypatch.setattr(app_module, "FALLBACK_API_KEYS", ["secret"])
    response = client.get("/api/v1/version", headers={"X-API-Key": "nope"})
    assert response.status_code == 401


class _FakeJson:
    def __init__(self, data):
        self._data = data

    def get(self, key, path):
        return self._data


class _FakeRedis:
    def __init__(self, data):
        self._data = data

    def json(self):
        return _FakeJson(self._data)

    def pipeline(self):  # pragma: no cover - only called for valid keys
        raise AssertionError("pipeline() should not be reached")

    def get(self, key):
        return None

    def setex(self, *args, **kwargs):
        return True

    def close(self):
        return None

    def ping(self):
        return True


def test_malformed_redis_entry_returns_401_not_500(monkeypatch):
    """A Redis entry without a hash must not crash the request."""
    monkeypatch.setattr(app_module, "REDIS_CLIENT", _FakeRedis([{"hash": None}]))
    monkeypatch.setattr(app_module, "FALLBACK_API_KEYS", [])
    response = client.get("/api/v1/version", headers={"X-API-Key": "whatever"})
    assert response.status_code == 401


def test_revoked_redis_key_is_rejected(monkeypatch):
    key = "secret"
    digest = hashlib.sha256(key.encode()).hexdigest()
    monkeypatch.setattr(
        app_module, "REDIS_CLIENT", _FakeRedis([{"hash": digest, "active": False}])
    )
    response = client.get("/api/v1/version", headers={"X-API-Key": key})
    assert response.status_code == 401


def test_active_redis_key_is_accepted(monkeypatch):
    key = "secret"
    digest = hashlib.sha256(key.encode()).hexdigest()

    class _Pipeline:
        def incr(self, counter_key):
            return self

        def expire(self, counter_key, ttl):
            return self

        def execute(self):
            return [1, True]

    class _Redis(_FakeRedis):
        def pipeline(self):
            return _Pipeline()

    monkeypatch.setattr(
        app_module, "REDIS_CLIENT", _Redis([{"hash": digest, "active": True}])
    )
    response = client.get("/api/v1/version", headers={"X-API-Key": key})
    assert response.status_code == 200


def test_redis_outage_falls_back_to_environment_keys(monkeypatch):
    class _DownRedis(_FakeRedis):
        def json(self):
            raise app_module.redis.ConnectionError("connection refused")

    monkeypatch.setattr(app_module, "REDIS_CLIENT", _DownRedis([]))
    monkeypatch.setattr(app_module, "FALLBACK_API_KEYS", ["secret"])
    response = client.get("/api/v1/version", headers={"X-API-Key": "secret"})
    assert response.status_code == 200
