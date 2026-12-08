"""Redis circuit state with one leased HALF_OPEN probe and fenced completions."""

from dataclasses import dataclass
from uuid import uuid4

from redis.asyncio import Redis

ACQUIRE_LUA = """
local state = redis.call('GET', KEYS[1]) or 'CLOSED'
local epoch = redis.call('GET', KEYS[5]) or '0'
if state == 'OPEN' then
  if redis.call('EXISTS', KEYS[3]) == 1 then return {0, 'OPEN', epoch} end
  state = 'HALF_OPEN'
  redis.call('SET', KEYS[1], state)
end
if state == 'HALF_OPEN' then
  if not redis.call('SET', KEYS[4], ARGV[1], 'NX', 'EX', ARGV[2]) then
    return {0, 'HALF_OPEN', epoch}
  end
end
return {1, state, epoch}
"""

COMPLETE_LUA = """
local state = redis.call('GET', KEYS[1]) or 'CLOSED'
local epoch = redis.call('GET', KEYS[5]) or '0'
if epoch ~= ARGV[2] then return state end
if ARGV[3] == 'HALF_OPEN' then
  if state ~= 'HALF_OPEN' or redis.call('GET', KEYS[4]) ~= ARGV[1] then return state end
  redis.call('DEL', KEYS[4])
elseif state ~= 'CLOSED' then return state end
if ARGV[4] == '1' then
  local failures = redis.call('INCR', KEYS[2])
  if state == 'HALF_OPEN' or failures >= 5 then
    redis.call('SET', KEYS[1], 'OPEN')
    redis.call('SET', KEYS[3], '1', 'EX', 30)
    redis.call('INCR', KEYS[5])
    return 'OPEN'
  end
else
  redis.call('DEL', KEYS[2], KEYS[3], KEYS[4])
  redis.call('SET', KEYS[1], 'CLOSED')
end
return redis.call('GET', KEYS[1]) or 'CLOSED'
"""


def circuit_keys(prefix: str) -> list[str]:
    return [f"cb:{prefix}:{part}" for part in ("state", "failures", "cooldown", "probe", "epoch")]


@dataclass(frozen=True)
class Permit:
    prefix: str
    allowed: bool
    state: str
    owner: str
    epoch: str


async def acquire(redis: Redis, prefix: str, lease_seconds: int) -> Permit:
    token = str(uuid4())
    allowed, state, epoch = await redis.eval(
        ACQUIRE_LUA, 5, *circuit_keys(prefix), token, lease_seconds
    )
    return Permit(prefix, bool(allowed), state, token, str(epoch))


async def complete(redis: Redis, permit: Permit, failed: bool) -> str:
    # The epoch and probe owner keep late responses from closing a newer circuit.
    return await redis.eval(
        COMPLETE_LUA,
        5,
        *circuit_keys(permit.prefix),
        permit.owner,
        permit.epoch,
        permit.state,
        int(failed),
    )
