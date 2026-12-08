"""Shared async Redis client and control-plane cache operations."""

import json
import logging

from fastapi import HTTPException, Request
from redis.asyncio import Redis
from redis.exceptions import RedisError

from gateway.app.core.config import Settings
from gateway.app.models import ApiKey, SubscriptionPlan

logger = logging.getLogger("gateway.cache")


def create_redis(settings: Settings) -> Redis:
    return Redis.from_url(
        settings.redis_url,
        decode_responses=True,
        socket_connect_timeout=2,
        socket_timeout=2,
    )


def get_redis(request: Request) -> Redis:
    return request.app.state.redis


async def cache_api_key(redis: Redis, key: ApiKey, plan: SubscriptionPlan, ttl: int) -> None:
    metadata = {
        "id": key.id,
        "developer_id": key.developer_id,
        "plan_id": plan.id,
        "is_revoked": key.is_revoked,
        "rate_limit_per_min": plan.rate_limit_per_min,
        "monthly_quota": plan.monthly_quota,
    }
    try:
        await redis.set(f"apikey:{key.key_hash}", json.dumps(metadata), ex=ttl)
    except RedisError:
        # The database commit succeeded. Return the only plaintext copy; a later
        # lookup can repopulate Redis instead of stranding a newly issued key.
        logger.warning("API-key metadata cache unavailable; database fallback required")


async def invalidate_cache(redis: Redis, *keys: str, saved: bool = True) -> None:
    try:
        for key in set(keys):
            if key.startswith("route:"):
                await redis.incr(f"meta-version:{key}")
        await redis.delete(*keys)
    except RedisError:
        logger.warning("Control-plane cache invalidation failed")
        raise HTTPException(
            status_code=503,
            detail=(
                "Change saved, but cache invalidation failed. Retry the operation."
                if saved
                else "Cache unavailable; change was not saved. Retry the operation."
            ),
            headers={"Retry-After": "1"},
        ) from None
