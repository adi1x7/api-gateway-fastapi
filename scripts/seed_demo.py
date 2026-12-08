"""Seed demo accounts/routes and issue a new key. Run inside the gateway container."""

import argparse
import asyncio
import os
import secrets
import sys
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

# Support both `python -m scripts.seed_demo` and `python scripts/seed_demo.py`.
if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import HTTPException
from pydantic import BaseModel, EmailStr, SecretStr, model_validator
from sqlalchemy import select, text
from starlette.concurrency import run_in_threadpool

from gateway.app.core.config import get_settings
from gateway.app.core.database import DEFAULT_PLANS, create_database, initialize_database
from gateway.app.core.redis_client import cache_api_key, create_redis, invalidate_cache
from gateway.app.core.security import generate_api_key, hash_password
from gateway.app.models import ApiKey, ApiRoute, Developer, SubscriptionPlan
from gateway.app.schemas.control_plane import RouteCreate
from scripts.smoke_demo import SmokeFailure, run_smoke


class SeedConflict(ValueError):
    pass


class DemoOptions(BaseModel):
    admin_email: EmailStr = "demo-admin@example.com"
    developer_email: EmailStr = "demo-developer@example.com"
    admin_password: SecretStr | None = None
    developer_password: SecretStr | None = None
    billing_url: str = "http://billing-java:8080"
    catalog_url: str = "http://catalog-python:8000"
    plan: Literal["FREE", "PRO"] = "PRO"

    @model_validator(mode="after")
    def validate_options(self):
        self.admin_email = str(self.admin_email).lower()
        self.developer_email = str(self.developer_email).lower()
        if self.admin_email == self.developer_email:
            raise ValueError("Admin and developer must use different email addresses")
        for password in (self.admin_password, self.developer_password):
            if password and not 12 <= len(password.get_secret_value()) <= 128:
                raise ValueError("Demo passwords must contain 12 to 128 characters")
        # Reuse exactly the control-plane URL/rule validation before any writes.
        self.routes()
        return self

    def routes(self):
        return [
            RouteCreate(
                prefix="/v1/billing",
                target_url=self.billing_url,
                transform_rules={
                    "rename_request_fields": {"user_id": "userId", "amount_inr": "amountInr"},
                },
            ),
            RouteCreate(
                prefix="/v1/catalog",
                target_url=self.catalog_url,
                cache_ttl_sec=30,
                transform_rules={
                    "mask_response_fields": ["internal_cost_code", "supplier_secret"],
                },
            ),
        ]


@dataclass
class Account:
    email: str
    role: str
    password: str | None = field(repr=False)


@dataclass
class SeedResult:
    accounts: list[Account]
    key_id: int
    api_key: str = field(repr=False)
    plan: str
    warnings: list[str] = field(default_factory=list)


async def ensure_account(session, email, role, password):
    existing = await session.scalar(select(Developer).where(Developer.email == email))
    if existing:
        if existing.role != role:
            raise SeedConflict(
                f"{email} already exists with another role; select a different demo email"
            )
        return existing, Account(email, role, None)
    plaintext = password.get_secret_value() if password else secrets.token_urlsafe(24)
    account = Developer(
        email=email, role=role, password_hash=await run_in_threadpool(hash_password, plaintext)
    )
    session.add(account)
    await session.flush()
    return account, Account(email, role, plaintext)


async def seed_data(session_factory, redis, options: DemoOptions, key_cache_ttl=60):
    """Preserve existing passwords/plans/keys; refresh only the two demo routes."""
    routes = options.routes()
    cache_keys = [f"route:{route.prefix}" for route in routes]
    async with session_factory() as session:
        async with session.begin():
            if session.bind.dialect.name == "postgresql":
                await session.execute(text("SELECT pg_advisory_xact_lock(71842002)"))
            for values in DEFAULT_PLANS:
                if (
                    await session.scalar(
                        select(SubscriptionPlan.id).where(SubscriptionPlan.name == values["name"])
                    )
                    is None
                ):
                    session.add(SubscriptionPlan(**values))
            _, admin_info = await ensure_account(
                session, options.admin_email, "ADMIN", options.admin_password
            )
            developer, developer_info = await ensure_account(
                session, options.developer_email, "DEVELOPER", options.developer_password
            )
            for route in routes:
                existing = await session.scalar(
                    select(ApiRoute).where(ApiRoute.prefix == route.prefix).with_for_update()
                )
                if existing is None:
                    session.add(ApiRoute(**route.model_dump()))
                else:
                    for name, value in route.model_dump().items():
                        setattr(existing, name, value)
            plan = await session.scalar(
                select(SubscriptionPlan).where(SubscriptionPlan.name == options.plan)
            )
            plaintext, prefix, digest = generate_api_key()
            key = ApiKey(
                developer_id=developer.id, plan_id=plan.id, key_prefix=prefix, key_hash=digest
            )
            session.add(key)
            await session.flush()
            await invalidate_cache(redis, *cache_keys, saved=False)
        result = SeedResult([admin_info, developer_info], key.id, plaintext, plan.name)
        try:
            await invalidate_cache(redis, *cache_keys)
        except HTTPException:
            # The key is committed: never lose the only plaintext copy over a
            # post-commit cache error. Surface the partial success to the operator.
            result.warnings.append(
                "Data saved but route cache invalidation failed; retry invalidation or wait for metadata TTL expiry."
            )
        await cache_api_key(redis, key, plan, key_cache_ttl)
        return result


async def run_seed(options):
    settings = get_settings()
    async with AsyncExitStack() as resources:
        engine, sessions = create_database(settings)
        resources.push_async_callback(engine.dispose)
        redis = create_redis(settings)
        resources.push_async_callback(redis.aclose)
        await redis.ping()
        await initialize_database(engine, settings)
        return await seed_data(sessions, redis, options, settings.api_key_cache_ttl_sec)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--admin-email", default=os.getenv("DEMO_ADMIN_EMAIL", "demo-admin@example.com")
    )
    parser.add_argument(
        "--developer-email", default=os.getenv("DEMO_DEVELOPER_EMAIL", "demo-developer@example.com")
    )
    parser.add_argument("--billing-url", default="http://billing-java:8080")
    parser.add_argument("--catalog-url", default="http://catalog-python:8000")
    parser.add_argument("--plan", choices=["FREE", "PRO"], default="PRO")
    parser.add_argument(
        "--gateway-url", default="http://127.0.0.1:8000", help="URL used by --verify"
    )
    parser.add_argument(
        "--public-url", default="http://127.0.0.1:8000", help="URL printed in the curl command"
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Run a real-service smoke check; creates one demo invoice",
    )
    args = parser.parse_args()
    try:
        options = DemoOptions(
            admin_email=args.admin_email,
            developer_email=args.developer_email,
            admin_password=os.getenv("DEMO_ADMIN_PASSWORD") or None,
            developer_password=os.getenv("DEMO_DEVELOPER_PASSWORD") or None,
            billing_url=args.billing_url,
            catalog_url=args.catalog_url,
            plan=args.plan,
        )
        result = asyncio.run(run_seed(options))
    except SeedConflict as error:
        print(str(error), file=sys.stderr)
        return 1
    except Exception as error:
        # Validation/connection exceptions can contain passwords/DSNs; redact them.
        print(
            f"Demo seed failed ({type(error).__name__}). Check configuration, PostgreSQL and Redis.",
            file=sys.stderr,
        )
        return 1
    print("Demo data ready. Save new credentials now; they cannot be recovered later.")
    for account in result.accounts:
        print(f"{account.role}: {account.email}")
        print(
            f"  Password: {account.password}"
            if account.password
            else "  Existing account: password unchanged."
        )
    print(f"New {result.plan} API key (id={result.key_id}): {result.api_key}")
    print("Existing API keys were preserved; revoke unused keys through the portal.")
    print(
        f'curl.exe -i "{args.public_url.rstrip("/")}/v1/catalog/items" -H "X-API-Key: {result.api_key}"'
    )
    for warning in result.warnings:
        print("WARNING: " + warning, file=sys.stderr)
    if args.verify:
        try:
            run_smoke(args.gateway_url, result.api_key)
        except Exception as error:
            print(
                f"Seed succeeded, but smoke check failed ({type(error).__name__}). The key above remains valid.",
                file=sys.stderr,
            )
            if isinstance(error, SmokeFailure):
                print(str(error), file=sys.stderr)
            return 1
    return 1 if result.warnings else 0


if __name__ == "__main__":
    raise SystemExit(main())
