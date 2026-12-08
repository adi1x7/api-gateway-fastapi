"""Async database lifecycle; each request owns its own session."""

from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from starlette.concurrency import run_in_threadpool

from gateway.app.core.config import Settings
from gateway.app.core.security import hash_password
from gateway.app.models import Base, Developer, SubscriptionPlan

DEFAULT_PLANS = (
    {"name": "FREE", "rate_limit_per_min": 10, "monthly_quota": 500},
    {"name": "PRO", "rate_limit_per_min": 100, "monthly_quota": 50000},
)


def create_database(settings: Settings) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    url = make_url(settings.database_url)
    if settings.database_password:
        url = url.set(password=settings.database_password.get_secret_value())
    engine = create_async_engine(url, pool_pre_ping=True)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def initialize_database(engine: AsyncEngine, settings: Settings) -> None:
    """Create a fresh schema and seed missing rows without overwriting changes.

    PostgreSQL's transaction-scoped lock serializes startup across workers.
    create_all is intentionally only a bootstrap, not a schema migration system.
    """
    async with engine.begin() as connection:
        if engine.dialect.name == "postgresql":
            await connection.execute(text("SELECT pg_advisory_xact_lock(71842001)"))
        await connection.run_sync(Base.metadata.create_all)
        for values in DEFAULT_PLANS:
            existing = await connection.scalar(
                select(SubscriptionPlan.id).where(SubscriptionPlan.name == values["name"])
            )
            if existing is None:
                await connection.execute(SubscriptionPlan.__table__.insert().values(**values))
        if settings.bootstrap_admin_email:
            email = str(settings.bootstrap_admin_email).lower()
            existing = await connection.scalar(select(Developer.id).where(Developer.email == email))
            if existing is None:
                password_hash = await run_in_threadpool(
                    hash_password, settings.bootstrap_admin_password.get_secret_value()
                )
                await connection.execute(
                    Developer.__table__.insert().values(
                        email=email, password_hash=password_hash, role="ADMIN"
                    )
                )


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.session_factory() as session:
        yield session
