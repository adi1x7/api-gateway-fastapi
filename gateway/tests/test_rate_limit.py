"""Token bucket and rate limiting."""

from __future__ import annotations

import time

import pytest

from gateway.app.core.token_bucket import TokenBucket
from gateway.app.middleware.rate_limit_store import MemoryRateLimitBackend


def test_token_bucket_allows_within_capacity():
    b = TokenBucket(rate=10.0, capacity=2.0)
    assert b.consume(1.0) is True
    assert b.consume(1.0) is True
    assert b.consume(1.0) is False


def test_token_bucket_refills_over_time():
    b = TokenBucket(rate=100.0, capacity=1.0)
    assert b.consume(1.0) is True
    assert b.consume(1.0) is False
    time.sleep(0.02)
    assert b.consume(1.0) is True


@pytest.mark.asyncio
async def test_memory_backend_async():
    backend = MemoryRateLimitBackend(rate=100.0, capacity=5.0)
    assert await backend.allow("client-a", 1.0) is True
    assert await backend.allow("client-a", 1.0) is True


@pytest.mark.asyncio
async def test_memory_backend_isolated_per_key():
    backend = MemoryRateLimitBackend(rate=100.0, capacity=1.0)
    assert await backend.allow("a", 1.0) is True
    assert await backend.allow("a", 1.0) is False
    assert await backend.allow("b", 1.0) is True
