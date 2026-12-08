"""Background request logging owns a fresh session and cannot fail the response."""

import logging

from gateway.app.models import RequestLog

logger = logging.getLogger("gateway.telemetry")


async def record_request(session_factory, values: dict) -> None:
    try:
        async with session_factory() as session:
            session.add(RequestLog(**values))
            await session.commit()
    except Exception:
        logger.exception("Request telemetry could not be persisted")
