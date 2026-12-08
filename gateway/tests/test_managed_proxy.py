"""Managed ASGI pipeline with SQLAlchemy, actual Lua and controlled HTTPX upstreams."""

import asyncio
import gzip
import inspect
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import httpx
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import select

from gateway.app.core.security import hash_api_key
from gateway.app.models import RequestLog

pytestmark = pytest.mark.asyncio


class Upstreams:
    def __init__(self):
        self.requests = []
        self.handler = None

    async def __call__(self, request):
        self.requests.append(request)
        if self.handler:
            response = self.handler(request)
            return await response if inspect.isawaitable(response) else response
        if request.url.host == "billing":
            payload = json.loads(request.content)
            if set(payload) != {"userId", "amountInr"}:
                return httpx.Response(400, json={"error": "camelCase required"})
            return httpx.Response(201, json={"transactionId": str(uuid4()), **payload})
        return httpx.Response(
            200,
            json=[
                {
                    "item_id": 1,
                    "unit_price": 799.5,
                    "internal_cost_code": "private-code",
                    "supplier_secret": "private-secret",
                    "nested": {"supplier_secret": "nested-secret", "ok": True},
                }
            ],
        )


@pytest.fixture
async def managed(client, developer, admin_headers):
    routes = {}
    for name, target, ttl, rules in [
        (
            "billing",
            "http://billing",
            0,
            {"rename_request_fields": {"user_id": "userId", "amount_inr": "amountInr"}},
        ),
        (
            "catalog",
            "http://catalog",
            30,
            {"mask_response_fields": ["internal_cost_code", "supplier_secret"]},
        ),
    ]:
        response = await client.post(
            "/admin/routes",
            headers=admin_headers,
            json={
                "prefix": f"/v1/{name}",
                "target_url": target,
                "cache_ttl_sec": ttl,
                "transform_rules": rules,
            },
        )
        assert response.status_code == 201, response.text
        routes[name] = response.json()["id"]
    response = await client.post("/portal/keys", headers=developer["headers"], json={})
    assert response.status_code == 201
    key = response.json()
    upstreams = Upstreams()
    async with httpx.AsyncClient(transport=httpx.MockTransport(upstreams), trust_env=False) as http:
        client.gateway_app.state.http_client = http
        yield SimpleNamespace(
            client=client,
            state=client.gateway_app.state,
            upstreams=upstreams,
            key=key,
            headers={"X-API-Key": key["api_key"]},
            developer=developer,
            admin_headers=admin_headers,
            routes=routes,
        )


async def test_api_key_lookup_cache_fallback_and_no_portal_jwt_auth(managed):
    m = managed
    for headers in ({}, {"X-API-Key": "bogus"}, m.developer["headers"]):
        response = await m.client.get("/v1/catalog/items", headers=headers)
        assert response.status_code == 401
        assert UUID(response.headers["x-correlation-id"]).version == 4
    digest = hash_api_key(m.key["api_key"])
    await m.state.redis.delete(f"apikey:{digest}")
    response = await m.client.get("/v1/catalog/items", headers=m.headers)
    assert response.status_code == 200
    assert json.loads(await m.state.redis.get(f"apikey:{digest}"))["id"] == m.key["id"]
    assert await m.state.redis.get("route:/v1/catalog")


async def test_revocation_rejects_even_a_repopulated_stale_cache(managed):
    m = managed
    cache_key = f"apikey:{hash_api_key(m.key['api_key'])}"
    stale = await m.state.redis.get(cache_key)
    assert (
        await m.client.delete(f"/portal/keys/{m.key['id']}", headers=m.developer["headers"])
    ).status_code == 204
    await m.state.redis.set(cache_key, stale, ex=60)
    assert (await m.client.get("/v1/catalog/items", headers=m.headers)).status_code == 401
    assert not m.upstreams.requests


async def test_dynamic_missing_inactive_and_renamed_routes(managed):
    m = managed
    assert (await m.client.get("/v1/unknown/items", headers=m.headers)).status_code == 404
    assert (await m.client.get("/v1/catalog/items", headers=m.headers)).status_code == 200
    response = await m.client.patch(
        f"/admin/routes/{m.routes['catalog']}", headers=m.admin_headers, json={"is_active": False}
    )
    assert response.status_code == 200
    assert (await m.client.get("/v1/catalog/items", headers=m.headers)).status_code == 503
    await m.client.patch(
        f"/admin/routes/{m.routes['catalog']}",
        headers=m.admin_headers,
        json={"prefix": "/v1/products", "is_active": True},
    )
    assert (await m.client.get("/v1/catalog/items", headers=m.headers)).status_code == 404
    assert (await m.client.get("/v1/products/items", headers=m.headers)).status_code == 200


async def test_legacy_proxy_is_disabled_by_default(managed):
    assert (await managed.client.get("/api/items", headers=managed.headers)).status_code == 404
    assert not managed.upstreams.requests


async def test_atomic_per_key_limit_and_headers(managed, monkeypatch):
    m = managed
    # Keep this test away from a wall-clock minute boundary. Atomic concurrency
    # and actual Redis TIME are covered separately by Lua and integration tests.
    from gateway.app.middleware import quota_limiter

    actual_window_keys = quota_limiter.window_keys
    seconds, _ = await m.state.redis.time()
    from datetime import datetime, timezone

    now = datetime.fromtimestamp(seconds, timezone.utc)

    def fixed_window(key_id, ignored):
        keys, _, month = actual_window_keys(key_id, now)
        return keys, int(seconds) + 60, month

    monkeypatch.setattr(quota_limiter, "window_keys", fixed_window)
    for remaining in reversed(range(10)):
        response = await m.client.get("/v1/catalog/items", headers=m.headers)
        assert response.status_code == 200
        assert response.headers["x-ratelimit-remaining"] == str(remaining)
    response = await m.client.get("/v1/catalog/items", headers=m.headers)
    assert response.status_code == 429
    assert response.headers["x-ratelimit-limit"] == "10"
    assert response.headers["x-ratelimit-remaining"] == "0"
    assert 1 <= int(response.headers["retry-after"]) <= 60
    second_key = (
        await m.client.post("/portal/keys", headers=m.developer["headers"], json={})
    ).json()["api_key"]
    assert (
        await m.client.get("/v1/catalog/items", headers={"X-API-Key": second_key})
    ).status_code == 200


async def test_monthly_quota_enforced_from_same_counter_as_analytics(managed):
    m = managed
    month = (await m.client.get("/portal/analytics", headers=m.developer["headers"])).json()[
        "month"
    ]
    await m.state.redis.set(f"quota:{m.key['id']}:{month}", 500)
    response = await m.client.get("/v1/catalog/items", headers=m.headers)
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "monthly_quota_exceeded"
    assert response.headers["x-quota-remaining"] == "0"
    assert not m.upstreams.requests


async def test_request_transform_and_identity_injection(managed):
    m = managed
    response = await m.client.post(
        "/v1/billing/charge",
        headers={
            **m.headers,
            "X-Tenant-ID": "someone-else",
            "X-Correlation-ID": "spoofed",
            "Authorization": "Bearer private",
            "Cookie": "private-cookie",
            "Connection": "x-remove",
            "X-Remove": "secret",
        },
        json={"user_id": 7, "amount_inr": 500.25},
    )
    assert response.status_code == 201, response.text
    forwarded = m.upstreams.requests[-1]
    assert json.loads(forwarded.content) == {"userId": 7, "amountInr": 500.25}
    assert forwarded.url.path == "/charge"
    assert forwarded.headers["x-tenant-id"] == str(m.developer["id"])
    assert forwarded.headers["x-correlation-id"] == response.headers["x-correlation-id"]
    for header in ("x-api-key", "authorization", "cookie", "x-remove"):
        assert header not in forwarded.headers
    assert int(forwarded.headers["content-length"]) == len(forwarded.content)


async def test_invalid_transform_does_not_forward_or_reserve_charge(managed):
    m = managed
    response = await m.client.post(
        "/v1/billing/charge",
        headers={**m.headers, "Idempotency-Key": "bad"},
        json={"user_id": 1, "userId": 2, "amount_inr": 5},
    )
    assert response.status_code == 400
    assert not m.upstreams.requests
    assert await m.state.redis.get(f"idem:{m.key['id']}:bad") is None


async def test_nested_masking_cache_hit_and_current_correlation(managed):
    m = managed
    first = await m.client.get("/v1/catalog/items", headers=m.headers)
    second = await m.client.get("/v1/catalog/items", headers=m.headers)
    assert first.status_code == second.status_code == 200
    assert first.headers["x-cache"] == "MISS" and second.headers["x-cache"] == "HIT"
    assert (
        first.json()
        == second.json()
        == [{"item_id": 1, "unit_price": 799.5, "nested": {"ok": True}}]
    )
    assert first.headers["x-correlation-id"] != second.headers["x-correlation-id"]
    assert len(m.upstreams.requests) == 1
    assert second.headers["x-ratelimit-remaining"] == "8"


async def test_cached_responses_are_scoped_to_key_query_and_representation(managed):
    m = managed
    await m.client.get("/v1/catalog/items?q=one", headers=m.headers)
    await m.client.get("/v1/catalog/items?q=two", headers=m.headers)
    await m.client.get("/v1/catalog/items?q=one", headers={**m.headers, "Accept-Language": "hi"})
    second = (await m.client.post("/portal/keys", headers=m.developer["headers"], json={})).json()[
        "api_key"
    ]
    await m.client.get("/v1/catalog/items?q=one", headers={"X-API-Key": second})
    assert len(m.upstreams.requests) == 4


async def test_cache_is_expiring_and_invalidated_by_route_configuration(managed):
    m = managed
    await m.client.get("/v1/catalog/items", headers=m.headers)
    keys = [key async for key in m.state.redis.scan_iter(match=f"cache:{m.key['id']}:*")]
    assert len(keys) == 1 and 0 < await m.state.redis.ttl(keys[0]) <= 30
    await m.state.redis.delete(keys[0])  # Equivalent cache-miss path after TTL expiry.
    await m.client.get("/v1/catalog/items", headers=m.headers)
    await m.client.patch(
        f"/admin/routes/{m.routes['catalog']}",
        headers=m.admin_headers,
        json={
            "transform_rules": {
                "mask_response_fields": ["internal_cost_code", "supplier_secret", "unit_price"]
            }
        },
    )
    response = await m.client.get("/v1/catalog/items", headers=m.headers)
    assert response.headers["x-cache"] == "MISS" and "unit_price" not in response.json()[0]
    assert len(m.upstreams.requests) == 3


@pytest.mark.parametrize(
    "headers",
    [
        {"Cache-Control": "private"},
        {"Cache-Control": "no-store"},
        {"Set-Cookie": "session=private"},
        {"Vary": "Accept, *"},
    ],
)
async def test_private_upstream_responses_are_not_cached(managed, headers):
    m = managed
    m.upstreams.handler = lambda request: httpx.Response(200, headers=headers, json={"item_id": 1})
    for _ in range(2):
        assert (await m.client.get("/v1/catalog/items", headers=m.headers)).headers[
            "x-cache"
        ] == "MISS"
    assert len(m.upstreams.requests) == 2


async def test_client_no_cache_bypasses_stored_response(managed):
    m = managed
    await m.client.get("/v1/catalog/items", headers=m.headers)
    response = await m.client.get(
        "/v1/catalog/items", headers={**m.headers, "Cache-Control": "no-cache"}
    )
    assert response.headers["x-cache"] == "MISS"
    assert len(m.upstreams.requests) == 2


async def test_compressed_json_is_masked_with_correct_response_headers(managed):
    m = managed
    m.upstreams.handler = lambda request: httpx.Response(
        200,
        content=gzip.compress(b'{"item_id":1,"supplier_secret":"secret"}'),
        headers={
            "Content-Type": "application/json",
            "Content-Encoding": "gzip",
            "ETag": "unmasked",
        },
    )
    response = await m.client.get("/v1/catalog/items", headers=m.headers)
    assert response.status_code == 200 and response.json() == {"item_id": 1}
    assert "content-encoding" not in response.headers and "etag" not in response.headers
    assert int(response.headers["content-length"]) == len(response.content)


async def test_non_json_cannot_bypass_response_masking(managed):
    m = managed
    m.upstreams.handler = lambda request: httpx.Response(200, text="supplier_secret=secret")
    response = await m.client.get("/v1/catalog/items", headers=m.headers)
    assert response.status_code == 502 and "supplier_secret=secret" not in response.text


@pytest.mark.parametrize("method", ["POST", "PUT"])
async def test_idempotent_replay_and_conflicting_request(managed, method):
    m = managed
    headers = {**m.headers, "Idempotency-Key": "charge-one"}
    first = await m.client.request(
        method, "/v1/billing/charge", headers=headers, json={"user_id": 7, "amount_inr": 500}
    )
    second = await m.client.request(
        method, "/v1/billing/charge", headers=headers, json={"user_id": 7, "amount_inr": 500}
    )
    assert first.status_code == second.status_code == 201
    assert first.content == second.content and second.headers["x-idempotent-replay"] == "true"
    assert first.headers["x-correlation-id"] != second.headers["x-correlation-id"]
    assert len(m.upstreams.requests) == 1
    assert 86390 <= await m.state.redis.ttl(f"idem:{m.key['id']}:charge-one") <= 86400
    conflict = await m.client.request(
        method, "/v1/billing/charge", headers=headers, json={"user_id": 7, "amount_inr": 501}
    )
    assert conflict.status_code == 409 and len(m.upstreams.requests) == 1


async def test_concurrent_charge_only_forwards_once(managed):
    m = managed
    entered, release = asyncio.Event(), asyncio.Event()

    async def slow(request):
        entered.set()
        await release.wait()
        return httpx.Response(201, json={"transactionId": "one"})

    m.upstreams.handler = slow
    headers = {**m.headers, "Idempotency-Key": "concurrent"}
    first = asyncio.create_task(
        m.client.post("/v1/billing/charge", headers=headers, json={"user_id": 1, "amount_inr": 5})
    )
    try:
        await asyncio.wait_for(entered.wait(), 5)
        second = await m.client.post(
            "/v1/billing/charge", headers=headers, json={"user_id": 1, "amount_inr": 5}
        )
        assert second.status_code == 409
        assert second.json()["error"]["code"] == "idempotency_pending"
    finally:
        release.set()
        result = await first
    assert result.status_code == 201 and len(m.upstreams.requests) == 1


async def test_uncertain_timeout_replays_error_instead_of_recharging(managed):
    m = managed

    def timeout(request):
        raise httpx.ReadTimeout("outcome unknown", request=request)

    m.upstreams.handler = timeout
    headers = {**m.headers, "Idempotency-Key": "uncertain"}
    first = await m.client.post(
        "/v1/billing/charge", headers=headers, json={"user_id": 1, "amount_inr": 5}
    )
    second = await m.client.post(
        "/v1/billing/charge", headers=headers, json={"user_id": 1, "amount_inr": 5}
    )
    assert first.status_code == second.status_code == 504
    assert second.headers["x-idempotent-replay"] == "true"
    assert len(m.upstreams.requests) == 1


async def test_idempotency_key_is_scoped_to_api_key(managed):
    m = managed
    second_key = (
        await m.client.post("/portal/keys", headers=m.developer["headers"], json={})
    ).json()["api_key"]
    for token in (m.key["api_key"], second_key):
        response = await m.client.post(
            "/v1/billing/charge",
            headers={"X-API-Key": token, "Idempotency-Key": "shared-name"},
            json={"user_id": 1, "amount_inr": 5},
        )
        assert response.status_code == 201
    assert len(m.upstreams.requests) == 2


@pytest.mark.parametrize("failure", ["status", "connect", "timeout"])
async def test_circuit_trips_after_five_and_fail_fast_does_not_forward(managed, failure):
    m = managed

    def fail(request):
        if failure == "connect":
            raise httpx.ConnectError("down", request=request)
        if failure == "timeout":
            raise httpx.ReadTimeout("down", request=request)
        return httpx.Response(503, json={"error": "down"})

    m.upstreams.handler = fail
    for _ in range(5):
        assert (await m.client.get("/v1/catalog/items", headers=m.headers)).status_code >= 500
    response = await m.client.get("/v1/catalog/items", headers=m.headers)
    assert response.status_code == 503 and response.headers["x-circuit-state"] == "OPEN"
    assert len(m.upstreams.requests) == 5
    await m.state.redis.delete("cb:/v1/catalog:cooldown")
    m.upstreams.handler = None
    response = await m.client.get("/v1/catalog/items", headers=m.headers)
    assert response.status_code == 200 and response.headers["x-circuit-state"] == "CLOSED"


async def test_breaker_denial_releases_unused_idempotency_reservation(managed):
    m = managed
    await m.state.redis.set("cb:/v1/billing:state", "OPEN")
    await m.state.redis.set("cb:/v1/billing:cooldown", "1", ex=30)
    response = await m.client.post(
        "/v1/billing/charge",
        headers={**m.headers, "Idempotency-Key": "not-sent"},
        json={"user_id": 1, "amount_inr": 5},
    )
    assert response.status_code == 503
    assert await m.state.redis.get(f"idem:{m.key['id']}:not-sent") is None


async def test_proxy_fails_closed_when_redis_is_unavailable(managed, monkeypatch):
    monkeypatch.setattr(
        managed.state.redis, "mget", AsyncMock(side_effect=RedisConnectionError("offline"))
    )
    response = await managed.client.get("/v1/catalog/items", headers=managed.headers)
    assert response.status_code == 503 and not managed.upstreams.requests


async def test_logs_include_cache_hits_denials_and_matching_correlation(managed):
    m = managed
    first = await m.client.get("/v1/catalog/items", headers=m.headers)
    second = await m.client.get("/v1/catalog/items", headers=m.headers)
    denied = await m.client.get("/v1/catalog/items")
    async with m.state.session_factory() as session:
        logs = (await session.scalars(select(RequestLog).order_by(RequestLog.id))).all()
    assert len(logs) == 3
    assert [row.status_code for row in logs] == [200, 200, 401]
    assert [row.cache_hit for row in logs] == [False, True, False]
    assert [row.correlation_id for row in logs] == [
        r.headers["x-correlation-id"] for r in (first, second, denied)
    ]
    assert logs[0].api_key_id == m.key["id"] and logs[2].api_key_id is None
    assert all(row.latency_ms >= 0 for row in logs)
    analytics = (await m.client.get("/portal/analytics", headers=m.developer["headers"])).json()
    assert analytics["request_count"] == 2 and analytics["quota_usage"][0]["used"] == 2


async def test_proxy_request_and_response_size_limits(managed):
    m = managed
    m.state.settings.proxy_max_request_bytes = 1024
    response = await m.client.post("/v1/billing/charge", headers=m.headers, content=b"x" * 1025)
    assert response.status_code == 413 and not m.upstreams.requests
    m.state.settings.proxy_max_response_bytes = 1024
    m.upstreams.handler = lambda request: httpx.Response(200, json={"large": "x" * 1025})
    assert (await m.client.get("/v1/catalog/items", headers=m.headers)).status_code == 502


async def test_result_cache_failure_keeps_pending_charge_reservation(managed, monkeypatch):
    from gateway.app.middleware import idempotency

    m = managed
    monkeypatch.setattr(
        idempotency, "finish", AsyncMock(side_effect=RedisConnectionError("lost connection"))
    )
    headers = {**m.headers, "Idempotency-Key": "save-failed"}
    first = await m.client.post(
        "/v1/billing/charge", headers=headers, json={"user_id": 1, "amount_inr": 5}
    )
    assert first.status_code == 201 and first.headers["x-idempotency-status"] == "PENDING"
    second = await m.client.post(
        "/v1/billing/charge", headers=headers, json={"user_id": 1, "amount_inr": 5}
    )
    assert second.status_code == 409 and len(m.upstreams.requests) == 1
    assert (
        json.loads(await m.state.redis.get(f"idem:{m.key['id']}:save-failed"))["state"] == "PENDING"
    )


async def test_actual_catalog_app_fields_are_masked(managed):
    from catalog.main import create_app

    m = managed
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app())) as upstream:
        m.state.http_client = upstream
        raw = await upstream.get("http://catalog/items/2")
        assert "supplier_secret" in raw.json() and "internal_cost_code" in raw.json()
        masked = await m.client.get("/v1/catalog/items/2", headers=m.headers)
        assert masked.status_code == 200 and masked.json()["unit_price"] == 799.5
        assert masked.json() == {
            key: value
            for key, value in raw.json().items()
            if key not in {"supplier_secret", "internal_cost_code"}
        }


async def test_total_upstream_deadline_is_enforced(managed):
    m = managed
    m.state.settings.proxy_timeout_seconds = 0.05

    async def stalls(request):
        await asyncio.Event().wait()

    m.upstreams.handler = stalls
    response = await m.client.get("/v1/catalog/items", headers=m.headers)
    assert response.status_code == 504


async def test_single_half_open_probe_under_concurrent_requests(managed):
    m = managed
    await m.state.redis.set("cb:/v1/catalog:state", "OPEN")
    entered, release = asyncio.Event(), asyncio.Event()

    async def probing(request):
        entered.set()
        await release.wait()
        return httpx.Response(200, json={"item_id": 1})

    m.upstreams.handler = probing
    first = asyncio.create_task(m.client.get("/v1/catalog/items", headers=m.headers))
    try:
        await asyncio.wait_for(entered.wait(), 5)
        second = await m.client.get("/v1/catalog/items", headers=m.headers)
        assert second.status_code == 503 and second.headers["x-circuit-state"] == "HALF_OPEN"
    finally:
        release.set()
        response = await first
    assert response.status_code == 200 and response.headers["x-circuit-state"] == "CLOSED"
    assert len(m.upstreams.requests) == 1


async def test_telemetry_failure_does_not_replace_response(managed, monkeypatch):
    from gateway.app.core import telemetry

    def invalid_log(**values):
        raise RuntimeError("Telemetry insert failed")

    monkeypatch.setattr(telemetry, "RequestLog", invalid_log)
    response = await managed.client.get("/v1/catalog/items", headers=managed.headers)
    assert response.status_code == 200


async def test_binary_response_and_head_are_forwarded_safely(managed):
    m = managed
    await m.client.patch(
        f"/admin/routes/{m.routes['catalog']}",
        headers=m.admin_headers,
        json={"transform_rules": {}, "cache_ttl_sec": 0},
    )
    m.upstreams.handler = lambda request: httpx.Response(
        200, content=b"\x00\xff", headers={"Content-Type": "application/octet-stream"}
    )
    response = await m.client.get("/v1/catalog/items", headers=m.headers)
    assert response.status_code == 200 and response.content == b"\x00\xff"
    head = await m.client.head("/v1/catalog/items", headers=m.headers)
    assert head.status_code == 200 and head.content == b""
    assert "content-length" not in head.headers


async def test_shared_http_client_never_reuses_upstream_session_cookies(managed):
    m = managed
    m.state.http_client.cookies.set(
        "session", "another-developer", domain="catalog.local", path="/"
    )
    m.upstreams.handler = lambda request: httpx.Response(
        200, headers={"Set-Cookie": "session=private; Path=/"}, json={"item_id": 1}
    )
    for _ in range(2):
        response = await m.client.get("/v1/catalog/items", headers=m.headers)
        assert response.status_code == 200
    assert len(m.upstreams.requests) == 2
    assert all("cookie" not in request.headers for request in m.upstreams.requests)


async def test_redirects_are_returned_without_following(managed):
    m = managed
    m.upstreams.handler = lambda request: httpx.Response(
        307, headers={"Location": "http://other.example/items"}
    )
    response = await m.client.get("/v1/catalog/items", headers=m.headers)
    assert (
        response.status_code == 307 and response.headers["location"] == "http://other.example/items"
    )
    assert len(m.upstreams.requests) == 1
