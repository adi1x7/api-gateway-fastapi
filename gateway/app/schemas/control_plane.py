from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    SecretStr,
    field_validator,
    model_validator,
)

PositiveId = Annotated[int, Field(gt=0)]
RoutePrefix = Annotated[str, Field(pattern=r"^/v1/[a-z][a-z0-9-]{0,63}$")]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class Credentials(StrictModel):
    email: EmailStr
    password: SecretStr = Field(min_length=12, max_length=128)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        return str(value).lower()


class DeveloperOut(StrictModel):
    id: int
    email: str
    role: Literal["DEVELOPER", "ADMIN"]
    created_at: datetime


class TokenOut(StrictModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class PlanOut(StrictModel):
    id: int
    name: str
    rate_limit_per_min: int
    monthly_quota: int


class KeyCreate(StrictModel):
    plan_id: PositiveId | None = None


class KeyOut(StrictModel):
    id: int
    plan_id: int
    key_prefix: str
    is_revoked: bool
    created_at: datetime


class KeyCreated(KeyOut):
    api_key: str


class TransformRules(StrictModel):
    rename_request_fields: dict[str, str] = Field(default_factory=dict)
    mask_response_fields: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_fields(self):
        names = [
            *self.rename_request_fields,
            *self.rename_request_fields.values(),
            *self.mask_response_fields,
        ]
        if any(not name.strip() or len(name) > 128 for name in names):
            raise ValueError(
                "Transformation field names must be nonempty and at most 128 characters"
            )
        targets = list(self.rename_request_fields.values())
        if len(set(targets)) != len(targets):
            raise ValueError("Each renamed field must have a distinct destination")
        return self


def validate_target_url(value: str) -> str:
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise ValueError("Invalid upstream URL") from None
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or any(char.isspace() for char in value)
        or "\\" in value
        or (port is not None and port == 0)
    ):
        raise ValueError("Use an HTTP(S) upstream URL without credentials, query or fragment")
    return value.rstrip("/")


class RouteCreate(StrictModel):
    prefix: RoutePrefix
    target_url: str = Field(min_length=1, max_length=2048)
    is_active: bool = True
    cache_ttl_sec: int = Field(default=0, ge=0, le=86400)
    transform_rules: TransformRules = Field(default_factory=TransformRules)

    _target_url = field_validator("target_url")(validate_target_url)


class RoutePatch(StrictModel):
    prefix: RoutePrefix | None = None
    target_url: str | None = Field(default=None, min_length=1, max_length=2048)
    is_active: bool | None = None
    cache_ttl_sec: int | None = Field(default=None, ge=0, le=86400)
    transform_rules: TransformRules | None = None

    @field_validator("target_url")
    @classmethod
    def valid_url(cls, value: str | None) -> str | None:
        return validate_target_url(value) if value is not None else value

    @model_validator(mode="after")
    def no_explicit_nulls(self):
        if not self.model_fields_set:
            raise ValueError("Supply at least one field to update")
        if any(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError("Route fields cannot be null")
        return self


class RouteOut(RouteCreate):
    id: int
    created_at: datetime


class QuotaUsage(StrictModel):
    api_key_id: int
    plan_id: int
    is_revoked: bool
    used: int
    limit: int
    remaining: int


class AnalyticsOut(StrictModel):
    month: str
    request_count: int
    avg_latency_ms: float
    error_rate: float
    quota_usage: list[QuotaUsage]
