"""Reverse proxy to configured upstream services."""

from __future__ import annotations

import logging

import httpx
from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse, StreamingResponse

from gateway.app.core.config import get_settings
from gateway.app.core.errors import error_body
from gateway.app.core.routing import resolve_backend, strip_prefix

logger = logging.getLogger("gateway.proxy")

router = APIRouter(include_in_schema=False)

HOP_BY_HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
}


def _filter_headers(headers) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in headers.items():
        lk = key.lower()
        if lk in HOP_BY_HOP_HEADERS or lk == "host":
            continue
        out[key] = value
    return out


@router.api_route(
    "/{full_path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"]
)
async def proxy(full_path: str, request: Request) -> Response:
    if request.url.path in {"/portal", "/admin"} or request.url.path.startswith(
        ("/portal/", "/admin/")
    ):
        raise HTTPException(status_code=404, detail="Control-plane endpoint not found")
    settings = get_settings()
    if (
        not settings.enable_legacy_proxy
        or request.url.path == "/v1"
        or request.url.path.startswith("/v1/")
    ):
        raise HTTPException(status_code=404, detail="Endpoint not found")
    routes = settings.parsed_service_routes()
    path = request.url.path
    if not path.startswith("/"):
        path = f"/{path}"

    backend_base, matched_prefix = resolve_backend(path, routes, settings.default_backend_url)
    upstream_path = strip_prefix(path, matched_prefix)
    query = str(request.url.query) if request.url.query else ""
    target_url = f"{backend_base}{upstream_path}"
    if query:
        target_url = f"{target_url}?{query}"

    breaker = getattr(request.app.state, "circuit_breaker", None)
    if breaker is not None and not breaker.allow():
        rid = getattr(request.state, "request_id", None)
        payload = error_body(
            code="upstream_unavailable",
            message="Upstream circuit breaker is open",
            request_id=rid,
        )
        return JSONResponse(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, content=payload)

    client: httpx.AsyncClient = request.app.state.http_client
    body = await request.body()
    headers = _filter_headers(request.headers)

    rid = getattr(request.state, "request_id", None)
    if rid:
        headers["X-Request-ID"] = rid

    try:
        upstream = await client.request(
            request.method,
            target_url,
            headers=headers,
            content=body,
            timeout=settings.proxy_timeout_seconds,
        )
    except httpx.TimeoutException:
        if breaker:
            breaker.record_failure()
        payload = error_body(
            code="upstream_timeout",
            message="Upstream request timed out",
            request_id=rid,
        )
        return JSONResponse(status_code=status.HTTP_504_GATEWAY_TIMEOUT, content=payload)
    except httpx.RequestError as exc:
        if breaker:
            breaker.record_failure()
        logger.warning("Upstream request error: %s", exc)
        payload = error_body(
            code="upstream_error",
            message="Failed to reach upstream service",
            request_id=rid,
        )
        return JSONResponse(status_code=status.HTTP_502_BAD_GATEWAY, content=payload)

    if breaker and upstream.is_success:
        breaker.record_success()

    resp_headers = {
        k: v for k, v in upstream.headers.multi_items() if k.lower() not in HOP_BY_HOP_HEADERS
    }

    metrics = getattr(request.app.state, "record_proxy_metrics", None)
    if metrics:
        metrics(upstream.status_code)

    if upstream.headers.get("content-type", "").startswith("text/event-stream"):
        return StreamingResponse(
            upstream.aiter_bytes(),
            status_code=upstream.status_code,
            headers=resp_headers,
        )

    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        headers=resp_headers,
        media_type=upstream.headers.get("content-type"),
    )
