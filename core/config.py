"""Application settings loaded from environment variables."""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from pydantic import Field, field_validator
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

    jwt_secret: str = Field(default="change-me-in-production-use-long-secret", alias="JWT_SECRET")
    jwt_algorithm: str = Field(default="HS256", alias="JWT_ALGORITHM")
    jwt_audience: str | None = Field(default=None, alias="JWT_AUDIENCE")
    jwt_issuer: str | None = Field(default=None, alias="JWT_ISSUER")

    # API keys (comma-separated); empty disables API-key auth
    api_keys: str = Field(default="", alias="API_KEYS")

    # Rate limiting (token bucket)
    rate_limit_requests_per_second: float = Field(default=10.0, alias="RATE_LIMIT_RPS")
    rate_limit_burst: float = Field(default=20.0, alias="RATE_LIMIT_BURST")
    rate_limit_per_minute: float | None = Field(default=None, alias="RATE_LIMIT_PER_MINUTE")

    # Redis (optional) — when set, rate limits are shared across instances
    redis_url: str | None = Field(default=None, alias="REDIS_URL")

    # Proxy / routing
    default_backend_url: str = Field(
        default="http://127.0.0.1:9000",
        alias="DEFAULT_BACKEND_URL",
    )
    # JSON map: path prefix -> upstream base URL, longest prefix wins
    service_routes_json: str = Field(default="{}", alias="SERVICE_ROUTES_JSON")
    proxy_timeout_seconds: float = Field(default=30.0, alias="PROXY_TIMEOUT_SECONDS")

    # Public paths (no JWT/API key required)
    public_paths: str = Field(
        default="/health,/metrics,/docs,/redoc,/openapi.json",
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

    @field_validator("redis_url", mode="before")
    @classmethod
    def _empty_redis(cls, v: Any) -> Any:
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        return v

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
