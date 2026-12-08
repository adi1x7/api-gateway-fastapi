"""Shared fixtures."""

from __future__ import annotations

from contextlib import asynccontextmanager

import fakeredis.aioredis
import httpx
import pytest
from jose import jwt
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from gateway.app.core.config import clear_settings_cache, get_settings
from gateway.app.core.database import initialize_database
from gateway.app.middleware.rate_limit_store import MemoryRateLimitBackend

TEST_SECRET = "test-secret-key-at-least-32-characters"


@pytest.fixture(autouse=True)
def _reset_settings_cache(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", TEST_SECRET)
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://gateway:gateway@127.0.0.1/gateway")
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:6379/0")
    monkeypatch.setenv("API_KEY_CACHE_TTL_SEC", "60")
    monkeypatch.setenv("ENABLE_LEGACY_PROXY", "false")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_EMAIL", "admin@example.com")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_PASSWORD", "admin-test-password")
    monkeypatch.setenv("JWT_AUDIENCE", "")
    monkeypatch.setenv("JWT_ISSUER", "")
    clear_settings_cache()
    yield
    clear_settings_cache()


def mint_jwt(sub: str = "user-1", secret: str = TEST_SECRET) -> str:
    return jwt.encode({"sub": sub}, secret, algorithm="HS256")


@pytest.fixture
def legacy_resources(monkeypatch):
    """Exercise the real app lifespan without requiring network services."""
    import gateway.app.main as main

    monkeypatch.setenv("ENABLE_LEGACY_PROXY", "true")

    def database(settings):
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        return engine, async_sessionmaker(engine, expire_on_commit=False)

    monkeypatch.setattr(main, "create_database", database)
    monkeypatch.setattr(
        main, "create_redis", lambda settings: fakeredis.aioredis.FakeRedis(decode_responses=True)
    )


@pytest.fixture
async def client():
    from gateway.app.main import create_app

    app = create_app()

    @asynccontextmanager
    async def lifespan(application):
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        application.state.settings = get_settings()
        application.state.session_factory = async_sessionmaker(engine, expire_on_commit=False)
        application.state.redis = redis
        application.state.rate_limit_backend = MemoryRateLimitBackend(rate=10000, capacity=10000)
        await initialize_database(engine, application.state.settings)
        try:
            yield
        finally:
            await redis.aclose()
            await engine.dispose()

    app.router.lifespan_context = lifespan
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as http:
            http.gateway_app = app
            yield http


@pytest.fixture
async def developer(client):
    credentials = {"email": "developer@example.com", "password": "developer-password"}
    registration = await client.post("/portal/register", json=credentials)
    assert registration.status_code == 201
    login = await client.post("/portal/login", json=credentials)
    assert login.status_code == 200
    return {
        "id": registration.json()["id"],
        "headers": {"Authorization": f"Bearer {login.json()['access_token']}"},
    }


@pytest.fixture
async def admin_headers(client):
    result = await client.post(
        "/portal/login", json={"email": "admin@example.com", "password": "admin-test-password"}
    )
    assert result.status_code == 200
    return {"Authorization": f"Bearer {result.json()['access_token']}"}
