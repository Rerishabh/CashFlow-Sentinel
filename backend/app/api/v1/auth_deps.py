from typing import Callable

from fastapi import Depends, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import AppError
from app.core.rbac import has_permission
from app.core.security import TokenError, TokenPayload, decode_access_token
from app.database.session import get_db
from app.models.user import RevokedToken, User

_bearer_scheme = HTTPBearer(auto_error=False)


def _extract_token_payload(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> TokenPayload:
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="authentication_required",
            message="Authentication credentials were not provided.",
        )
    settings = get_settings()
    try:
        return decode_access_token(credentials.credentials, settings.auth_secret_key)
    except TokenError as exc:
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code=exc.code,
            message=exc.message,
        ) from exc


def get_current_token_payload(
    payload: TokenPayload = Depends(_extract_token_payload),
) -> TokenPayload:
    """Return validated token payload (used by logout)."""
    return payload


def get_current_user(
    payload: TokenPayload = Depends(_extract_token_payload),
    db: Session = Depends(get_db),
) -> User:
    """Resolve and validate the current active User from a bearer token."""
    revoked = db.scalar(select(RevokedToken).where(RevokedToken.jti == payload.jti))
    if revoked is not None:
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="token_revoked",
            message="Session has been logged out. Please sign in again.",
        )

    user = db.scalar(select(User).where(User.user_id == payload.sub))
    if user is None:
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="invalid_token",
            message="Authenticated user account does not exist.",
        )

    if not user.is_active:
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="inactive_user",
            message="User account is inactive.",
        )

    return user


def require_permission(permission: str) -> Callable[[User], User]:
    """Dependency factory enforcing server-side RBAC permission checks."""

    def _dependency(current_user: User = Depends(get_current_user)) -> User:
        if not has_permission(current_user.role, permission):
            raise AppError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="forbidden",
                message=f"Role '{current_user.role}' does not have permission '{permission}'.",
            )
        return current_user

    return _dependency
