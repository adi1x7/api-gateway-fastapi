"""Full request lifecycle through the ASGI stack."""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from gateway.app.core.config import clear_settings_cache
from gateway.app.main import create_app
from gateway.tests.conftest import mint_jwt


@pytest.fixture()
def integration_app(monkeypatch: pytest.MonkeyPatch, legacy_resources):
    monkeypatch.setenv("JWT_SECRET", "test-secret-key-at-least-32-characters")
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("API_KEYS", "service-key-1")
    monkeypatch.setenv("PUBLIC_PATHS", "/health,/metrics,/docs,/redoc,/openapi.json")
    monkeypatch.setenv("DEFAULT_BACKEND_URL", "http://mock-backend")
    monkeypatch.setenv("SERVICE_ROUTES_JSON", "{}")
    monkeypatch.setenv("RATE_LIMIT_RPS", "1000")
    monkeypatch.setenv("RATE_LIMIT_BURST", "2000")
    monkeypatch.delenv("REDIS_URL", raising=False)
    clear_settings_cache()
    return create_app()


def test_health_unauthenticated(integration_app):
    with TestClient(integration_app) as client:
        r = client.get("/health")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"


def test_proxy_with_jwt(integration_app):
    class MockTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"proxied": True, "url": str(request.url)})

    with TestClient(integration_app) as client:
        integration_app.state.http_client = httpx.AsyncClient(transport=MockTransport())
        token = mint_jwt(secret="test-secret-key-at-least-32-characters")
        r = client.get("/api/demo", headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 200
        body = r.json()
        assert body["proxied"] is True
        assert "mock-backend" in body["url"]


def test_proxy_with_api_key(integration_app):
    class MockTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            return httpx.Response(201, json={"created": True})

    with TestClient(integration_app) as client:
        integration_app.state.http_client = httpx.AsyncClient(transport=MockTransport())
        r = client.post("/api/items", headers={"X-API-Key": "service-key-1"}, json={"name": "x"})
        assert r.status_code == 201


def test_proxy_rejects_without_auth(integration_app):
    with TestClient(integration_app) as client:
        r = client.get("/api/demo")
        assert r.status_code == 401
        payload = r.json()
        assert "error" in payload


def test_rate_limit_returns_429(integration_app, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("RATE_LIMIT_RPS", "1")
    monkeypatch.setenv("RATE_LIMIT_BURST", "1")
    monkeypatch.setenv("PUBLIC_PATHS", "/health")
    clear_settings_cache()
    app = create_app()

    class MockTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"ok": True})

    token = mint_jwt(secret="test-secret-key-at-least-32-characters")
    with TestClient(app) as client:
        app.state.http_client = httpx.AsyncClient(transport=MockTransport())
        first = client.get("/api/r1", headers={"Authorization": f"Bearer {token}"})
        assert first.status_code == 200
        second = client.get("/api/r2", headers={"Authorization": f"Bearer {token}"})
        assert second.status_code == 429
        body = second.json()
        assert body["error"]["code"] == "rate_limit_exceeded"
