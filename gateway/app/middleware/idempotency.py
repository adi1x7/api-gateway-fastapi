"""24-hour reservations prevent simultaneous or uncertain write retries."""

import json
import re
from dataclasses import dataclass
from uuid import uuid4

from redis.asyncio import Redis

from gateway.app.core.proxy_errors import ProxyError

TTL_SECONDS = 86400

CLAIM_LUA = """
local previous = redis.call('GET', KEYS[1])
if previous then
  local record = cjson.decode(previous)
  if record.fingerprint ~= ARGV[1] then return {'CONFLICT', ''} end
  if record.state == 'DONE' then return {'DONE', previous} end
  return {'PENDING', ''}
end
redis.call('SET', KEYS[1], cjson.encode({state='PENDING', fingerprint=ARGV[1], owner=ARGV[2]}), 'EX', ARGV[3])
return {'NEW', ''}
"""

FINISH_LUA = """
local previous = redis.call('GET', KEYS[1])
if not previous or cjson.decode(previous).owner ~= ARGV[1] then return 0 end
redis.call('SET', KEYS[1], ARGV[2], 'EX', ARGV[3])
return 1
"""

RELEASE_LUA = """
local previous = redis.call('GET', KEYS[1])
if previous and cjson.decode(previous).owner == ARGV[1] then return redis.call('DEL', KEYS[1]) end
return 0
"""


@dataclass(frozen=True)
class Reservation:
    key: str
    owner: str
    fingerprint: str


async def claim(
    redis: Redis, key_id: int, header: str, fingerprint: str
) -> tuple[Reservation, dict | None]:
    if not re.fullmatch(r"[!-~]{1,128}", header):
        raise ProxyError(
            400,
            "invalid_idempotency_key",
            "Idempotency-Key must be 1–128 printable non-space ASCII characters",
        )
    reservation = Reservation(f"idem:{key_id}:{header}", str(uuid4()), fingerprint)
    state, cached = await redis.eval(
        CLAIM_LUA, 1, reservation.key, fingerprint, reservation.owner, TTL_SECONDS
    )
    if state == "CONFLICT":
        raise ProxyError(
            409, "idempotency_conflict", "This Idempotency-Key was used for a different request"
        )
    if state == "PENDING":
        raise ProxyError(
            409,
            "idempotency_pending",
            "The original request is pending or its outcome is uncertain",
            {"Retry-After": "1"},
        )
    return reservation, json.loads(cached)["response"] if state == "DONE" else None


async def finish(redis: Redis, reservation: Reservation, response: dict) -> int:
    record = {
        "state": "DONE",
        "owner": reservation.owner,
        "fingerprint": reservation.fingerprint,
        "response": response,
    }
    return await redis.eval(
        FINISH_LUA, 1, reservation.key, reservation.owner, json.dumps(record), TTL_SECONDS
    )


async def release(redis: Redis, reservation: Reservation) -> None:
    await redis.eval(RELEASE_LUA, 1, reservation.key, reservation.owner)
