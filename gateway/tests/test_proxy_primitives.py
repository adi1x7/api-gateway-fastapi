"""Pure transforms and the actual Lua programs, runnable without network sockets."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal

import fakeredis
import httpx
import pytest
from starlette.requests import Request

from gateway.app.core.proxy_errors import ProxyError
from gateway.app.core.proxy_http import (
    build_upstream_request,
    envelope,
    from_envelope,
    response_headers,
    target_url,
    upstream_headers,
)
from gateway.app.core.proxy_metadata import FILL_ROUTE_LUA
from gateway.app.middleware.circuit_breaker import ACQUIRE_LUA, COMPLETE_LUA, circuit_keys
from gateway.app.middleware.idempotency import CLAIM_LUA, FINISH_LUA, RELEASE_LUA, TTL_SECONDS
from gateway.app.middleware.payload_transformer import decode_json, mask_response, rename_request
from gateway.app.middleware.quota_limiter import LIMIT_LUA, window_keys


@pytest.fixture
def redis_sync():
    with fakeredis.FakeRedis(decode_responses=True) as client:
        yield client


def test_request_rename_preserves_decimal_precision():
    body = b'{"user_id":1,"amount_inr":999999999999.99}'
    renamed = rename_request(
        body, {"user_id": "userId", "amount_inr": "amountInr"}, "application/json"
    )
    assert decode_json(renamed) == {"userId": 1, "amountInr": Decimal("999999999999.99")}
    assert b'"amountInr":999999999999.99' in renamed


@pytest.mark.parametrize(
    "body",
    [
        b'{"user_id":1,"userId":2}',
        b'{"user_id":1,"user_id":2}',
        b"[]",
        b"{",
        b'{"amount":NaN}',
        b'{"user_id":1} {}',
    ],
)
def test_ambiguous_request_transform_is_rejected(body):
    with pytest.raises(ProxyError) as error:
        rename_request(body, {"user_id": "userId"}, "application/json")
    assert error.value.status == 400


def test_transform_requires_json_but_unconfigured_binary_passes_through():
    with pytest.raises(ProxyError) as error:
        rename_request(b"anything", {"a": "b"}, "text/plain")
    assert error.value.status == 415
    assert rename_request(b"\x00\xff", {}, "application/octet-stream") == b"\x00\xff"


def test_recursive_mask_covers_arrays_and_nested_objects():
    raw = b'{"supplier_secret":"a","items":[{"item_id":1,"unit_price":799.50,"internal_cost_code":"b","nested":{"supplier_secret":"c"}}]}'
    result = decode_json(
        mask_response(raw, ["supplier_secret", "internal_cost_code"], "application/json")
    )
    assert result == {"items": [{"item_id": 1, "unit_price": Decimal("799.50"), "nested": {}}]}


@pytest.mark.parametrize(
    "raw,content_type", [(b"{", "application/json"), (b"secret", "text/plain")]
)
def test_mask_failure_never_returns_unmasked_payload(raw, content_type):
    with pytest.raises(ProxyError) as error:
        mask_response(raw, ["supplier_secret"], content_type)
    assert error.value.status == 502


def test_request_credentials_and_hop_headers_are_stripped():
    result = upstream_headers(
        httpx.Headers(
            {
                "Authorization": "Bearer secret",
                "X-API-Key": "secret",
                "Cookie": "session=secret",
                "X-Tenant-ID": "spoofed",
                "X-Correlation-ID": "spoofed",
                "Connection": "x-hop",
                "X-Hop": "do-not-forward",
                "Host": "evil",
                "Content-Length": "999",
                "Accept-Language": "en",
                "X-Forwarded-For": "spoofed",
            }
        )
    )
    assert result == {"accept-language": "en"}


def test_response_envelope_preserves_binary_and_multiple_cookies():
    headers = response_headers(
        httpx.Headers(
            [
                ("Content-Length", "999"),
                ("Content-Encoding", "gzip"),
                ("ETag", "stale"),
                ("Set-Cookie", "a=1"),
                ("Set-Cookie", "b=2"),
                ("X-Correlation-ID", "spoofed"),
            ]
        ),
        transformed=True,
    )
    response = from_envelope(envelope(200, headers, b"\x00\xff"))
    assert response.body == b"\x00\xff"
    assert response.headers["content-length"] == "2"
    assert response.headers.getlist("set-cookie") == ["a=1", "b=2"]
    assert "etag" not in response.headers and "content-encoding" not in response.headers
    assert "x-correlation-id" not in response.headers


def test_head_does_not_invent_a_zero_representation_length():
    response = from_envelope(envelope(200, [["content-type", "application/json"]], b""), head=True)
    assert response.body == b"" and "content-length" not in response.headers


def test_explicit_upstream_request_has_only_forwarded_credentials_and_timeout():
    request = build_upstream_request(
        "POST", "http://billing/charge", {"content-type": "application/json"}, b"{}", 5
    )
    assert request.content == b"{}" and request.headers["content-length"] == "2"
    assert "cookie" not in request.headers and "authorization" not in request.headers
    assert request.extensions["timeout"] == {"connect": 5, "read": 5, "write": 5, "pool": 5}


def _request(raw_path, query=b""):
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": raw_path.decode(),
            "raw_path": raw_path,
            "query_string": query,
            "headers": [],
            "scheme": "http",
            "server": ("test", 80),
        }
    )


def test_proxy_url_preserves_query_and_upstream_base_path():
    url = target_url(
        _request(b"/v1/catalog/items/a%20b", b"q=one%20two&q=three"),
        "/v1/catalog",
        "http://catalog/internal",
    )
    assert str(url) == "http://catalog/internal/items/a%20b?q=one%20two&q=three"


@pytest.mark.parametrize(
    "path",
    [
        b"/v1/catalog/%2e%2e/admin",
        b"/v1/catalog/%252e%252e/admin",
        b"/v1/catalog/a%5cb",
        b"/v1/catalog/%00",
    ],
)
def test_upstream_path_traversal_is_rejected(path):
    with pytest.raises(ProxyError):
        target_url(_request(path), "/v1/catalog", "http://catalog")


def test_utc_month_rollover_keys():
    keys, minute, month = window_keys(7, datetime(2026, 12, 31, 23, 59, 59, tzinfo=timezone.utc))
    assert keys[1] == "quota:7:2026-12"
    assert minute == month == int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp())


def _budget_args(redis, key_id=1, rate=10, quota=500):
    seconds, _ = redis.time()
    keys, minute, month = window_keys(key_id, datetime.fromtimestamp(seconds, timezone.utc))
    return [*keys, rate, quota, int(seconds) + 60, month]


def test_atomic_budget_denials_do_not_increment_either_counter(redis_sync):
    args = _budget_args(redis_sync, rate=2)
    assert redis_sync.eval(LIMIT_LUA, 2, *args) == [0, 1, 499]
    assert redis_sync.eval(LIMIT_LUA, 2, *args) == [0, 0, 498]
    assert redis_sync.eval(LIMIT_LUA, 2, *args) == [1, 0, 498]
    assert redis_sync.mget(args[:2]) == ["2", "2"]
    assert 0 < redis_sync.ttl(args[0]) <= 60
    assert redis_sync.ttl(args[1]) > 0


def test_monthly_quota_is_independent_of_minute_limit(redis_sync):
    args = _budget_args(redis_sync, rate=100, quota=1)
    assert redis_sync.eval(LIMIT_LUA, 2, *args) == [0, 99, 0]
    assert redis_sync.eval(LIMIT_LUA, 2, *args) == [2, 99, 0]
    assert redis_sync.mget(args[:2]) == ["1", "1"]
    assert redis_sync.eval(LIMIT_LUA, 2, *_budget_args(redis_sync, key_id=2, quota=1))[0] == 0


def test_concurrent_budget_only_admits_the_configured_number(redis_sync):
    args = _budget_args(redis_sync, rate=10)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: redis_sync.eval(LIMIT_LUA, 2, *args), range(40)))
    assert sum(result[0] == 0 for result in results) == 10
    assert redis_sync.mget(args[:2]) == ["10", "10"]


def test_clock_rollover_retries_without_charging(redis_sync):
    args = _budget_args(redis_sync)
    args[-2] = int(redis_sync.time()[0]) - 1
    assert redis_sync.eval(LIMIT_LUA, 2, *args) == [3, 0, 0]
    assert redis_sync.mget(args[:2]) == [None, None]


def _acquire(redis, owner="owner", prefix="/v1/billing"):
    return redis.eval(ACQUIRE_LUA, 5, *circuit_keys(prefix), owner, 35)


def _complete(redis, permit, failed, owner="owner", prefix="/v1/billing"):
    return redis.eval(
        COMPLETE_LUA, 5, *circuit_keys(prefix), owner, permit[2], permit[1], int(failed)
    )


def _trip(redis):
    for _ in range(5):
        _complete(redis, _acquire(redis), True)


def test_circuit_trips_at_five_and_isolated_per_route(redis_sync):
    for _ in range(4):
        assert _complete(redis_sync, _acquire(redis_sync), True) == "CLOSED"
    assert _complete(redis_sync, _acquire(redis_sync), True) == "OPEN"
    assert _acquire(redis_sync)[:2] == [0, "OPEN"]
    assert 0 < redis_sync.ttl("cb:/v1/billing:cooldown") <= 30
    assert _acquire(redis_sync, prefix="/v1/catalog")[:2] == [1, "CLOSED"]


def test_success_breaks_consecutive_failure_streak(redis_sync):
    for _ in range(4):
        _complete(redis_sync, _acquire(redis_sync), True)
    _complete(redis_sync, _acquire(redis_sync), False)
    assert _complete(redis_sync, _acquire(redis_sync), True) == "CLOSED"
    assert redis_sync.get("cb:/v1/billing:failures") == "1"


def test_half_open_admits_one_probe_and_success_resets(redis_sync):
    _trip(redis_sync)
    redis_sync.delete("cb:/v1/billing:cooldown")  # Simulate cooldown expiry, no sleeps.
    permit = _acquire(redis_sync)
    assert permit[:2] == [1, "HALF_OPEN"]
    assert _acquire(redis_sync, owner="other")[:2] == [0, "HALF_OPEN"]
    assert _complete(redis_sync, permit, False) == "CLOSED"
    assert redis_sync.get("cb:/v1/billing:failures") is None


def test_half_open_failure_reopens_and_stale_closed_response_cannot_reset(redis_sync):
    stale = _acquire(redis_sync, owner="stale")
    _trip(redis_sync)
    assert _complete(redis_sync, stale, False, owner="stale") == "OPEN"
    redis_sync.delete("cb:/v1/billing:cooldown")
    assert _complete(redis_sync, _acquire(redis_sync), True) == "OPEN"


def test_expired_probe_cannot_complete_new_probe(redis_sync):
    _trip(redis_sync)
    redis_sync.delete("cb:/v1/billing:cooldown")
    old_probe = _acquire(redis_sync)
    redis_sync.delete("cb:/v1/billing:probe")
    fresh_probe = _acquire(redis_sync, owner="fresh")
    assert _complete(redis_sync, old_probe, False) == "HALF_OPEN"
    assert _complete(redis_sync, fresh_probe, False, owner="fresh") == "CLOSED"


def test_idempotency_claim_is_atomic_and_detects_conflict(redis_sync):
    def claim(owner):
        return redis_sync.eval(
            CLAIM_LUA, 1, "idem:1:charge", "fingerprint", str(owner), TTL_SECONDS
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(claim, range(16)))
    assert sum(result[0] == "NEW" for result in results) == 1
    assert sum(result[0] == "PENDING" for result in results) == 15
    assert (
        redis_sync.eval(CLAIM_LUA, 1, "idem:1:charge", "different", "owner", TTL_SECONDS)[0]
        == "CONFLICT"
    )
    assert 86390 <= redis_sync.ttl("idem:1:charge") <= TTL_SECONDS


def test_idempotency_replays_binary_response_and_only_owner_can_mutate(redis_sync):
    key = "idem:1:charge"
    redis_sync.eval(CLAIM_LUA, 1, key, "fingerprint", "owner", TTL_SECONDS)
    value = {
        "state": "DONE",
        "owner": "owner",
        "fingerprint": "fingerprint",
        "response": envelope(201, [], b"\xff\x00"),
    }
    assert redis_sync.eval(RELEASE_LUA, 1, key, "other") == 0
    assert redis_sync.eval(FINISH_LUA, 1, key, "other", json.dumps(value), TTL_SECONDS) == 0
    assert redis_sync.eval(FINISH_LUA, 1, key, "owner", json.dumps(value), TTL_SECONDS) == 1
    result = redis_sync.eval(CLAIM_LUA, 1, key, "fingerprint", "retry", TTL_SECONDS)
    assert result[0] == "DONE"
    assert from_envelope(json.loads(result[1])["response"]).body == b"\xff\x00"
    assert redis_sync.eval(RELEASE_LUA, 1, key, "owner") == 1


def test_route_generation_blocks_fill_after_admin_invalidation(redis_sync):
    cache_key, version_key = "route:/v1/catalog", "meta-version:route:/v1/catalog"
    redis_sync.set(version_key, 1)
    assert redis_sync.eval(FILL_ROUTE_LUA, 2, cache_key, version_key, "0", "stale", 60) == 0
    assert redis_sync.get(cache_key) is None
    assert redis_sync.eval(FILL_ROUTE_LUA, 2, cache_key, version_key, "1", "fresh", 60) == 1
