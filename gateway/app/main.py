"""FastAPI API Gateway entrypoint."""

from __future__ import annotations

import asyncio
import logging
from contextlib import AsyncExitStack, asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from gateway.app.core.circuit import CircuitBreaker
from gateway.app.core.config import clear_settings_cache, get_settings
from gateway.app.core.database import create_database, initialize_database
from gateway.app.core.errors import (
    http_exception_handler,
    unhandled_exception_handler,
    validation_exception_handler,
)
from gateway.app.core.redis_client import create_redis
from gateway.app.middleware.auth_middleware import AuthenticationMiddleware
from gateway.app.middleware.logging_middleware import RequestContextMiddleware
from gateway.app.middleware.rate_limit import (
    RateLimitMiddleware,
    build_rate_limit_backend_from_app_state,
)
from gateway.app.routers.admin import router as admin_router
from gateway.app.routers.analytics import router as analytics_router
from gateway.app.routers.auth import router as auth_router
from gateway.app.routers.legacy_proxy import router as legacy_proxy_router
from gateway.app.routers.proxy import router as proxy_router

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
    app.state.settings = settings
    async with AsyncExitStack() as resources:
        app.state.engine, app.state.session_factory = create_database(settings)
        resources.push_async_callback(app.state.engine.dispose)
        app.state.circuit_breaker = CircuitBreaker()
        app.state.http_client = await resources.enter_async_context(
            httpx.AsyncClient(http2=False, follow_redirects=False, trust_env=False)
        )
        app.state.record_proxy_metrics = _record_proxy_metrics
        app.state.redis = create_redis(settings)
        resources.push_async_callback(app.state.redis.aclose)
        await app.state.redis.ping()
        await initialize_database(app.state.engine, settings)
        app.state.rate_limit_backend = build_rate_limit_backend_from_app_state(app.state)
        logger.info("Control plane ready: PostgreSQL and Redis connected")
        yield


def create_app() -> FastAPI:
    app = FastAPI(
        title="API Gateway & Developer Control Plane",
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

    @app.get("/ready", tags=["ops"])
    async def ready(request: Request):
        try:
            async with asyncio.timeout(2):
                await request.app.state.redis.ping()
                async with request.app.state.session_factory() as session:
                    await session.execute(text("SELECT 1"))
        except (RedisError, SQLAlchemyError, TimeoutError):
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return {"status": "ok"}

    @app.get("/metrics", tags=["ops"])
    async def metrics(request: Request) -> Response:
        s = get_settings()
        if not s.enable_prometheus:
            raise StarletteHTTPException(status_code=404, detail="Metrics disabled")
        data = generate_latest()
        return Response(content=data, media_type=CONTENT_TYPE_LATEST)

    # Register management routes before the existing catch-all proxy.
    app.include_router(auth_router)
    app.include_router(admin_router)
    app.include_router(analytics_router)
    app.include_router(proxy_router)
    app.include_router(legacy_proxy_router)

    return app


# Uvicorn entry: `uvicorn gateway.app.main:app`
app = create_app()
