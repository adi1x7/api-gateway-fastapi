"""Async API tests with real SQLAlchemy sessions and an in-process Redis substitute."""

import json
import re
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from jose import jwt
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import func, select

from gateway.app.core.database import initialize_database
from gateway.app.core.security import hash_api_key, verify_password
from gateway.app.models import ApiKey, Developer, RequestLog, SubscriptionPlan
from gateway.tests.conftest import TEST_SECRET

pytestmark = pytest.mark.asyncio


async def test_registration_hashes_password_normalizes_email_and_rejects_duplicate(client):
    payload = {"email": "Alice@EXAMPLE.COM", "password": "a-long-password"}
    result = await client.post("/portal/register", json=payload)
    assert result.status_code == 201
    assert result.json()["email"] == "alice@example.com"
    assert result.json()["role"] == "DEVELOPER"
    assert "password" not in result.text
    async with client.gateway_app.state.session_factory() as session:
        user = await session.get(Developer, result.json()["id"])
        assert user.password_hash.startswith("$argon2id$")
        assert verify_password(payload["password"], user.password_hash)
    duplicate = await client.post(
        "/portal/register", json={**payload, "email": "alice@example.com"}
    )
    assert duplicate.status_code == 409


async def test_registration_cannot_choose_role_or_leak_validation_inputs(client):
    payload = {"email": "role@example.com", "password": "secret-password", "role": "ADMIN"}
    result = await client.post("/portal/register", json=payload)
    assert result.status_code == 422
    assert payload["password"] not in result.text
    result = await client.post(
        "/portal/register", json={"email": "bad", "password": "short-secret"}
    )
    assert result.status_code == 422
    assert "short-secret" not in result.text


async def test_login_and_invalid_password(client, developer):
    result = await client.post(
        "/portal/login", json={"email": "DEVELOPER@example.com", "password": "developer-password"}
    )
    assert result.status_code == 200
    assert result.headers["cache-control"] == "no-store"
    claims = jwt.decode(result.json()["access_token"], TEST_SECRET, algorithms=["HS256"])
    assert claims["sub"] == str(developer["id"])
    assert claims["exp"] > claims["iat"]
    for email in ("developer@example.com", "unknown@example.com"):
        result = await client.post(
            "/portal/login", json={"email": email, "password": "incorrect-password"}
        )
        assert result.status_code == 401
        assert result.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize(
    "kind",
    ["expired", "wrong_signature", "missing_exp", "invalid_subject", "wrong_type", "deleted_user"],
)
async def test_portal_rejects_bad_tokens(client, developer, kind):
    now = datetime.now(timezone.utc)
    claims = {
        "sub": str(developer["id"]),
        "iat": now,
        "exp": now + timedelta(minutes=1),
        "type": "portal_access",
    }
    secret = TEST_SECRET
    if kind == "expired":
        claims["exp"] = now - timedelta(seconds=5)
    elif kind == "wrong_signature":
        secret = "another-secret-that-is-at-least-32-characters"
    elif kind == "missing_exp":
        del claims["exp"]
    elif kind == "invalid_subject":
        claims["sub"] = "user-not-a-number"
    elif kind == "wrong_type":
        claims["type"] = "refresh"
    else:
        claims["sub"] = "999999"
    token = jwt.encode(claims, secret, algorithm="HS256")
    result = await client.get("/portal/keys", headers={"Authorization": f"Bearer {token}"})
    assert result.status_code == 401


async def test_portal_requires_jwt_not_a_legacy_key(client):
    for headers in ({}, {"X-API-Key": "service-key-1"}):
        response = await client.post("/portal/keys", json={}, headers=headers)
        assert response.status_code == 401


async def test_key_plaintext_once_cache_and_revocation(client, developer):
    result = await client.post("/portal/keys", json={}, headers=developer["headers"])
    assert result.status_code == 201
    assert result.headers["cache-control"] == "no-store"
    body = result.json()
    plaintext = body["api_key"]
    assert re.fullmatch(r"th_live_[0-9a-f]{32}", plaintext)
    assert body["key_prefix"] == plaintext[:10]
    digest = hash_api_key(plaintext)
    async with client.gateway_app.state.session_factory() as session:
        key = await session.get(ApiKey, body["id"])
        assert key.key_hash == digest
        assert key.developer_id == developer["id"]
        assert not key.is_revoked
    redis = client.gateway_app.state.redis
    cached = await redis.get(f"apikey:{digest}")
    assert plaintext not in cached
    assert json.loads(cached)["rate_limit_per_min"] == 10
    assert 0 < await redis.ttl(f"apikey:{digest}") <= 60
    listing = await client.get("/portal/keys", headers=developer["headers"])
    assert plaintext not in listing.text
    assert digest not in listing.text
    assert "api_key" not in listing.json()[0]
    for _ in range(2):
        result = await client.delete(f"/portal/keys/{body['id']}", headers=developer["headers"])
        assert result.status_code == 204
        assert result.content == b""
    assert await redis.get(f"apikey:{digest}") is None
    async with client.gateway_app.state.session_factory() as session:
        assert (await session.get(ApiKey, body["id"])).is_revoked


async def test_keys_cannot_be_listed_or_revoked_by_another_developer(client, developer):
    key = (await client.post("/portal/keys", json={}, headers=developer["headers"])).json()
    credentials = {"email": "other@example.com", "password": "other-user-password"}
    await client.post("/portal/register", json=credentials)
    token = (await client.post("/portal/login", json=credentials)).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert (await client.get("/portal/keys", headers=headers)).json() == []
    assert (await client.delete(f"/portal/keys/{key['id']}", headers=headers)).status_code == 404
    assert (await client.delete("/portal/keys/999999", headers=headers)).status_code == 404


async def test_plan_selection_and_unknown_plan(client, developer):
    plans = (await client.get("/portal/plans", headers=developer["headers"])).json()
    assert {plan["name"] for plan in plans} == {"FREE", "PRO"}
    pro = next(plan for plan in plans if plan["name"] == "PRO")
    response = await client.post(
        "/portal/keys", json={"plan_id": pro["id"]}, headers=developer["headers"]
    )
    assert response.status_code == 201
    assert response.json()["plan_id"] == pro["id"]
    assert (
        await client.post("/portal/keys", json={"plan_id": 99999}, headers=developer["headers"])
    ).status_code == 404


async def test_admin_only_routes_and_role_rechecked_from_database(client, developer, admin_headers):
    payload = {"prefix": "/v1/catalog", "target_url": "http://catalog-python:8000/"}
    assert (await client.post("/admin/routes", json=payload)).status_code == 401
    assert (
        await client.post("/admin/routes", json=payload, headers=developer["headers"])
    ).status_code == 403
    async with client.gateway_app.state.session_factory() as session:
        admin = await session.scalar(
            select(Developer).where(Developer.email == "admin@example.com")
        )
        admin.role = "DEVELOPER"
        await session.commit()
    assert (
        await client.post("/admin/routes", json=payload, headers=admin_headers)
    ).status_code == 403


async def test_route_create_patch_cache_invalidation_and_conflicts(client, admin_headers):
    redis = client.gateway_app.state.redis
    await redis.set("route:/v1/billing", "stale", ex=60)
    payload = {
        "prefix": "/v1/billing",
        "target_url": "http://billing-java:8080/",
        "transform_rules": {
            "rename_request_fields": {"user_id": "userId", "amount_inr": "amountInr"}
        },
    }
    response = await client.post("/admin/routes", json=payload, headers=admin_headers)
    assert response.status_code == 201
    route = response.json()
    assert route["target_url"] == "http://billing-java:8080"
    assert await redis.get("route:/v1/billing") is None
    assert (
        await client.post("/admin/routes", json=payload, headers=admin_headers)
    ).status_code == 409
    for prefix in ("/v1/billing", "/v1/payments"):
        await redis.set(f"route:{prefix}", "stale", ex=60)
    response = await client.patch(
        f"/admin/routes/{route['id']}",
        headers=admin_headers,
        json={
            "prefix": "/v1/payments",
            "cache_ttl_sec": 30,
            "is_active": False,
        },
    )
    assert response.status_code == 200
    assert response.json()["transform_rules"]["rename_request_fields"]["user_id"] == "userId"
    assert not response.json()["is_active"]
    assert await redis.mget(["route:/v1/billing", "route:/v1/payments"]) == [None, None]
    assert (
        await client.patch("/admin/routes/999999", json={"is_active": False}, headers=admin_headers)
    ).status_code == 404


@pytest.mark.parametrize(
    "patch",
    [
        {},
        {"target_url": None},
        {"cache_ttl_sec": -1},
        {"prefix": "/portal/login"},
        {"target_url": "file:///etc/passwd"},
        {"target_url": "http://user:password@host"},
        {"transform_rules": {"typo": []}},
        {"transform_rules": {"rename_request_fields": {"a": "x", "b": "x"}}},
    ],
)
async def test_invalid_route_edits_are_422(client, admin_headers, patch):
    response = await client.patch("/admin/routes/1", json=patch, headers=admin_headers)
    assert response.status_code == 422


async def test_unknown_control_plane_paths_do_not_proxy(client):
    for path in ("/admin/unknown", "/portal/unknown"):
        assert (await client.get(path)).status_code == 404


async def test_analytics_is_monthly_tenant_scoped_and_uses_quota_counters(
    client, developer, admin_headers
):
    state = client.gateway_app.state
    key = (await client.post("/portal/keys", json={}, headers=developer["headers"])).json()
    other = (await client.post("/portal/keys", json={}, headers=admin_headers)).json()
    now = datetime.now(timezone.utc)
    month = now.strftime("%Y-%m")
    old = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
    async with state.session_factory() as session:
        for key_id, status, latency, created in (
            (key["id"], 200, 10, now),
            (key["id"], 500, 30, now),
            (other["id"], 503, 900, now),
            (key["id"], 200, 800, old),
        ):
            session.add(
                RequestLog(
                    correlation_id=str(uuid4()),
                    api_key_id=key_id,
                    method="GET",
                    path="/v1/catalog/items",
                    status_code=status,
                    latency_ms=latency,
                    created_at=created,
                )
            )
        await session.commit()
    await state.redis.set(f"quota:{key['id']}:{month}", 7)
    # Revocation must preserve historical usage.
    await client.delete(f"/portal/keys/{key['id']}", headers=developer["headers"])
    response = await client.get("/portal/analytics", headers=developer["headers"])
    assert response.status_code == 200
    body = response.json()
    assert body["request_count"] == 2
    assert body["avg_latency_ms"] == 20
    assert body["error_rate"] == 0.5
    assert body["month"] == month
    assert body["quota_usage"] == [
        {
            "api_key_id": key["id"],
            "plan_id": key["plan_id"],
            "is_revoked": True,
            "used": 7,
            "limit": 500,
            "remaining": 493,
        }
    ]


async def test_empty_analytics(client, developer):
    body = (await client.get("/portal/analytics", headers=developer["headers"])).json()
    assert body["request_count"] == 0
    assert body["error_rate"] == 0
    assert body["avg_latency_ms"] == 0
    assert body["quota_usage"] == []


async def test_revocation_redis_failure_is_visible_and_retryable(client, developer, monkeypatch):
    key = (await client.post("/portal/keys", json={}, headers=developer["headers"])).json()
    redis = client.gateway_app.state.redis
    original = redis.delete
    monkeypatch.setattr(redis, "delete", AsyncMock(side_effect=RedisConnectionError("offline")))
    response = await client.delete(f"/portal/keys/{key['id']}", headers=developer["headers"])
    assert response.status_code == 503
    assert response.headers["retry-after"] == "1"
    async with client.gateway_app.state.session_factory() as session:
        assert (await session.get(ApiKey, key["id"])).is_revoked
    monkeypatch.setattr(redis, "delete", original)
    assert (
        await client.delete(f"/portal/keys/{key['id']}", headers=developer["headers"])
    ).status_code == 204
    assert await redis.get(f"apikey:{hash_api_key(key['api_key'])}") is None


async def test_create_key_returns_only_plaintext_copy_when_cache_write_fails(
    client, developer, monkeypatch
):
    monkeypatch.setattr(
        client.gateway_app.state.redis,
        "set",
        AsyncMock(side_effect=RedisConnectionError("offline")),
    )
    response = await client.post("/portal/keys", json={}, headers=developer["headers"])
    assert response.status_code == 201
    async with client.gateway_app.state.session_factory() as session:
        key = await session.get(ApiKey, response.json()["id"])
        assert key.key_hash == hash_api_key(response.json()["api_key"])


async def test_analytics_does_not_report_zero_quota_on_redis_failure(
    client, developer, monkeypatch
):
    await client.post("/portal/keys", json={}, headers=developer["headers"])
    monkeypatch.setattr(
        client.gateway_app.state.redis,
        "mget",
        AsyncMock(side_effect=RedisConnectionError("offline")),
    )
    assert (await client.get("/portal/analytics", headers=developer["headers"])).status_code == 503


async def test_seed_is_repeatable_and_does_not_reset_plans_or_elevate_users(client):
    state = client.gateway_app.state
    async with state.session_factory() as session:
        plan = await session.scalar(select(SubscriptionPlan).where(SubscriptionPlan.name == "FREE"))
        plan.monthly_quota = 750
        admin = await session.scalar(
            select(Developer).where(Developer.email == "admin@example.com")
        )
        original_hash = admin.password_hash
        admin.role = "DEVELOPER"
        await session.commit()
        engine = session.bind
    await initialize_database(engine, state.settings)
    async with state.session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(SubscriptionPlan)) == 2
        assert await session.scalar(select(func.count()).select_from(Developer)) == 1
        plan = await session.scalar(select(SubscriptionPlan).where(SubscriptionPlan.name == "FREE"))
        assert plan.monthly_quota == 750
        admin = await session.scalar(select(Developer))
        assert admin.role == "DEVELOPER"
        assert admin.password_hash == original_hash
