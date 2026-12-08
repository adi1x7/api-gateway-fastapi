"""Assign request IDs and emit structured access logs."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

from gateway.app.core.request_id import new_request_id

logger = logging.getLogger("gateway.access")


class RequestContextMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        request_id = request.headers.get("x-request-id") or new_request_id()
        request.state.request_id = request_id
        request.state.correlation_id = new_request_id()
        start = time.perf_counter()
        response: Response | None = None
        try:
            response = await call_next(request)
            return response
        finally:
            duration_ms = (time.perf_counter() - start) * 1000
            status_code = response.status_code if response else 500
            log_record = {
                "event": "http_request",
                "request_id": request_id,
                "correlation_id": request.state.correlation_id,
                "method": request.method,
                "path": request.url.path,
                "client_host": request.client.host if request.client else None,
                "status_code": status_code,
                "duration_ms": round(duration_ms, 3),
            }
            logger.info(json.dumps(log_record, default=str))
            if response is not None:
                response.headers["X-Request-ID"] = request_id
                response.headers["X-Correlation-ID"] = request.state.correlation_id
