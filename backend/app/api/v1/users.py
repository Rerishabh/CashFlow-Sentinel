from uuid import uuid4

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.api.v1.auth_deps import require_permission
from app.api.v1.helpers import paginate_query
from app.core.exceptions import AppError
from app.core.logging import get_logger
from app.core.rbac import PERM_MANAGE_USERS
from app.core.security import hash_password
from app.database.session import get_db
from app.models.user import User
from app.schemas.auth import (
    UserCreateRequest,
    UserRead,
    UserStatusUpdateRequest,
    UserUpdateRequest,
)
from app.schemas.common import PaginatedResponse

router = APIRouter(prefix="/users", tags=["User Management"])
logger = get_logger(__name__)


def _acquire_admin_mutation_lock(db: Session) -> None:
    """Serialize concurrent admin role/status mutations to prevent last-admin lockout."""
    dialect = db.bind.dialect.name if db.bind is not None else ""
    if dialect == "sqlite":
        if db.in_transaction():
            db.commit()
        db.execute(text("BEGIN IMMEDIATE"))
    else:
        db.scalars(
            select(User)
            .where(User.role == "OPS_ADMIN", User.is_active.is_(True))
            .with_for_update()
        ).all()


def _active_admin_count(db: Session) -> int:
    return int(
        db.scalar(
            select(func.count(User.id)).where(
                User.role == "OPS_ADMIN",
                User.is_active.is_(True),
            )
        )
        or 0
    )


def _get_user_by_user_id_or_404(db: Session, user_id: str) -> User:
    user = db.scalar(select(User).where(User.user_id == user_id))
    if user is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="not_found",
            message=f"User '{user_id}' was not found.",
        )
    return user


@router.get(
    "",
    response_model=PaginatedResponse[UserRead],
    summary="List users (OPS_ADMIN only)",
)
def list_users(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    role: str | None = Query(None),
    is_active: bool | None = Query(None),
    _: User = Depends(require_permission(PERM_MANAGE_USERS)),
    db: Session = Depends(get_db),
) -> PaginatedResponse[UserRead]:
    stmt = select(User)
    if role is not None:
        stmt = stmt.where(User.role == role)
    if is_active is not None:
        stmt = stmt.where(User.is_active.is_(is_active))
    items, total = paginate_query(db, User, stmt, page, page_size)
    return PaginatedResponse[UserRead].create(
        items=[UserRead.model_validate(item) for item in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post(
    "",
    response_model=UserRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create a user account (OPS_ADMIN only)",
)
def create_user(
    payload: UserCreateRequest,
    admin_user: User = Depends(require_permission(PERM_MANAGE_USERS)),
    db: Session = Depends(get_db),
) -> UserRead:
    normalized_email = payload.email.strip().lower()
    if db.scalar(select(User).where(User.email == normalized_email)) is not None:
        raise AppError(
            status_code=status.HTTP_409_CONFLICT,
            code="email_already_exists",
            message=f"A user with email '{normalized_email}' already exists.",
        )

    try:
        pw_hash = hash_password(payload.password)
    except ValueError as exc:
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="invalid_password",
            message=str(exc),
        ) from exc

    user = User(
        user_id=f"USR-{uuid4().hex[:8].upper()}",
        full_name=payload.full_name.strip(),
        email=normalized_email,
        password_hash=pw_hash,
        role=payload.role,
        is_active=payload.is_active,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    logger.info("User created: user_id=%s role=%s by=%s", user.user_id, user.role, admin_user.user_id)
    return UserRead.model_validate(user)


@router.get(
    "/{user_id}",
    response_model=UserRead,
    summary="Get user by user_id (OPS_ADMIN only)",
)
def get_user(
    user_id: str,
    _: User = Depends(require_permission(PERM_MANAGE_USERS)),
    db: Session = Depends(get_db),
) -> UserRead:
    user = _get_user_by_user_id_or_404(db, user_id)
    return UserRead.model_validate(user)


@router.patch(
    "/{user_id}",
    response_model=UserRead,
    summary="Update user profile or role (OPS_ADMIN only)",
)
def update_user(
    user_id: str,
    payload: UserUpdateRequest,
    admin_user: User = Depends(require_permission(PERM_MANAGE_USERS)),
    db: Session = Depends(get_db),
) -> UserRead:
    if payload.role is not None:
        _acquire_admin_mutation_lock(db)
    user = _get_user_by_user_id_or_404(db, user_id)

    if payload.email is not None:
        normalized_email = payload.email.strip().lower()
        existing = db.scalar(
            select(User).where(User.email == normalized_email, User.id != user.id)
        )
        if existing is not None:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="email_already_exists",
                message=f"A user with email '{normalized_email}' already exists.",
            )
        user.email = normalized_email

    if payload.full_name is not None:
        user.full_name = payload.full_name.strip()

    if payload.role is not None and payload.role != user.role:
        if user.role == "OPS_ADMIN" and user.is_active and _active_admin_count(db) <= 1:
            raise AppError(
                status_code=status.HTTP_400_BAD_REQUEST,
                code="last_admin_lockout_forbidden",
                message="Cannot change role of the last active OPS_ADMIN.",
            )
        user.role = payload.role

    if payload.password is not None:
        try:
            user.password_hash = hash_password(payload.password)
        except ValueError as exc:
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="invalid_password",
                message=str(exc),
            ) from exc

    db.commit()
    db.refresh(user)
    logger.info("User updated: user_id=%s by=%s", user.user_id, admin_user.user_id)
    return UserRead.model_validate(user)


@router.patch(
    "/{user_id}/status",
    response_model=UserRead,
    summary="Activate or deactivate a user (OPS_ADMIN only)",
)
def update_user_status(
    user_id: str,
    payload: UserStatusUpdateRequest,
    admin_user: User = Depends(require_permission(PERM_MANAGE_USERS)),
    db: Session = Depends(get_db),
) -> UserRead:
    _acquire_admin_mutation_lock(db)
    user = _get_user_by_user_id_or_404(db, user_id)

    if not payload.is_active:
        if user.id == admin_user.id:
            raise AppError(
                status_code=status.HTTP_400_BAD_REQUEST,
                code="self_deactivation_forbidden",
                message="Administrators cannot deactivate their own account.",
            )
        if user.role == "OPS_ADMIN" and user.is_active and _active_admin_count(db) <= 1:
            raise AppError(
                status_code=status.HTTP_400_BAD_REQUEST,
                code="last_admin_lockout_forbidden",
                message="Cannot deactivate the last active OPS_ADMIN.",
            )

    user.is_active = payload.is_active
    db.commit()
    db.refresh(user)
    logger.info(
        "User status updated: user_id=%s is_active=%s by=%s",
        user.user_id,
        user.is_active,
        admin_user.user_id,
    )
    return UserRead.model_validate(user)
