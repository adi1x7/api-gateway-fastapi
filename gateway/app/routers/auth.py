"""Developer registration, login and API-key lifecycle."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from gateway.app.core.dependencies import DeveloperUser, Session
from gateway.app.core.redis_client import cache_api_key, get_redis, invalidate_cache
from gateway.app.core.security import (
    create_access_token,
    dummy_password_hash,
    generate_api_key,
    hash_password,
    verify_password,
)
from gateway.app.models import ApiKey, Developer, SubscriptionPlan
from gateway.app.schemas.control_plane import (
    Credentials,
    DeveloperOut,
    KeyCreate,
    KeyCreated,
    KeyOut,
    PlanOut,
    TokenOut,
)

router = APIRouter(prefix="/portal", tags=["developer portal"])
RedisClient = Annotated[Redis, Depends(get_redis)]


@router.post("/register", response_model=DeveloperOut, status_code=201)
async def register(payload: Credentials, session: Session):
    password_hash = await run_in_threadpool(hash_password, payload.password.get_secret_value())
    developer = Developer(email=str(payload.email), password_hash=password_hash, role="DEVELOPER")
    session.add(developer)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=409, detail="Email already registered") from None
    await session.refresh(developer)
    return developer


@router.post("/login", response_model=TokenOut)
async def login(payload: Credentials, session: Session, request: Request, response: Response):
    developer = await session.scalar(select(Developer).where(Developer.email == str(payload.email)))
    stored_hash = (
        developer.password_hash if developer else await run_in_threadpool(dummy_password_hash)
    )
    valid = await run_in_threadpool(
        verify_password, payload.password.get_secret_value(), stored_hash
    )
    if not valid or developer is None:
        raise HTTPException(
            status_code=401,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    settings = request.app.state.settings
    response.headers["Cache-Control"] = "no-store"
    return TokenOut(
        access_token=create_access_token(developer.id, settings),
        expires_in=settings.jwt_expire_minutes * 60,
    )


@router.get("/plans", response_model=list[PlanOut])
async def list_plans(developer: DeveloperUser, session: Session):
    return (await session.scalars(select(SubscriptionPlan).order_by(SubscriptionPlan.id))).all()


@router.get("/me", response_model=DeveloperOut)
async def profile(developer: DeveloperUser, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return developer


@router.post("/keys", response_model=KeyCreated, status_code=201)
async def create_key(
    payload: KeyCreate,
    developer: DeveloperUser,
    session: Session,
    redis: RedisClient,
    request: Request,
    response: Response,
):
    if payload.plan_id is None:
        plan = await session.scalar(select(SubscriptionPlan).where(SubscriptionPlan.name == "FREE"))
    else:
        plan = await session.get(SubscriptionPlan, payload.plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="Subscription plan not found")
    plaintext, prefix, digest = generate_api_key()
    key = ApiKey(developer_id=developer.id, plan_id=plan.id, key_prefix=prefix, key_hash=digest)
    session.add(key)
    await session.commit()
    await session.refresh(key)
    await cache_api_key(redis, key, plan, request.app.state.settings.api_key_cache_ttl_sec)
    response.headers["Cache-Control"] = "no-store"
    return KeyCreated(**KeyOut.model_validate(key).model_dump(), api_key=plaintext)


@router.get("/keys", response_model=list[KeyOut])
async def list_keys(developer: DeveloperUser, session: Session):
    return (
        await session.scalars(
            select(ApiKey).where(ApiKey.developer_id == developer.id).order_by(ApiKey.id)
        )
    ).all()


@router.delete("/keys/{key_id}", status_code=204)
async def revoke_key(key_id: int, developer: DeveloperUser, session: Session, redis: RedisClient):
    key = await session.scalar(
        select(ApiKey)
        .where(
            ApiKey.id == key_id,
            ApiKey.developer_id == developer.id,
        )
        .with_for_update()
    )
    if key is None:
        raise HTTPException(status_code=404, detail="API key not found")
    key.is_revoked = True
    await session.commit()
    # Retry invalidation even when the key was already revoked in PostgreSQL.
    await invalidate_cache(redis, f"apikey:{key.key_hash}")
    return Response(status_code=204)
