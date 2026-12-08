"""Pluggable rate limit backends: in-memory token bucket or Redis."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

from gateway.app.core.token_bucket import TokenBucket

if TYPE_CHECKING:
    import redis.asyncio as aioredis


TOKEN_BUCKET_LUA = """
local tokens = redis.call('HGET', KEYS[1], 'tokens')
local ts = redis.call('HGET', KEYS[1], 'ts')
local rate = tonumber(ARGV[1])
local capacity = tonumber(ARGV[2])
local now = tonumber(ARGV[3])
local requested = tonumber(ARGV[4])
if tokens == false or ts == false then
  tokens = capacity
  ts = now
else
  tokens = tonumber(tokens)
  ts = tonumber(ts)
end
local elapsed = now - ts
if elapsed < 0 then elapsed = 0 end
tokens = math.min(capacity, tokens + elapsed * rate)
if tokens < requested then
  redis.call('HSET', KEYS[1], 'tokens', tokens, 'ts', now)
  local ttl = math.ceil(capacity / rate) + 2
  redis.call('EXPIRE', KEYS[1], ttl)
  return 0
end
tokens = tokens - requested
redis.call('HSET', KEYS[1], 'tokens', tokens, 'ts', now)
local ttl = math.ceil(capacity / rate) + 2
redis.call('EXPIRE', KEYS[1], ttl)
return 1
"""


class RateLimitBackend(ABC):
    @abstractmethod
    async def allow(self, key: str, tokens: float = 1.0) -> bool:
        raise NotImplementedError


class MemoryRateLimitBackend(RateLimitBackend):
    def __init__(self, rate: float, capacity: float) -> None:
        self._rate = rate
        self._capacity = capacity
        self._buckets: dict[str, TokenBucket] = {}

    def _bucket(self, key: str) -> TokenBucket:
        if key not in self._buckets:
            self._buckets[key] = TokenBucket(rate=self._rate, capacity=self._capacity)
        return self._buckets[key]

    async def allow(self, key: str, tokens: float = 1.0) -> bool:
        return self._bucket(key).consume(tokens)


class RedisRateLimitBackend(RateLimitBackend):
    def __init__(self, client: aioredis.Redis, rate: float, capacity: float) -> None:
        self._client = client
        self._rate = rate
        self._capacity = capacity
        self._script = client.register_script(TOKEN_BUCKET_LUA)

    async def allow(self, key: str, tokens: float = 1.0) -> bool:
        redis_key = f"gw:rl:{key}"
        now = time.time()
        result = await self._script(
            keys=[redis_key], args=[self._rate, self._capacity, now, tokens]
        )
        return bool(result)
