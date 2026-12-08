"""Administrator-only route registration and editing."""

from fastapi import APIRouter, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from gateway.app.core.dependencies import AdminUser, Session
from gateway.app.core.redis_client import invalidate_cache
from gateway.app.models import ApiRoute
from gateway.app.routers.auth import RedisClient
from gateway.app.schemas.control_plane import RouteCreate, RouteOut, RoutePatch

router = APIRouter(prefix="/admin", tags=["administration"])


@router.get("/routes", response_model=list[RouteOut])
async def list_routes(admin: AdminUser, session: Session):
    return (await session.scalars(select(ApiRoute).order_by(ApiRoute.id))).all()


@router.post("/routes", response_model=RouteOut, status_code=201)
async def create_route(
    payload: RouteCreate, admin: AdminUser, session: Session, redis: RedisClient
):
    route = ApiRoute(**payload.model_dump())
    session.add(route)
    try:
        await session.flush()
        await invalidate_cache(redis, f"route:{route.prefix}", saved=False)
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=409, detail="Route prefix already registered") from None
    await session.refresh(route)
    await invalidate_cache(redis, f"route:{route.prefix}")
    return route


@router.patch("/routes/{route_id}", response_model=RouteOut)
async def update_route(
    route_id: int,
    payload: RoutePatch,
    admin: AdminUser,
    session: Session,
    redis: RedisClient,
):
    route = await session.scalar(select(ApiRoute).where(ApiRoute.id == route_id).with_for_update())
    if route is None:
        raise HTTPException(status_code=404, detail="Route not found")
    old_prefix = route.prefix
    for name, value in payload.model_dump(exclude_unset=True).items():
        setattr(route, name, value)
    try:
        # Evict both prefixes before and after commit. A pre-commit Redis failure
        # rolls back the edit; it must not lose the previous prefix on rename.
        await session.flush()
        await invalidate_cache(redis, f"route:{old_prefix}", f"route:{route.prefix}", saved=False)
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=409, detail="Route prefix already registered") from None
    await session.refresh(route)
    await invalidate_cache(redis, f"route:{old_prefix}", f"route:{route.prefix}")
    return route
