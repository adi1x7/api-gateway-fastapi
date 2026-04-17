"""ASGI middleware enforcing authentication on non-public routes."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import HTTPException, Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from core.config import get_settings
from core.errors import error_body
from middleware.auth import authenticate_request


class AuthenticationMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        settings = get_settings()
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
