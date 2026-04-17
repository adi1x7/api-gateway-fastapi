"""Rate limiting middleware (token bucket, per client IP)."""

from __future__ import annotations

import logging
from collections.abc import Callable

from fastapi import Request, Response, status
from starlette.middleware.base import BaseHTTPMiddleware

from core.config import get_settings
from core.errors import error_body
from middleware.auth import _is_public_path
from middleware.rate_limit_store import MemoryRateLimitBackend, RateLimitBackend, RedisRateLimitBackend

logger = logging.getLogger("gateway.rate_limit")


def _client_key(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client:
        return request.client.host
    return "unknown"


class RateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        settings = get_settings()
        backend: RateLimitBackend | None = getattr(request.app.state, "rate_limit_backend", None)
        if backend is None:
            backend = build_rate_limit_backend_from_app_state(request.app.state)
            request.app.state.rate_limit_backend = backend

        if _is_public_path(request.url.path, settings.public_path_set):
            return await call_next(request)

        key = _client_key(request)
        allowed = await backend.allow(key, 1.0)
        if not allowed:
            rid = getattr(request.state, "request_id", None)
            body = error_body(
                code="rate_limit_exceeded",
                message="Too many requests",
                request_id=rid,
            )
            return Response(
                content=__import__("json").dumps(body),
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                media_type="application/json",
                headers={"Retry-After": "1"},
            )

        return await call_next(request)


def build_rate_limit_backend_from_app_state(state) -> RateLimitBackend:
    """Use Redis from app.state if configured, else memory."""
    settings = get_settings()
    rps = settings.rate_limit_requests_per_second
    burst = settings.rate_limit_burst
    if settings.rate_limit_per_minute:
        rps = max(rps, settings.rate_limit_per_minute / 60.0)

    redis_client = getattr(state, "redis", None)
    if redis_client is not None:
        return RedisRateLimitBackend(redis_client, rate=rps, capacity=burst)
    return MemoryRateLimitBackend(rate=rps, capacity=burst)
