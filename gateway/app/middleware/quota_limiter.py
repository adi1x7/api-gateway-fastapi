"""One Lua transaction admits or rejects BOTH per-minute and monthly counters."""

from dataclasses import dataclass
from datetime import datetime, timezone

LIMIT_LUA = """
local now = tonumber(redis.call('TIME')[1])
if now >= tonumber(ARGV[3]) or now >= tonumber(ARGV[4]) then return {3, 0, 0} end
local minute = tonumber(redis.call('GET', KEYS[1]) or '0')
local month = tonumber(redis.call('GET', KEYS[2]) or '0')
local rate = tonumber(ARGV[1])
local quota = tonumber(ARGV[2])
if month >= quota then return {2, math.max(0, rate-minute), 0} end
if minute >= rate then return {1, 0, math.max(0, quota-month)} end
minute = redis.call('INCR', KEYS[1])
month = redis.call('INCR', KEYS[2])
redis.call('EXPIREAT', KEYS[1], ARGV[3])
redis.call('EXPIREAT', KEYS[2], ARGV[4])
return {0, rate-minute, quota-month}
"""


@dataclass(frozen=True)
class Budget:
    allowed: bool
    quota_exceeded: bool
    headers: dict[str, str]


def window_keys(key_id: int, now: datetime):
    epoch = int(now.timestamp())
    minute_end = (epoch // 60 + 1) * 60
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    month_end = (
        start.replace(year=start.year + 1, month=1)
        if start.month == 12
        else start.replace(month=start.month + 1)
    )
    return (
        [f"rl:{key_id}:{epoch // 60}", f"quota:{key_id}:{now:%Y-%m}"],
        minute_end,
        int(month_end.timestamp()),
    )


async def consume_budget(redis, key_id: int, rate: int, quota: int) -> Budget:
    while True:
        seconds, micros = await redis.time()
        now = datetime.fromtimestamp(int(seconds) + int(micros) / 1_000_000, timezone.utc)
        keys, minute_end, month_end = window_keys(key_id, now)
        code, rate_remaining, quota_remaining = await redis.eval(
            LIMIT_LUA, 2, *keys, rate, quota, minute_end, month_end
        )
        if code != 3:
            break  # A minute/month rollover during the round trip is retried without counting.
    headers = {
        "X-RateLimit-Limit": str(rate),
        "X-RateLimit-Remaining": str(rate_remaining),
        "X-RateLimit-Reset": str(minute_end),
        "X-Quota-Limit": str(quota),
        "X-Quota-Remaining": str(quota_remaining),
    }
    if code:
        headers["Retry-After"] = str(
            max(1, (month_end if code == 2 else minute_end) - int(seconds))
        )
    return Budget(code == 0, code == 2, headers)
