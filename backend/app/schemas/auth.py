from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.core.rbac import RoleName


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=255)


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: str
    full_name: str
    email: str
    role: RoleName
    is_active: bool
    created_at: datetime
    updated_at: datetime


class CurrentUserRead(UserRead):
    permissions: list[str]


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_at: datetime
    user: CurrentUserRead


class LogoutResponse(BaseModel):
    message: str


class UserCreateRequest(BaseModel):
    full_name: str = Field(min_length=2, max_length=150)
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=8, max_length=255)
    role: RoleName
    is_active: bool = True


class UserUpdateRequest(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=150)
    email: str | None = Field(default=None, min_length=3, max_length=255)
    role: RoleName | None = None
    password: str | None = Field(default=None, min_length=8, max_length=255)


class UserStatusUpdateRequest(BaseModel):
    is_active: bool
