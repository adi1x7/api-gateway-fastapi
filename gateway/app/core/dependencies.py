from typing import Annotated

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError
from sqlalchemy.ext.asyncio import AsyncSession

from gateway.app.core.database import get_session
from gateway.app.core.security import decode_access_token
from gateway.app.models import Developer

bearer = HTTPBearer(auto_error=False)
Session = Annotated[AsyncSession, Depends(get_session)]


async def current_developer(
    request: Request,
    session: Session,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> Developer:
    unauthorized = HTTPException(
        status_code=401,
        detail="Invalid or missing portal token",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None:
        raise unauthorized
    try:
        developer_id = decode_access_token(credentials.credentials, request.app.state.settings)
    except (JWTError, ValueError, TypeError):
        raise unauthorized from None
    developer = await session.get(Developer, developer_id)
    if developer is None:
        raise unauthorized
    return developer


DeveloperUser = Annotated[Developer, Depends(current_developer)]


async def require_admin(developer: DeveloperUser) -> Developer:
    # Never trust a role claim supplied in a token or registration payload.
    if developer.role != "ADMIN":
        raise HTTPException(status_code=403, detail="Administrator role required")
    return developer


AdminUser = Annotated[Developer, Depends(require_admin)]
