import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.user import Role

USERNAME_PATTERN = r"^[a-z0-9][a-z0-9._-]{1,63}$"


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class Library(BaseModel):
    owner_id: uuid.UUID
    display_name: str
    can_edit: bool


class Me(BaseModel):
    id: uuid.UUID
    username: str
    display_name: str
    role: Role
    libraries: list[Library]


class PasswordChange(BaseModel):
    current_password: str = Field(max_length=256)
    new_password: str = Field(max_length=256)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    username: str
    display_name: str
    role: Role
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None


class UserCreate(BaseModel):
    username: str = Field(pattern=USERNAME_PATTERN)
    display_name: str = Field(min_length=1, max_length=128)
    role: Role = Role.member
    password: str = Field(max_length=256)

    @field_validator("username", mode="before")
    @classmethod
    def lower(cls, v):
        return v.strip().lower() if isinstance(v, str) else v


class UserUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=128)
    role: Role | None = None
    is_active: bool | None = None


class PasswordReset(BaseModel):
    new_password: str = Field(max_length=256)


class ShareCreate(BaseModel):
    username: str = Field(min_length=1, max_length=64)


class ShareOut(BaseModel):
    user_id: uuid.UUID
    username: str
    display_name: str
    created_at: datetime


class Shares(BaseModel):
    # People who can read my library.
    granted: list[ShareOut]
    # Libraries I can read.
    received: list[ShareOut]


class AuditOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    at: datetime
    actor_id: uuid.UUID | None
    actor_username: str | None = None
    action: str
    target_type: str | None
    target_id: str | None
    ip: str | None
    detail: dict | None
    success: bool


class AuditPage(BaseModel):
    events: list[AuditOut]
    next_before: int | None
