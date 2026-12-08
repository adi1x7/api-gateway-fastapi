"""Opt-in integration test. Uses an isolated PostgreSQL schema, never drops a database."""

import os
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from gateway.app.core.database import initialize_database
from gateway.app.middleware.rate_limit_store import MemoryRateLimitBackend
from gateway.app.models import ApiKey, ApiRoute, SubscriptionPlan

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def test_real_postgres_and_redis_control_plane(monkeypatch):
    database_url = os.getenv("TEST_DATABASE_URL")
    redis_url = os.getenv("TEST_REDIS_URL")
    if not database_url or not redis_url:
        pytest.skip(
            "Set TEST_DATABASE_URL and TEST_REDIS_URL for real PostgreSQL/Redis verification"
        )

    import gateway.app.main as main

    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("REDIS_URL", redis_url)
    # This identifier is generated locally, never taken from configuration/input.
    schema = "test_" + uuid4().hex
    setup_engine = create_async_engine(database_url)
    async with setup_engine.begin() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))

    def isolated_database(settings):
        engine = create_async_engine(
            database_url, connect_args={"server_settings": {"search_path": schema}}
        )
        return engine, async_sessionmaker(engine, expire_on_commit=False)

    monkeypatch.setattr(main, "create_database", isolated_database)
    app = main.create_app()
    cache_keys = []
    try:
        async with app.router.lifespan_context(app):
            app.state.rate_limit_backend = MemoryRateLimitBackend(rate=10000, capacity=10000)
            try:
                # Run startup twice against PostgreSQL, with its advisory lock.
                await initialize_database(app.state.engine, app.state.settings)
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://test"
                ) as client:
                    credentials = {"email": "real@example.com", "password": "integration-password"}
                    assert (
                        await client.post("/portal/register", json=credentials)
                    ).status_code == 201
                    token = (await client.post("/portal/login", json=credentials)).json()[
                        "access_token"
                    ]
                    headers = {"Authorization": f"Bearer {token}"}
                    response = await client.post("/portal/keys", json={}, headers=headers)
                    assert response.status_code == 201
                    key_id = response.json()["id"]
                    async with app.state.session_factory() as session:
                        key = await session.get(ApiKey, key_id)
                        cache_key = f"apikey:{key.key_hash}"
                        cache_keys.append(cache_key)
                        assert await app.state.redis.get(cache_key)
                        assert len((await session.scalars(select(SubscriptionPlan))).all()) == 2
                    assert (
                        await client.delete(f"/portal/keys/{key_id}", headers=headers)
                    ).status_code == 204
                    assert await app.state.redis.get(cache_key) is None
                    token = (
                        await client.post(
                            "/portal/login",
                            json={
                                "email": "admin@example.com",
                                "password": "admin-test-password",
                            },
                        )
                    ).json()["access_token"]
                    headers = {"Authorization": f"Bearer {token}"}
                    prefix = "/v1/test-" + uuid4().hex
                    cache_keys.append(f"route:{prefix}")
                    cache_keys.append(f"meta-version:route:{prefix}")
                    response = await client.post(
                        "/admin/routes",
                        headers=headers,
                        json={
                            "prefix": prefix,
                            "target_url": "http://billing-java:8080",
                            "transform_rules": {"rename_request_fields": {"user_id": "userId"}},
                        },
                    )
                    assert response.status_code == 201
                    async with app.state.session_factory() as session:
                        route = await session.get(ApiRoute, response.json()["id"])
                        assert route.transform_rules["rename_request_fields"] == {
                            "user_id": "userId"
                        }
                        kind = await session.scalar(
                            text(
                                "SELECT data_type FROM information_schema.columns "
                                "WHERE table_schema = :schema AND table_name = 'api_routes' "
                                "AND column_name = 'transform_rules'"
                            ),
                            {"schema": schema},
                        )
                        assert kind == "jsonb"
            finally:
                if cache_keys:
                    await app.state.redis.delete(*cache_keys)
    finally:
        async with setup_engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await setup_engine.dispose()
