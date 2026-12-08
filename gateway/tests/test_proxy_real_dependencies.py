"""Real PostgreSQL/Redis pipeline; every test owns its schema and Redis namespace."""

import json
import os
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from redis.asyncio import Redis
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from gateway.app.core.security import hash_api_key
from gateway.app.middleware.rate_limit_store import MemoryRateLimitBackend
from gateway.app.models import RequestLog

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


class NamespacedRedis:
    """Only test-owned keys reach Redis; Lua still runs on the real server."""

    def __init__(self, client, prefix):
        self.client, self.prefix = client, prefix

    def __getattr__(self, name):
        return getattr(self.client, name)

    async def get(self, key):
        return await self.client.get(self.prefix + key)

    async def set(self, key, value, **kwargs):
        return await self.client.set(self.prefix + key, value, **kwargs)

    async def mget(self, keys):
        return await self.client.mget([self.prefix + key for key in keys])

    async def delete(self, *keys):
        return await self.client.delete(*(self.prefix + key for key in keys))

    async def incr(self, key):
        return await self.client.incr(self.prefix + key)

    async def ttl(self, key):
        return await self.client.ttl(self.prefix + key)

    async def eval(self, script, count, *args):
        return await self.client.eval(
            script, count, *(self.prefix + key for key in args[:count]), *args[count:]
        )


@pytest.fixture
async def real_gateway(monkeypatch):
    database_url, redis_url = os.getenv("TEST_DATABASE_URL"), os.getenv("TEST_REDIS_URL")
    if not database_url or not redis_url:
        pytest.skip("Set TEST_DATABASE_URL and TEST_REDIS_URL for real gateway integration tests")
    import gateway.app.main as main

    schema = "test_proxy_" + uuid4().hex
    setup = create_async_engine(database_url)
    async with setup.begin() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    redis = Redis.from_url(
        redis_url, decode_responses=True, socket_timeout=2, socket_connect_timeout=2
    )
    namespaced = NamespacedRedis(redis, schema + ":")

    def database(settings):
        engine = create_async_engine(
            database_url, connect_args={"server_settings": {"search_path": schema}}
        )
        return engine, async_sessionmaker(engine, expire_on_commit=False)

    monkeypatch.setattr(main, "create_database", database)
    monkeypatch.setattr(main, "create_redis", lambda settings: namespaced)
    app = main.create_app()
    try:
        async with app.router.lifespan_context(app):
            app.state.rate_limit_backend = MemoryRateLimitBackend(rate=10000, capacity=10000)
            try:
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://test"
                ) as client:
                    credentials = {
                        "email": "proxy@example.com",
                        "password": "proxy-integration-password",
                    }
                    assert (
                        await client.post("/portal/register", json=credentials)
                    ).status_code == 201
                    token = (await client.post("/portal/login", json=credentials)).json()[
                        "access_token"
                    ]
                    portal = {"Authorization": f"Bearer {token}"}
                    token = (
                        await client.post(
                            "/portal/login",
                            json={
                                "email": "admin@example.com",
                                "password": "admin-test-password",
                            },
                        )
                    ).json()["access_token"]
                    admin = {"Authorization": f"Bearer {token}"}
                    plans = (await client.get("/portal/plans", headers=portal)).json()
                    pro = next(plan["id"] for plan in plans if plan["name"] == "PRO")
                    key_response = await client.post(
                        "/portal/keys", headers=portal, json={"plan_id": pro}
                    )
                    assert key_response.status_code == 201
                    key = key_response.json()
                    yield SimpleNamespace(
                        client=client,
                        state=app.state,
                        portal=portal,
                        admin=admin,
                        key=key,
                        headers={"X-API-Key": key["api_key"]},
                    )
            finally:
                owned = [key async for key in redis.scan_iter(match=namespaced.prefix + "*")]
                if owned:
                    await redis.delete(*owned)
    finally:
        await redis.aclose()
        async with setup.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await setup.dispose()


async def register_route(gateway, service, target):
    rules = (
        {"rename_request_fields": {"user_id": "userId", "amount_inr": "amountInr"}}
        if service == "billing"
        else {"mask_response_fields": ["internal_cost_code", "supplier_secret"]}
    )
    response = await gateway.client.post(
        "/admin/routes",
        headers=gateway.admin,
        json={
            "prefix": f"/v1/{service}",
            "target_url": target,
            "cache_ttl_sec": 30 if service == "catalog" else 0,
            "transform_rules": rules,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def test_real_database_redis_proxy_pipeline(real_gateway):
    g = real_gateway
    assert (await g.client.get("/ready")).status_code == 200
    await register_route(g, "billing", "http://billing")
    await register_route(g, "catalog", "http://catalog")
    requests, offline = [], False

    def upstream(request):
        requests.append(request)
        if offline:
            raise httpx.ConnectError("Service is down", request=request)
        if request.url.host == "billing":
            assert json.loads(request.content) == {"userId": 7, "amountInr": 500}
            return httpx.Response(201, json={"transactionId": str(uuid4())})
        return httpx.Response(
            200, json=[{"item_id": 1, "internal_cost_code": "cost", "supplier_secret": "secret"}]
        )

    # The lifespan owns the original network client; this context owns the mock.
    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as downstream:
        g.state.http_client = downstream
        first = await g.client.get("/v1/catalog/items", headers=g.headers)
        second = await g.client.get("/v1/catalog/items", headers=g.headers)
        assert first.json() == second.json() == [{"item_id": 1}]
        assert second.headers["x-cache"] == "HIT" and len(requests) == 1
        headers = {**g.headers, "Idempotency-Key": "real-redis-charge"}
        first = await g.client.post(
            "/v1/billing/charge", headers=headers, json={"user_id": 7, "amount_inr": 500}
        )
        second = await g.client.post(
            "/v1/billing/charge", headers=headers, json={"user_id": 7, "amount_inr": 500}
        )
        assert first.status_code == second.status_code == 201 and first.content == second.content
        assert second.headers["x-idempotent-replay"] == "true" and len(requests) == 2

        offline = True
        for _ in range(5):
            assert (
                await g.client.get("/v1/catalog/items?uncached=1", headers=g.headers)
            ).status_code == 502
        response = await g.client.get("/v1/catalog/items?uncached=1", headers=g.headers)
        assert response.status_code == 503 and response.headers["x-circuit-state"] == "OPEN"
        assert len(requests) == 7
        await g.state.redis.delete("cb:/v1/catalog:cooldown")
        offline = False
        assert (
            await g.client.get("/v1/catalog/items?uncached=1", headers=g.headers)
        ).status_code == 200

        # Force a denied minute across either side of a clock boundary.
        free = (await g.client.post("/portal/keys", headers=g.portal, json={})).json()
        seconds, _ = await g.state.redis.time()
        for minute in (int(seconds) // 60, int(seconds) // 60 + 1):
            await g.state.redis.set(f"rl:{free['id']}:{minute}", 10, ex=120)
        denied = await g.client.get("/v1/catalog/items", headers={"X-API-Key": free["api_key"]})
        assert denied.status_code == 429 and denied.headers["x-ratelimit-remaining"] == "0"
        assert int(denied.headers["retry-after"]) > 0
        analytics = (await g.client.get("/portal/analytics", headers=g.portal)).json()
        assert (
            next(
                row["used"] for row in analytics["quota_usage"] if row["api_key_id"] == g.key["id"]
            )
            == 11
        )
        assert analytics["request_count"] == 12
        async with g.state.session_factory() as session:
            logs = (await session.scalars(select(RequestLog))).all()
            assert len(logs) == 12 and sum(row.cache_hit for row in logs) == 1

        cache_key = f"apikey:{hash_api_key(g.key['api_key'])}"
        stale = await g.state.redis.get(cache_key)
        assert (
            await g.client.delete(f"/portal/keys/{g.key['id']}", headers=g.portal)
        ).status_code == 204
        await g.state.redis.set(cache_key, stale, ex=60)
        assert (await g.client.get("/v1/catalog/items", headers=g.headers)).status_code == 401


@pytest.mark.downstream
@pytest.mark.skipif(
    not (os.getenv("TEST_BILLING_URL") and os.getenv("TEST_CATALOG_URL")),
    reason="Set TEST_BILLING_URL and TEST_CATALOG_URL to running demo services",
)
async def test_gateway_to_live_java_and_python(real_gateway):
    """Creates one demo invoice for a random user; retains it for manual inspection."""
    g = real_gateway
    await register_route(g, "billing", os.environ["TEST_BILLING_URL"])
    await register_route(g, "catalog", os.environ["TEST_CATALOG_URL"])
    user_id = uuid4().int % (2**62) + 1
    headers = {**g.headers, "Idempotency-Key": str(uuid4())}
    payload = {"user_id": user_id, "amount_inr": 500.25}
    charge = await g.client.post("/v1/billing/charge", headers=headers, json=payload)
    replay = await g.client.post("/v1/billing/charge", headers=headers, json=payload)
    assert charge.status_code == replay.status_code == 201, charge.text
    assert charge.content == replay.content and replay.headers["x-idempotent-replay"] == "true"
    invoices = await g.client.get(f"/v1/billing/invoices/{user_id}", headers=g.headers)
    assert invoices.status_code == 200
    assert len(invoices.json()) == 1
    assert invoices.json()[0]["transactionId"] == charge.json()["transactionId"]
    raw = await g.state.http_client.get(os.environ["TEST_CATALOG_URL"].rstrip("/") + "/items")
    assert raw.status_code == 200 and "supplier_secret" in raw.json()[0]
    masked = await g.client.get("/v1/catalog/items", headers=g.headers)
    cached = await g.client.get("/v1/catalog/items", headers=g.headers)
    assert masked.status_code == cached.status_code == 200
    assert cached.headers["x-cache"] == "HIT" and masked.json() == cached.json()
    assert len(masked.json()) == len(raw.json())
    assert all(
        "supplier_secret" not in item and "internal_cost_code" not in item for item in masked.json()
    )
