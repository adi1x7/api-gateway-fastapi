"""Redis metadata lookup, PostgreSQL fallback and authoritative revocation checks."""

import re

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select

from gateway.app.core.proxy_errors import ProxyError
from gateway.app.core.security import hash_api_key
from gateway.app.models import ApiKey, ApiRoute, SubscriptionPlan
from gateway.app.schemas.control_plane import RouteOut

FILL_ROUTE_LUA = """
if (redis.call('GET', KEYS[2]) or '0') ~= ARGV[1] then return 0 end
redis.call('SET', KEYS[1], ARGV[2], 'EX', ARGV[3])
return 1
"""


class KeyMetadata(BaseModel):
    id: int = Field(gt=0)
    developer_id: int = Field(gt=0)
    plan_id: int = Field(gt=0)
    is_revoked: bool
    rate_limit_per_min: int = Field(gt=0)
    monthly_quota: int = Field(gt=0)


async def find_route(state, prefix: str) -> RouteOut:
    cache_key = f"route:{prefix}"
    version_key = f"meta-version:{cache_key}"
    cached, version = await state.redis.mget([cache_key, version_key])
    if cached:
        try:
            route = RouteOut.model_validate_json(cached)
            if route.prefix == prefix:
                return route
        except (ValidationError, ValueError):
            pass
    async with state.session_factory() as session:
        record = await session.scalar(select(ApiRoute).where(ApiRoute.prefix == prefix))
        if record is None:
            raise ProxyError(404, "route_not_found", "API service not found")
        route = RouteOut.model_validate(record)
    # A concurrent admin invalidation fences out a stale cache fill.
    await state.redis.eval(
        FILL_ROUTE_LUA,
        2,
        cache_key,
        version_key,
        version or "0",
        route.model_dump_json(),
        state.settings.route_cache_ttl_sec,
    )
    return route


async def authenticate_key(state, plaintext: str | None) -> KeyMetadata:
    if plaintext is None or not re.fullmatch(r"th_live_[0-9a-f]{32}", plaintext):
        raise ProxyError(401, "invalid_api_key", "A valid X-API-Key is required")
    digest = hash_api_key(plaintext)
    cache_key = f"apikey:{digest}"
    cached = await state.redis.get(cache_key)
    metadata = None
    if cached:
        try:
            metadata = KeyMetadata.model_validate_json(cached)
        except (ValidationError, ValueError):
            pass
    async with state.session_factory() as session:
        # Do not let Redis invalidation failures or cache-fill races undo a
        # PostgreSQL revocation. This indexed lookup also verifies cached ownership.
        identity = (
            await session.execute(
                select(
                    ApiKey.id,
                    ApiKey.developer_id,
                    ApiKey.plan_id,
                    ApiKey.is_revoked,
                ).where(ApiKey.key_hash == digest)
            )
        ).first()
        if identity is None or identity.is_revoked:
            raise ProxyError(401, "invalid_api_key", "API key is invalid or revoked")
        if (
            metadata
            and not metadata.is_revoked
            and (metadata.id, metadata.developer_id, metadata.plan_id)
            == (identity.id, identity.developer_id, identity.plan_id)
        ):
            return metadata
        plan = await session.get(SubscriptionPlan, identity.plan_id)
        if plan is None:
            raise ProxyError(401, "invalid_api_key", "API key has no subscription plan")
        metadata = KeyMetadata(
            id=identity.id,
            developer_id=identity.developer_id,
            plan_id=plan.id,
            is_revoked=False,
            rate_limit_per_min=plan.rate_limit_per_min,
            monthly_quota=plan.monthly_quota,
        )
    await state.redis.set(
        cache_key, metadata.model_dump_json(), ex=state.settings.api_key_cache_ttl_sec
    )
    return metadata
