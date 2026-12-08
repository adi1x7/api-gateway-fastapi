"""Seed safety, readiness failures and an executable smoke-check contract."""

import json
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError

from gateway.app.core.config import Settings
from gateway.app.core.security import hash_api_key, verify_password
from gateway.app.models import ApiKey, ApiRoute, Developer, SubscriptionPlan
from scripts.seed_demo import DemoOptions, SeedConflict, seed_data
from scripts.smoke_demo import SmokeFailure, verify_stack


@pytest.mark.parametrize(
    "values",
    [
        {"admin_email": "same@example.com", "developer_email": "SAME@example.com"},
        {"admin_password": "short"},
        {"billing_url": "file:///private"},
        {"catalog_url": "http://user:password@catalog"},
    ],
)
def test_invalid_seed_configuration_is_rejected(values):
    with pytest.raises(ValidationError):
        DemoOptions(**values)


def test_separate_database_password_handles_url_punctuation(monkeypatch):
    from gateway.app.core import database

    captured = {}

    def engine(url, **kwargs):
        captured["url"] = url
        return object()

    monkeypatch.setattr(database, "create_async_engine", engine)
    monkeypatch.setattr(database, "async_sessionmaker", lambda *args, **kwargs: None)
    settings = Settings(
        DATABASE_URL="postgresql+asyncpg://gateway@postgres/gateway",
        DATABASE_PASSWORD="p@ss:/#word",
    )
    database.create_database(settings)
    assert captured["url"].password == "p@ss:/#word" and captured["url"].host == "postgres"
    assert "p@ss:/#word" not in str(captured["url"])


@pytest.mark.asyncio
async def test_seed_rerun_preserves_passwords_plans_and_existing_keys(client):
    state = client.gateway_app.state
    options = DemoOptions()
    first = await seed_data(state.session_factory, state.redis, options)
    async with state.session_factory() as session:
        admin = await session.scalar(
            select(Developer).where(Developer.email == options.admin_email)
        )
        original_hash = admin.password_hash
        assert verify_password(first.accounts[0].password, original_hash)
        pro = await session.scalar(select(SubscriptionPlan).where(SubscriptionPlan.name == "PRO"))
        pro.monthly_quota = 60000
        await session.commit()
    options = DemoOptions(admin_password="ignored-on-existing-account")
    second = await seed_data(state.session_factory, state.redis, options)
    assert first.api_key != second.api_key and first.key_id != second.key_id
    assert all(account.password is None for account in second.accounts)
    async with state.session_factory() as session:
        assert (
            await session.scalar(select(Developer).where(Developer.email == options.admin_email))
        ).password_hash == original_hash
        assert await session.scalar(select(func.count(ApiRoute.id))) == 2
        assert await session.scalar(select(func.count(SubscriptionPlan.id))) == 2
        assert (
            await session.scalar(select(SubscriptionPlan).where(SubscriptionPlan.name == "PRO"))
        ).monthly_quota == 60000
        keys = (await session.scalars(select(ApiKey))).all()
        assert len(keys) == 2 and not any(key.is_revoked for key in keys)
        assert {key.key_hash for key in keys} == {
            hash_api_key(first.api_key),
            hash_api_key(second.api_key),
        }
    cached = json.loads(await state.redis.get(f"apikey:{hash_api_key(second.api_key)}"))
    assert cached["monthly_quota"] == 60000 and second.api_key not in json.dumps(cached)


@pytest.mark.asyncio
async def test_seed_never_promotes_existing_developer(client):
    state = client.gateway_app.state
    response = await client.post(
        "/portal/register",
        json={"email": "demo-admin@example.com", "password": "existing-user-password"},
    )
    assert response.status_code == 201
    with pytest.raises(SeedConflict):
        await seed_data(state.session_factory, state.redis, DemoOptions())
    async with state.session_factory() as session:
        assert (await session.get(Developer, response.json()["id"])).role == "DEVELOPER"
        assert await session.scalar(select(func.count(ApiKey.id))) == 0
        assert await session.scalar(select(func.count(ApiRoute.id))) == 0


@pytest.mark.asyncio
async def test_seed_rolls_back_when_precommit_invalidation_fails(client, monkeypatch):
    state = client.gateway_app.state
    monkeypatch.setattr(
        state.redis, "delete", AsyncMock(side_effect=RedisConnectionError("offline"))
    )
    with pytest.raises(HTTPException):
        await seed_data(state.session_factory, state.redis, DemoOptions())
    async with state.session_factory() as session:
        assert (
            await session.scalar(
                select(Developer.id).where(Developer.email == "demo-admin@example.com")
            )
            is None
        )
        assert await session.scalar(select(func.count(ApiKey.id))) == 0


@pytest.mark.asyncio
async def test_seed_returns_only_key_copy_after_postcommit_cache_failure(client, monkeypatch):
    state = client.gateway_app.state
    original, calls = state.redis.delete, 0

    async def fail_second(*keys):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RedisConnectionError("offline")
        return await original(*keys)

    monkeypatch.setattr(state.redis, "delete", fail_second)
    result = await seed_data(state.session_factory, state.redis, DemoOptions())
    assert result.warnings and result.api_key.startswith("th_live_")
    async with state.session_factory() as session:
        assert (await session.get(ApiKey, result.key_id)).key_hash == hash_api_key(result.api_key)


@pytest.mark.asyncio
async def test_readiness_checks_dependencies_and_liveness_stays_available(client, monkeypatch):
    assert (await client.get("/ready")).status_code == 200
    monkeypatch.setattr(
        client.gateway_app.state.redis,
        "ping",
        AsyncMock(side_effect=RedisConnectionError("offline")),
    )
    assert (await client.get("/ready")).status_code == 503
    assert (await client.get("/health")).status_code == 200


@pytest.mark.asyncio
async def test_readiness_reports_database_failure(client, monkeypatch):
    def broken():
        raise OperationalError("SELECT 1", {}, Exception("unavailable"))

    monkeypatch.setattr(client.gateway_app.state, "session_factory", broken)
    assert (await client.get("/ready")).status_code == 503


@pytest.mark.parametrize("broken", [None, "mask", "cache", "idempotency", "duplicate", "quota"])
def test_smoke_check_detects_broken_integration(broken):
    charge = None
    post_count = 0

    def upstream(request):
        nonlocal charge, post_count
        headers = {
            "X-Correlation-ID": str(uuid4()),
            "X-RateLimit-Remaining": "90",
            "X-Cache": "HIT",
        }
        if request.url.path == "/ready":
            return httpx.Response(200, json={"status": "ok"})
        if broken == "quota":
            return httpx.Response(429, json={"error": "quota"})
        if request.url.path == "/v1/catalog/items":
            item = {"item_id": 1, "unit_price": 25}
            if broken == "mask":
                item["supplier_secret"] = "private"
            if broken == "cache":
                headers["X-Cache"] = "MISS"
            return httpx.Response(200, headers=headers, json=[item])
        if request.url.path == "/v1/billing/charge":
            post_count += 1
            data = json.loads(request.content)
            charge = {
                "userId": data["user_id"],
                "amountInr": data["amount_inr"],
                "transactionId": "demo-id",
            }
            if post_count == 2 and broken != "idempotency":
                headers["X-Idempotent-Replay"] = "true"
            return httpx.Response(201, headers=headers, json=charge)
        return httpx.Response(
            200, headers=headers, json=[charge, charge] if broken == "duplicate" else [charge]
        )

    with httpx.Client(base_url="http://gateway", transport=httpx.MockTransport(upstream)) as client:
        if broken:
            with pytest.raises(SmokeFailure):
                verify_stack(client)
        else:
            assert verify_stack(client)["transaction_id"] == "demo-id"
