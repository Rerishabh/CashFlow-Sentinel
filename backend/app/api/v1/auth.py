from datetime import datetime, timezone

from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.auth_deps import get_current_token_payload, get_current_user
from app.core.config import get_settings
from app.core.exceptions import AppError
from app.core.logging import get_logger
from app.core.rbac import get_role_permissions
from app.core.security import TokenPayload, create_access_token, verify_password
from app.database.session import get_db
from app.models.user import RevokedToken, User
from app.schemas.auth import CurrentUserRead, LoginRequest, LoginResponse, LogoutResponse

router = APIRouter(prefix="/auth", tags=["Authentication"])
logger = get_logger(__name__)


def _to_current_user(user: User) -> CurrentUserRead:
    return CurrentUserRead(
        user_id=user.user_id,
        full_name=user.full_name,
        email=user.email,
        role=user.role,  # type: ignore[arg-type]
        is_active=user.is_active,
        created_at=user.created_at,
        updated_at=user.updated_at,
        permissions=get_role_permissions(user.role),
    )


@router.post("/login", response_model=LoginResponse, summary="Authenticate user and issue token")
def login(payload: LoginRequest, db: Session = Depends(get_db)) -> LoginResponse:
    normalized_email = payload.email.strip().lower()
    user = db.scalar(select(User).where(User.email == normalized_email))

    if user is None or not verify_password(payload.password, user.password_hash):
        logger.warning("Failed login attempt for email=%s", normalized_email)
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="invalid_credentials",
            message="Invalid email or password.",
        )

    if not user.is_active:
        logger.warning("Inactive user login blocked for user_id=%s", user.user_id)
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="inactive_user",
            message="User account is inactive.",
        )

    settings = get_settings()
    token, _, expires_at = create_access_token(
        user_id=user.user_id,
        role=user.role,
        secret_key=settings.auth_secret_key,
        expires_minutes=settings.auth_access_token_expire_minutes,
    )
    logger.info("User logged in: user_id=%s role=%s", user.user_id, user.role)
    return LoginResponse(
        access_token=token,
        expires_at=expires_at,
        user=_to_current_user(user),
    )


@router.get("/me", response_model=CurrentUserRead, summary="Get current authenticated user")
def get_me(current_user: User = Depends(get_current_user)) -> CurrentUserRead:
    return _to_current_user(current_user)


@router.post("/logout", response_model=LogoutResponse, summary="Revoke current session token")
def logout(
    token_payload: TokenPayload = Depends(get_current_token_payload),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> LogoutResponse:
    existing = db.scalar(select(RevokedToken).where(RevokedToken.jti == token_payload.jti))
    if existing is None:
        db.add(
            RevokedToken(
                jti=token_payload.jti,
                expires_at=datetime.fromtimestamp(token_payload.exp, tz=timezone.utc),
            )
        )
        db.commit()
    logger.info("User logged out: user_id=%s", current_user.user_id)
    return LogoutResponse(message="Successfully logged out.")
