"""ASGI middleware enforcing authentication on non-public routes."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import HTTPException, Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from gateway.app.core.config import get_settings
from gateway.app.core.errors import error_body
from gateway.app.middleware.auth import authenticate_request


class AuthenticationMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        if request.url.path == "/v1" or request.url.path.startswith("/v1/"):
            return await call_next(request)
        # These routes enforce portal JWTs through dependencies, never legacy keys.
        if request.url.path in {"/portal", "/admin"} or request.url.path.startswith(
            ("/portal/", "/admin/")
        ):
            return await call_next(request)
        settings = get_settings()
        if not settings.enable_legacy_proxy:
            return await call_next(request)
        try:
            authenticate_request(request, settings)
        except HTTPException as exc:
            rid = getattr(request.state, "request_id", None)
            payload = error_body(
                code=f"http_{exc.status_code}",
                message=str(exc.detail),
                request_id=rid,
            )
            return JSONResponse(status_code=exc.status_code, content=payload)
        return await call_next(request)
