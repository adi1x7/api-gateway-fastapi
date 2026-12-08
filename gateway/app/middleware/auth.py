"""JWT and API-key authentication."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Request, status
from jose import JWTError, jwt

from gateway.app.core.config import Settings, get_settings


def _is_public_path(path: str, public: set[str]) -> bool:
    for p in public:
        if path == p or path.startswith(p.rstrip("/") + "/"):
            return True
    return False


def _extract_bearer_token(request: Request) -> str | None:
    auth = request.headers.get("authorization")
    if not auth:
        return None
    parts = auth.split()
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1]
    return None


def _extract_api_key(request: Request) -> str | None:
    return request.headers.get("x-api-key")


def verify_jwt(token: str, settings: Settings) -> dict[str, Any]:
    options = {"verify_aud": settings.jwt_audience is not None}
    kwargs: dict[str, Any] = {
        "key": settings.jwt_secret,
        "algorithms": [settings.jwt_algorithm],
        "options": options,
    }
    if settings.jwt_audience:
        kwargs["audience"] = settings.jwt_audience
    if settings.jwt_issuer:
        kwargs["issuer"] = settings.jwt_issuer
    return jwt.decode(token, **kwargs)


def authenticate_request(
    request: Request, settings: Settings | None = None
) -> dict[str, Any] | None:
    """
    Validate credentials for protected routes.
    Returns claims dict for JWT, or {"auth": "api_key"} for API keys.
    Raises HTTPException on failure.
    """
    settings = settings or get_settings()
    path = request.url.path

    if _is_public_path(path, settings.public_path_set):
        return None

    bearer = _extract_bearer_token(request)
    api_key = _extract_api_key(request)
    key_set = settings.api_key_set

    if bearer:
        try:
            claims = verify_jwt(bearer, settings)
            request.state.jwt_claims = claims
            return claims
        except JWTError:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired token",
            ) from None

    if api_key and key_set and api_key in key_set:
        request.state.api_key_auth = True
        return {"auth": "api_key", "key_id": api_key[:8] + "..."}

    if not key_set and not bearer:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing credentials",
        )

    if key_set and not bearer and (not api_key or api_key not in key_set):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid API key or missing JWT",
        )

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required",
    )
