"""Authentication middleware and JWT validation."""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from jose import jwt
from jose.exceptions import JWTError
from starlette.requests import Request

from core.config import Settings
from middleware.auth import authenticate_request, verify_jwt
from tests.conftest import mint_jwt


def test_verify_jwt_accepts_valid_token():
    settings = Settings(jwt_secret="s3cr3t", jwt_algorithm="HS256")
    token = jwt.encode({"sub": "a"}, settings.jwt_secret, algorithm=settings.jwt_algorithm)
    claims = verify_jwt(token, settings)
    assert claims["sub"] == "a"


def test_verify_jwt_rejects_bad_signature():
    settings = Settings(jwt_secret="s3cr3t", jwt_algorithm="HS256")
    token = jwt.encode({"sub": "a"}, "wrong", algorithm=settings.jwt_algorithm)
    with pytest.raises(JWTError):
        verify_jwt(token, settings)


def _http_scope(path: str, header_items: list[tuple[bytes, bytes]]) -> dict:
    return {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "GET",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "scheme": "http",
        "query_string": b"",
        "headers": header_items,
        "client": ("127.0.0.1", 1234),
        "server": ("test", 80),
    }


@pytest.mark.asyncio
async def test_authenticate_accepts_jwt(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("JWT_SECRET", raising=False)
    monkeypatch.delenv("API_KEYS", raising=False)
    settings = Settings(
        jwt_secret="test-secret-key",
        jwt_algorithm="HS256",
        api_keys="k1",
        public_paths="/health",
    )
    token = mint_jwt(secret="test-secret-key")
    scope = _http_scope(
        "/api/x",
        [(b"authorization", f"Bearer {token}".encode())],
    )
    request = Request(scope)
    claims = authenticate_request(request, settings)
    assert claims is not None
    assert claims.get("sub") == "user-1"


@pytest.mark.asyncio
async def test_authenticate_accepts_api_key(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("JWT_SECRET", raising=False)
    monkeypatch.delenv("API_KEYS", raising=False)
    settings = Settings(
        jwt_secret="test-secret-key",
        jwt_algorithm="HS256",
        api_keys="service-key-1",
        public_paths="/health",
    )
    scope = _http_scope("/api/x", [(b"x-api-key", b"service-key-1")])
    request = Request(scope)
    claims = authenticate_request(request, settings)
    assert claims is not None
    assert claims.get("auth") == "api_key"


@pytest.mark.asyncio
async def test_authenticate_public_skips():
    settings = Settings(
        jwt_secret="test-secret-key",
        jwt_algorithm="HS256",
        api_keys="",
        public_paths="/health,/metrics",
    )
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/health",
        "headers": [],
        "client": ("127.0.0.1", 1234),
        "scheme": "http",
        "server": ("test", 80),
    }
    request = Request(scope)
    assert authenticate_request(request, settings) is None


@pytest.mark.asyncio
async def test_authenticate_missing_credentials():
    settings = Settings(
        jwt_secret="test-secret-key",
        jwt_algorithm="HS256",
        api_keys="",
        public_paths="/health",
    )
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/x",
        "headers": [],
        "client": ("127.0.0.1", 1234),
        "scheme": "http",
        "server": ("test", 80),
    }
    request = Request(scope)
    with pytest.raises(HTTPException) as exc:
        authenticate_request(request, settings)
    assert exc.value.status_code == 401
