"""Synchronous schema sanity checks; no PostgreSQL/Redis connection required."""

import pytest
from sqlalchemy import create_engine, event, inspect, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateTable

from gateway.app.models import ApiKey, ApiRoute, Base, Developer, RequestLog, SubscriptionPlan


@pytest.fixture
def model_session():
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add_all(
            [
                Developer(id=1, email="model@example.com", password_hash="test-only-hash"),
                SubscriptionPlan(id=1, name="FREE", rate_limit_per_min=10, monthly_quota=500),
            ]
        )
        session.commit()
        session.add_all(
            [
                ApiKey(id=1, developer_id=1, plan_id=1, key_prefix="th_live_00", key_hash="0" * 64),
                ApiRoute(
                    id=1,
                    prefix="/v1/catalog",
                    target_url="http://catalog:8000",
                    transform_rules={"mask_response_fields": ["supplier_secret"]},
                ),
            ]
        )
        session.commit()
        yield session
    engine.dispose()


def test_postgresql_tables_compile_and_routes_use_jsonb():
    assert set(Base.metadata.tables) == {
        "developers",
        "subscription_plans",
        "api_keys",
        "api_routes",
        "request_logs",
    }
    for table in Base.metadata.sorted_tables:
        assert "CREATE TABLE" in str(CreateTable(table).compile(dialect=postgresql.dialect()))
    assert "JSONB" in str(CreateTable(ApiRoute.__table__).compile(dialect=postgresql.dialect()))


def test_relational_roundtrip_and_defaults(model_session):
    session = model_session
    assert len(inspect(session.bind).get_table_names()) == 5
    session.add(
        RequestLog(
            correlation_id="00000000-0000-4000-8000-000000000000",
            api_key_id=1,
            route_id=1,
            method="GET",
            path="/v1/catalog/items",
            status_code=200,
            latency_ms=12.5,
        )
    )
    session.commit()
    assert session.get(Developer, 1).role == "DEVELOPER"
    assert session.get(Developer, 1).created_at is not None
    assert not session.get(ApiKey, 1).is_revoked
    assert session.get(ApiRoute, 1).transform_rules == {"mask_response_fields": ["supplier_secret"]}
    assert session.scalar(select(RequestLog.latency_ms)) == 12.5


@pytest.mark.parametrize(
    "model,values",
    [
        (Developer, {"email": "model@example.com", "password_hash": "duplicate"}),
        (Developer, {"email": "invalid@example.com", "password_hash": "x", "role": "SUPERUSER"}),
        (SubscriptionPlan, {"name": "BAD", "rate_limit_per_min": 0, "monthly_quota": 1}),
        (SubscriptionPlan, {"name": "BAD", "rate_limit_per_min": 1, "monthly_quota": 0}),
        (ApiRoute, {"prefix": "/v1/catalog", "target_url": "http://duplicate"}),
        (
            ApiRoute,
            {"prefix": "/v1/negative", "target_url": "http://negative", "cache_ttl_sec": -1},
        ),
        (
            ApiKey,
            {"developer_id": 1, "plan_id": 1, "key_prefix": "th_live_00", "key_hash": "0" * 64},
        ),
        (
            ApiKey,
            {"developer_id": 99999, "plan_id": 1, "key_prefix": "th_live_11", "key_hash": "1" * 64},
        ),
        (
            ApiKey,
            {"developer_id": 1, "plan_id": 99999, "key_prefix": "th_live_22", "key_hash": "2" * 64},
        ),
        (
            RequestLog,
            {
                "correlation_id": "invalid-status",
                "method": "GET",
                "path": "/",
                "status_code": 999,
                "latency_ms": 0,
            },
        ),
        (
            RequestLog,
            {
                "correlation_id": "invalid-latency",
                "method": "GET",
                "path": "/",
                "status_code": 200,
                "latency_ms": -1,
            },
        ),
    ],
)
def test_database_rejects_invalid_rows(model_session, model, values):
    model_session.add(model(**values))
    with pytest.raises(IntegrityError):
        model_session.commit()
    model_session.rollback()
