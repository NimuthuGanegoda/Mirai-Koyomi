"""Shared pytest fixtures."""

import pytest
from fastapi.testclient import TestClient

import src.api.app as app_module
from src.api.app import app, verify_api_key


@pytest.fixture(autouse=True)
def isolate_dependency_overrides():
    """Give every test a clean dependency-override table.

    Several test modules used to assign ``app.dependency_overrides`` at import
    time, which leaked into unrelated tests because pytest imports every module
    during collection.
    """
    app.dependency_overrides.clear()
    yield
    app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def isolate_fallback_keys(monkeypatch):
    """Start every test with no fallback API keys configured.

    ``FALLBACK_API_KEYS`` is read from the environment at import time, so a
    module that sets ``API_KEYS`` (or a developer's local ``.env``) would
    otherwise change auth behaviour between runs. Tests that need keys set
    them explicitly with ``monkeypatch``.
    """
    monkeypatch.setattr(app_module, "FALLBACK_API_KEYS", [])


@pytest.fixture
def client():
    """A TestClient without authentication."""
    return TestClient(app)


@pytest.fixture
def authenticated_client():
    """A TestClient whose API key dependency is always satisfied."""
    app.dependency_overrides[verify_api_key] = lambda: "test-key"
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
