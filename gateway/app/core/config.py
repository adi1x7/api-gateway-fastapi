"""Application settings loaded from environment variables."""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from pydantic import EmailStr, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    gateway_host: str = Field(default="0.0.0.0", alias="GATEWAY_HOST")
    gateway_port: int = Field(default=8000, alias="GATEWAY_PORT")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")

    jwt_secret: str = Field(min_length=32, alias="JWT_SECRET", repr=False)
    jwt_algorithm: str = Field(default="HS256", alias="JWT_ALGORITHM")
    jwt_audience: str | None = Field(default=None, alias="JWT_AUDIENCE")
    jwt_issuer: str | None = Field(default=None, alias="JWT_ISSUER")
    jwt_expire_minutes: int = Field(default=60, ge=1, le=1440, alias="JWT_EXPIRE_MINUTES")

    database_url: str = Field(
        default="postgresql+asyncpg://gateway:gateway@127.0.0.1:5432/gateway",
        alias="DATABASE_URL",
        repr=False,
    )
    api_key_cache_ttl_sec: int = Field(default=60, ge=1, le=300, alias="API_KEY_CACHE_TTL_SEC")
    database_password: SecretStr | None = Field(default=None, alias="DATABASE_PASSWORD")
    bootstrap_admin_email: EmailStr | None = Field(default=None, alias="BOOTSTRAP_ADMIN_EMAIL")
    bootstrap_admin_password: SecretStr | None = Field(
        default=None, alias="BOOTSTRAP_ADMIN_PASSWORD"
    )

    @model_validator(mode="after")
    def validate_control_plane(self):
        if not self.database_url.startswith("postgresql+asyncpg://"):
            raise ValueError("DATABASE_URL must use postgresql+asyncpg://")
        if self.jwt_algorithm != "HS256":
            raise ValueError("Only HS256 JWTs are supported")
        if bool(self.bootstrap_admin_email) != bool(self.bootstrap_admin_password):
            raise ValueError("Set both BOOTSTRAP_ADMIN_EMAIL and BOOTSTRAP_ADMIN_PASSWORD")
        if self.bootstrap_admin_password:
            if not 12 <= len(self.bootstrap_admin_password.get_secret_value()) <= 128:
                raise ValueError("Bootstrap admin password must contain 12 to 128 characters")
        return self

    # API keys (comma-separated); empty disables API-key auth
    api_keys: str = Field(default="", alias="API_KEYS")

    # Rate limiting (token bucket)
    rate_limit_requests_per_second: float = Field(default=10.0, alias="RATE_LIMIT_RPS")
    rate_limit_burst: float = Field(default=20.0, alias="RATE_LIMIT_BURST")
    rate_limit_per_minute: float | None = Field(default=None, alias="RATE_LIMIT_PER_MINUTE")

    # Required by the control plane. The legacy rate limiter also shares this client.
    redis_url: str = Field(
        default="redis://127.0.0.1:6379/0", alias="REDIS_URL", min_length=1, repr=False
    )

    # Proxy / routing
    default_backend_url: str = Field(
        default="http://127.0.0.1:9000",
        alias="DEFAULT_BACKEND_URL",
    )
    # JSON map: path prefix -> upstream base URL, longest prefix wins
    service_routes_json: str = Field(default="{}", alias="SERVICE_ROUTES_JSON")
    proxy_timeout_seconds: float = Field(default=30.0, gt=0, le=300, alias="PROXY_TIMEOUT_SECONDS")
    enable_legacy_proxy: bool = Field(default=False, alias="ENABLE_LEGACY_PROXY")
    route_cache_ttl_sec: int = Field(default=60, ge=1, le=300, alias="ROUTE_CACHE_TTL_SEC")
    proxy_max_request_bytes: int = Field(default=1048576, ge=1024, alias="PROXY_MAX_REQUEST_BYTES")
    proxy_max_response_bytes: int = Field(
        default=4194304, ge=1024, alias="PROXY_MAX_RESPONSE_BYTES"
    )

    # Public paths (no JWT/API key required)
    public_paths: str = Field(
        default="/health,/ready,/metrics,/docs,/redoc,/openapi.json",
        alias="PUBLIC_PATHS",
    )

    # Prometheus
    enable_prometheus: bool = Field(default=True, alias="ENABLE_PROMETHEUS")

    @field_validator("service_routes_json", mode="before")
    @classmethod
    def _strip_routes(cls, v: Any) -> Any:
        if v is None:
            return "{}"
        return v

    @field_validator(
        "jwt_issuer",
        "jwt_audience",
        "bootstrap_admin_email",
        "bootstrap_admin_password",
        "database_password",
        mode="before",
    )
    @classmethod
    def empty_claim_setting(cls, value: Any) -> Any:
        return value or None

    @property
    def api_key_set(self) -> set[str]:
        keys = {k.strip() for k in self.api_keys.split(",") if k.strip()}
        return keys

    @property
    def public_path_set(self) -> set[str]:
        return {p.strip() for p in self.public_paths.split(",") if p.strip()}

    def parsed_service_routes(self) -> dict[str, str]:
        try:
            data = json.loads(self.service_routes_json)
        except json.JSONDecodeError:
            return {}
        if not isinstance(data, dict):
            return {}
        out: dict[str, str] = {}
        for k, v in data.items():
            if isinstance(k, str) and isinstance(v, str):
                out[k.rstrip("/") or "/"] = v.rstrip("/")
        return out


@lru_cache
def get_settings() -> Settings:
    return Settings()


def clear_settings_cache() -> None:
    get_settings.cache_clear()
