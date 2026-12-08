"""Forwarding boundaries and binary-safe Redis response envelopes."""

import base64
import hashlib
import json
from contextlib import asynccontextmanager
from urllib.parse import unquote

import httpx
from fastapi import Response

from gateway.app.core.proxy_errors import ProxyError

HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "trailers",
    "transfer-encoding",
    "upgrade",
}
PRIVATE_HEADERS = {
    "authorization",
    "cookie",
    "x-api-key",
    "x-tenant-id",
    "x-correlation-id",
    "x-request-id",
    "forwarded",
    "x-forwarded-for",
    "x-forwarded-host",
    "x-forwarded-proto",
    "x-real-ip",
}
GATEWAY_RESPONSE_HEADERS = {
    "x-correlation-id",
    "x-request-id",
    "x-cache",
    "x-circuit-state",
    "x-idempotent-replay",
    "x-idempotency-status",
    "x-tenant-id",
}


def build_upstream_request(method, url, headers, body, timeout):
    # A gateway shares connections, never an upstream login session. An explicit
    # Request avoids merging the client's cookie jar, default auth or query params.
    return httpx.Request(
        method,
        url,
        headers=headers,
        content=body,
        extensions={"timeout": httpx.Timeout(timeout).as_dict()},
    )


@asynccontextmanager
async def upstream_response(client, method, url, headers, body, timeout):
    request = build_upstream_request(method, url, headers, body, timeout)
    response = await client.send(request, stream=True, auth=None, follow_redirects=False)
    try:
        yield response
    finally:
        await response.aclose()


def upstream_headers(headers) -> dict[str, str]:
    nominated = {name.strip().lower() for name in headers.get("connection", "").split(",")}
    blocked = (
        HOP_HEADERS
        | PRIVATE_HEADERS
        | nominated
        | {"host", "content-length", "accept-encoding", "idempotency-key"}
    )
    return {name.lower(): value for name, value in headers.items() if name.lower() not in blocked}


def response_headers(headers, transformed: bool = False) -> list[list[str]]:
    nominated = {name.strip().lower() for name in headers.get("connection", "").split(",")}
    blocked = (
        HOP_HEADERS | GATEWAY_RESPONSE_HEADERS | nominated | {"content-length", "content-encoding"}
    )
    if transformed:
        blocked |= {"etag", "content-md5", "digest", "last-modified"}
    return [
        [name, value]
        for name, value in headers.multi_items()
        if name.lower() not in blocked and not name.lower().startswith(("x-ratelimit-", "x-quota-"))
    ]


def target_url(request, prefix: str, base: str) -> httpx.URL:
    raw = request.scope.get("raw_path", request.url.path.encode()).split(b"?", 1)[0]
    raw_prefix = prefix.encode("ascii")
    if raw != raw_prefix and not raw.startswith(raw_prefix + b"/"):
        raise ProxyError(400, "invalid_path", "Service prefix must use its literal path")
    try:
        suffix = raw[len(raw_prefix) :].decode("ascii") or "/"
    except UnicodeDecodeError as error:
        raise ProxyError(400, "invalid_path", "URL path must be percent encoded") from error
    decoded = suffix
    for _ in range(4):
        decoded = unquote(decoded)
        if (
            "\\" in decoded
            or any(ord(char) < 32 for char in decoded)
            or any(segment in {".", ".."} for segment in decoded.split("/"))
        ):
            raise ProxyError(400, "invalid_path", "Path traversal is not allowed")
    return httpx.URL(base.rstrip("/") + suffix).copy_with(
        query=request.scope.get("query_string", b"")
    )


def fingerprint(*parts) -> str:
    encoded = json.dumps(parts, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    return hashlib.sha256(encoded).hexdigest()


def envelope(status: int, headers: list[list[str]], body: bytes) -> dict:
    return {"status": status, "headers": headers, "body": base64.b64encode(body).decode("ascii")}


def from_envelope(value: dict, head: bool = False) -> Response:
    body = base64.b64decode(value["body"], validate=True)
    response = Response(status_code=int(value["status"]), content=b"" if head else body)
    if head:
        # A HEAD upstream has no body from which to compute representation length.
        # Omitting this optional header is preferable to incorrectly claiming zero.
        del response.headers["content-length"]
    # Keep duplicate headers such as Set-Cookie; recompute Content-Length.
    for name, header_value in value["headers"]:
        response.raw_headers.append(
            (name.lower().encode("latin-1"), header_value.encode("latin-1"))
        )
    return response


def can_cache(request, upstream_status: int, headers, body: bytes) -> bool:
    request_directives = request.headers.get("cache-control", "").lower()
    directives = headers.get("cache-control", "").lower()
    return (
        request.method == "GET"
        and not body
        and upstream_status == 200
        and not any(token in request_directives for token in ("no-store", "no-cache"))
        and not any(token in directives for token in ("no-store", "no-cache", "private"))
        and "set-cookie" not in headers
        and "*" not in {x.strip() for x in headers.get("vary", "").split(",")}
        and not any(
            name in request.headers
            for name in (
                "range",
                "if-none-match",
                "if-modified-since",
                "if-range",
                "if-match",
                "if-unmodified-since",
            )
        )
    )
