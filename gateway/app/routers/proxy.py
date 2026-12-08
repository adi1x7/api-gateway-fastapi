"""Managed /v1 proxy: metadata, authentication, budgets, integration and telemetry."""

import asyncio
import hashlib
import json
import logging
import math
import time
from dataclasses import dataclass, field

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from gateway.app.core.errors import error_body
from gateway.app.core.proxy_errors import ProxyError
from gateway.app.core.proxy_http import (
    can_cache,
    envelope,
    fingerprint,
    from_envelope,
    response_headers,
    target_url,
    upstream_headers,
    upstream_response,
)
from gateway.app.core.proxy_metadata import authenticate_key, find_route
from gateway.app.core.telemetry import record_request
from gateway.app.middleware import circuit_breaker, idempotency
from gateway.app.middleware.payload_transformer import mask_response, rename_request
from gateway.app.middleware.quota_limiter import consume_budget

logger = logging.getLogger("gateway.proxy")
router = APIRouter(dependencies=[Depends(APIKeyHeader(name="X-API-Key", auto_error=False))])
METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"]


@dataclass
class Pipeline:
    request: Request
    route_id: int | None = None
    key_id: int | None = None
    cache_hit: bool = False
    headers: dict[str, str] = field(default_factory=dict)
    reservation: idempotency.Reservation | None = None
    forwarded: bool = False
    completed: bool = False

    @property
    def state(self):
        return self.request.app.state

    async def persist_idempotency(self, value: dict) -> None:
        if self.reservation is None:
            return
        try:
            saved = await idempotency.finish(self.state.redis, self.reservation, value)
            self.headers["X-Idempotency-Status"] = "DONE" if saved else "PENDING"
        except RedisError:
            # Never erase a reservation after a write may have reached upstream.
            logger.warning("Idempotency result unavailable; reservation retained")
            self.headers["X-Idempotency-Status"] = "PENDING"
        self.completed = True

    async def read_body(self) -> bytes:
        chunks = []
        size = 0
        try:
            async with asyncio.timeout(self.state.settings.proxy_timeout_seconds):
                async for chunk in self.request.stream():
                    size += len(chunk)
                    if size > self.state.settings.proxy_max_request_bytes:
                        raise ProxyError(
                            413, "payload_too_large", "Request exceeds the gateway body limit"
                        )
                    chunks.append(chunk)
        except TimeoutError as error:
            raise ProxyError(408, "request_timeout", "Request body timed out") from error
        return b"".join(chunks)

    async def dispatch(self, service: str) -> Response:
        request, state = self.request, self.state
        route = await find_route(state, f"/v1/{service}")
        self.route_id = route.id
        if not route.is_active:
            raise ProxyError(503, "route_inactive", "API service is inactive")
        key = await authenticate_key(state, request.headers.get("x-api-key"))
        self.key_id = key.id
        budget = await consume_budget(
            state.redis, key.id, key.rate_limit_per_min, key.monthly_quota
        )
        self.headers.update(budget.headers)
        if not budget.allowed:
            raise ProxyError(
                429,
                "monthly_quota_exceeded" if budget.quota_exceeded else "rate_limit_exceeded",
                "Monthly quota exceeded"
                if budget.quota_exceeded
                else "Per-minute rate limit exceeded",
            )

        target = target_url(request, route.prefix, route.target_url)
        raw_body = await self.read_body()
        forwarded_headers = upstream_headers(request.headers)
        body = rename_request(
            raw_body,
            route.transform_rules.rename_request_fields,
            request.headers.get("content-type", ""),
            request.headers.get("content-encoding", "identity"),
        )
        if len(body) > state.settings.proxy_max_request_bytes:
            raise ProxyError(
                413, "payload_too_large", "Transformed request exceeds the gateway body limit"
            )
        if body != raw_body:
            forwarded_headers["content-type"] = "application/json"
            forwarded_headers.pop("content-encoding", None)

        request_hash = fingerprint(
            route.id,
            request.method,
            request.scope.get("raw_path", b"").decode("latin-1"),
            request.scope.get("query_string", b"").decode("latin-1"),
            hashlib.sha256(raw_body).hexdigest(),
            forwarded_headers,
        )
        idem_header = request.headers.get("idempotency-key")
        if request.method in {"POST", "PUT"} and idem_header is not None:
            reservation, previous = await idempotency.claim(
                state.redis, key.id, idem_header, request_hash
            )
            if previous is not None:
                self.headers["X-Idempotent-Replay"] = "true"
                self.headers["X-Idempotency-Status"] = "DONE"
                return from_envelope(previous)
            self.reservation = reservation

        cache_key = f"cache:{key.id}:{fingerprint(route.model_dump(mode='json'), str(target), forwarded_headers)}"
        cache_allowed = route.cache_ttl_sec > 0 and can_cache(
            request, 200, httpx.Headers(), raw_body
        )
        if cache_allowed:
            stored = await state.redis.get(cache_key)
            if stored:
                try:
                    response = from_envelope(json.loads(stored))
                except (ValueError, KeyError, TypeError):
                    await state.redis.delete(cache_key)
                else:
                    self.cache_hit = True
                    return response

        permit = await circuit_breaker.acquire(
            state.redis, route.prefix, math.ceil(state.settings.proxy_timeout_seconds) + 5
        )
        self.headers["X-Circuit-State"] = permit.state
        if not permit.allowed:
            remaining = await state.redis.ttl(f"cb:{route.prefix}:cooldown")
            raise ProxyError(
                503,
                "circuit_open",
                "Upstream circuit is unavailable",
                {"Retry-After": str(max(1, remaining)), "X-Circuit-State": permit.state},
            )
        forwarded_headers["x-correlation-id"] = request.state.correlation_id
        forwarded_headers["x-tenant-id"] = str(key.developer_id)
        forwarded_headers["accept-encoding"] = "identity"
        failed = True
        self.forwarded = True
        try:
            async with asyncio.timeout(state.settings.proxy_timeout_seconds):
                async with upstream_response(
                    state.http_client,
                    request.method,
                    target,
                    forwarded_headers,
                    body,
                    state.settings.proxy_timeout_seconds,
                ) as upstream:
                    chunks = []
                    size = 0
                    async for chunk in upstream.aiter_bytes(chunk_size=65536):
                        size += len(chunk)
                        if size > state.settings.proxy_max_response_bytes:
                            raise ProxyError(
                                502,
                                "upstream_payload_too_large",
                                "Upstream response exceeds the gateway body limit",
                            )
                        chunks.append(chunk)
                    response_body = mask_response(
                        b"".join(chunks),
                        route.transform_rules.mask_response_fields,
                        upstream.headers.get("content-type", ""),
                    )
                    if len(response_body) > state.settings.proxy_max_response_bytes:
                        raise ProxyError(
                            502,
                            "upstream_payload_too_large",
                            "Transformed response exceeds the gateway body limit",
                        )
                    headers = response_headers(
                        upstream.headers, bool(route.transform_rules.mask_response_fields)
                    )
                    value = envelope(upstream.status_code, headers, response_body)
                    failed = upstream.status_code >= 500
                    cacheable = cache_allowed and can_cache(
                        request, upstream.status_code, upstream.headers, raw_body
                    )
        except (TimeoutError, httpx.TimeoutException) as error:
            raise ProxyError(504, "upstream_timeout", "Upstream request timed out") from error
        except httpx.HTTPError as error:
            raise ProxyError(
                502, "upstream_unavailable", "Unable to read the upstream response"
            ) from error
        finally:
            try:
                self.headers["X-Circuit-State"] = await circuit_breaker.complete(
                    state.redis, permit, failed
                )
            except RedisError:
                logger.warning("Circuit outcome could not be recorded")
                self.headers["X-Circuit-State"] = "UNKNOWN"

        await self.persist_idempotency(value)
        if cacheable:
            try:
                await state.redis.set(cache_key, json.dumps(value), ex=route.cache_ttl_sec)
            except RedisError:
                logger.warning("Response cache unavailable")
        return from_envelope(value, head=request.method == "HEAD")


async def run_proxy(service: str, request: Request, background_tasks: BackgroundTasks) -> Response:
    started = time.perf_counter()
    pipeline = Pipeline(request)
    try:
        response = await pipeline.dispatch(service)
    except ProxyError as error:
        pipeline.headers.update(error.headers)
        response = JSONResponse(
            error_body(
                code=error.code, message=str(error), request_id=request.state.correlation_id
            ),
            status_code=error.status,
        )
    except (RedisError, SQLAlchemyError):
        logger.warning("Gateway control dependency unavailable")
        response = JSONResponse(
            error_body(
                code="gateway_unavailable",
                message="Gateway dependency unavailable",
                request_id=request.state.correlation_id,
            ),
            status_code=503,
            headers={"Retry-After": "1"},
        )
    except Exception:
        logger.exception("Unexpected managed proxy failure")
        response = JSONResponse(
            error_body(
                code="internal_error",
                message="An unexpected error occurred",
                request_id=request.state.correlation_id,
            ),
            status_code=500,
        )
    finally:
        if pipeline.reservation and not pipeline.forwarded:
            try:
                await idempotency.release(request.app.state.redis, pipeline.reservation)
            except RedisError:
                logger.warning("Unused idempotency reservation could not be released")
    # Cache even uncertain timeout/connection outcomes after forwarding. Retrying
    # the same write must never silently execute it again during the 24h window.
    if pipeline.reservation and pipeline.forwarded and not pipeline.completed:
        value = envelope(
            response.status_code,
            [
                [k.decode("latin-1"), v.decode("latin-1")]
                for k, v in response.raw_headers
                if k.lower() != b"content-length"
            ],
            response.body,
        )
        await pipeline.persist_idempotency(value)
    response.headers.update(pipeline.headers)
    if request.method == "GET":
        response.headers["X-Cache"] = "HIT" if pipeline.cache_hit else "MISS"
    metrics = getattr(request.app.state, "record_proxy_metrics", None)
    if metrics:
        metrics(response.status_code)
    background_tasks.add_task(
        record_request,
        request.app.state.session_factory,
        {
            "correlation_id": request.state.correlation_id,
            "api_key_id": pipeline.key_id,
            "route_id": pipeline.route_id,
            "method": request.method[:16],
            "path": request.url.path[:2048],
            "status_code": response.status_code,
            "latency_ms": round((time.perf_counter() - started) * 1000, 3),
            "cache_hit": pipeline.cache_hit,
        },
    )
    response.background = background_tasks
    return response


async def proxy(
    service: str, path: str, request: Request, background_tasks: BackgroundTasks
) -> Response:
    return await run_proxy(service, request, background_tasks)


async def proxy_root(service: str, request: Request, background_tasks: BackgroundTasks) -> Response:
    return await run_proxy(service, request, background_tasks)


for method in METHODS:
    router.add_api_route(
        "/v1/{service}/{path:path}", proxy, methods=[method], name=f"proxy_{method.lower()}"
    )
    router.add_api_route(
        "/v1/{service}", proxy_root, methods=[method], name=f"proxy_root_{method.lower()}"
    )
