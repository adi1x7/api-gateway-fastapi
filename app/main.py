"""FastAPI API Gateway entrypoint."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest
from starlette.exceptions import HTTPException as StarletteHTTPException

from core.circuit import CircuitBreaker
from core.config import clear_settings_cache, get_settings
from core.errors import (
    http_exception_handler,
    unhandled_exception_handler,
    validation_exception_handler,
)
from middleware.auth_middleware import AuthenticationMiddleware
from middleware.logging_middleware import RequestContextMiddleware
from middleware.rate_limit import RateLimitMiddleware, build_rate_limit_backend_from_app_state
from routes.proxy import router as proxy_router

logger = logging.getLogger("gateway")

PROXY_RESPONSES = Counter(
    "gateway_proxy_responses_total",
    "Total proxied responses by status class",
    labelnames=("status_class",),
)


def _configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )


def _record_proxy_metrics(status_code: int) -> None:
    cls = f"{status_code // 100}xx"
    PROXY_RESPONSES.labels(status_class=cls).inc()


@asynccontextmanager
async def lifespan(app: FastAPI):
    clear_settings_cache()
    settings = get_settings()
    _configure_logging(settings.log_level)

    app.state.circuit_breaker = CircuitBreaker()
    app.state.http_client = httpx.AsyncClient(http2=False, follow_redirects=False)
    app.state.record_proxy_metrics = _record_proxy_metrics

    app.state.redis = None
    if settings.redis_url:
        import redis.asyncio as aioredis

        app.state.redis = aioredis.from_url(
            settings.redis_url,
            encoding="utf-8",
            decode_responses=False,
        )
        await app.state.redis.ping()
        logger.info("Connected to Redis for distributed rate limiting")

    app.state.rate_limit_backend = build_rate_limit_backend_from_app_state(app.state)
    if app.state.redis:
        logger.info("Rate limiter: Redis token bucket")
    else:
        logger.info("Rate limiter: in-memory token bucket")

    yield

    await app.state.http_client.aclose()
    if app.state.redis is not None:
        await app.state.redis.aclose()
        app.state.redis = None


def create_app() -> FastAPI:
    app = FastAPI(
        title="REST API Gateway",
        version="1.0.0",
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
    )

    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)

    # Starlette runs last-added middleware first: outermost = RequestContext (request ID + access log)
    app.add_middleware(AuthenticationMiddleware)
    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(RequestContextMiddleware)

    @app.get("/health", tags=["ops"])
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/metrics", tags=["ops"])
    async def metrics(request: Request) -> Response:
        s = get_settings()
        if not s.enable_prometheus:
            raise StarletteHTTPException(status_code=404, detail="Metrics disabled")
        data = generate_latest()
        return Response(content=data, media_type=CONTENT_TYPE_LATEST)

    app.include_router(proxy_router)

    return app


# Uvicorn entry: `uvicorn app.main:app`
app = create_app()
