"""Current UTC-month analytics scoped to the authenticated developer."""

from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException
from redis.exceptions import RedisError
from sqlalchemy import case, func, select

from gateway.app.core.dependencies import DeveloperUser, Session
from gateway.app.models import ApiKey, RequestLog, SubscriptionPlan
from gateway.app.routers.auth import RedisClient
from gateway.app.schemas.control_plane import AnalyticsOut, QuotaUsage

router = APIRouter(prefix="/portal", tags=["analytics"])


@router.get("/analytics", response_model=AnalyticsOut)
async def analytics(developer: DeveloperUser, session: Session, redis: RedisClient):
    now = datetime.now(timezone.utc)
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    end = (
        start.replace(year=start.year + 1, month=1)
        if start.month == 12
        else start.replace(month=start.month + 1)
    )
    month = now.strftime("%Y-%m")
    count, average, errors = (
        await session.execute(
            select(
                func.count(RequestLog.id),
                func.coalesce(func.avg(RequestLog.latency_ms), 0.0),
                func.coalesce(func.sum(case((RequestLog.status_code >= 400, 1), else_=0)), 0),
            )
            .join(ApiKey, RequestLog.api_key_id == ApiKey.id)
            .where(
                ApiKey.developer_id == developer.id,
                RequestLog.created_at >= start,
                RequestLog.created_at < end,
            )
        )
    ).one()
    rows = (
        await session.execute(
            select(ApiKey, SubscriptionPlan)
            .join(SubscriptionPlan, ApiKey.plan_id == SubscriptionPlan.id)
            .where(ApiKey.developer_id == developer.id)
            .order_by(ApiKey.id)
        )
    ).all()
    try:
        counters = await redis.mget([f"quota:{key.id}:{month}" for key, _ in rows]) if rows else []
    except RedisError:
        raise HTTPException(
            status_code=503, detail="Quota usage unavailable", headers={"Retry-After": "1"}
        ) from None
    usage = []
    for (key, plan), counter in zip(rows, counters):
        used = int(counter or 0)
        usage.append(
            QuotaUsage(
                api_key_id=key.id,
                plan_id=plan.id,
                is_revoked=key.is_revoked,
                used=used,
                limit=plan.monthly_quota,
                remaining=max(0, plan.monthly_quota - used),
            )
        )
    return AnalyticsOut(
        month=month,
        request_count=count,
        avg_latency_ms=round(float(average), 3),
        error_rate=round(errors / count, 6) if count else 0.0,
        quota_usage=usage,
    )
