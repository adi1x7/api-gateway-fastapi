"""Password hashing, portal tokens and one-time API-key generation."""

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from jose import jwt
from pwdlib import PasswordHash

from gateway.app.core.config import Settings

password_hasher = PasswordHash.recommended()


def hash_password(password: str) -> str:
    return password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    return password_hasher.verify(password, password_hash)


@lru_cache(maxsize=1)
def dummy_password_hash() -> str:
    """Spend the same password-verification work on an unknown email."""
    return hash_password(secrets.token_urlsafe(32))


def create_access_token(developer_id: int, settings: Settings) -> str:
    now = datetime.now(timezone.utc)
    claims = {
        "sub": str(developer_id),
        "iat": now,
        "exp": now + timedelta(minutes=settings.jwt_expire_minutes),
        "type": "portal_access",
    }
    if settings.jwt_issuer:
        claims["iss"] = settings.jwt_issuer
    if settings.jwt_audience:
        claims["aud"] = settings.jwt_audience
    return jwt.encode(claims, settings.jwt_secret, algorithm="HS256")


def decode_access_token(token: str, settings: Settings) -> int:
    claims = jwt.decode(
        token,
        settings.jwt_secret,
        algorithms=["HS256"],
        audience=settings.jwt_audience,
        issuer=settings.jwt_issuer,
        options={
            "require_exp": True,
            "require_iat": True,
            "require_sub": True,
            "verify_aud": settings.jwt_audience is not None,
        },
    )
    if claims.get("type") != "portal_access":
        raise ValueError("Invalid token type")
    developer_id = int(claims["sub"])
    if developer_id <= 0:
        raise ValueError("Invalid subject")
    return developer_id


def hash_api_key(plaintext: str) -> str:
    return hashlib.sha256(plaintext.encode("utf-8")).hexdigest()


def generate_api_key() -> tuple[str, str, str]:
    plaintext = f"th_live_{secrets.token_hex(16)}"
    return plaintext, plaintext[:10], hash_api_key(plaintext)
