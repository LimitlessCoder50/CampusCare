"""Authentication, OTP registration, Google sync, invite activation, and reset schemas."""

from typing import Literal
from pydantic import BaseModel, EmailStr, Field, computed_field, field_validator

from app.schemas.common import format_display_name

PortalRole = Literal["user", "maintenance", "admin"]


def _strip_required(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("This field cannot be blank.")
    return cleaned


def _strip_optional(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


class CategoryBadge(BaseModel):
    id: int
    name: str
    is_primary: bool = True


class ActorProfileResponse(BaseModel):
    id: str
    role: PortalRole
    email: str
    first_name: str
    middle_name: str | None = None
    last_name: str
    school_id: str | None = None
    profile_completed: bool | None = None
    department: str | None = None
    phone_number: str | None = None
    is_available: bool | None = None
    specialties: list[CategoryBadge] = Field(default_factory=list)
    is_active: bool = True

    @computed_field
    @property
    def display_name(self) -> str:
        return format_display_name(self.first_name, self.middle_name, self.last_name)


class AuthSessionResponse(BaseModel):
    access_token: str
    refresh_token: str | None = None
    token_type: str = "bearer"
    expires_in: int | None = None
    role: PortalRole
    requires_school_id: bool = False
    profile: ActorProfileResponse


class PortalLoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1)
    portal_role: PortalRole
    remember_me: bool = False


class RefreshSessionRequest(BaseModel):
    refresh_token: str | None = None
    portal_role: PortalRole | None = None


class RegisterInitRequest(BaseModel):
    first_name: str = Field(min_length=1, max_length=100)
    middle_name: str | None = Field(default=None, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    school_id: str = Field(min_length=1, max_length=50)
    email: EmailStr
    password: str = Field(min_length=6, max_length=128)

    @field_validator("first_name", "last_name", "school_id")
    @classmethod
    def _clean_req(cls, value: str) -> str:
        return _strip_required(value)

    @field_validator("middle_name")
    @classmethod
    def _clean_opt(cls, value: str | None) -> str | None:
        return _strip_optional(value)


class RegisterInitResponse(BaseModel):
    message: str
    email: str
    expires_in_seconds: int
    cooldown_seconds: int


class RegisterVerifyOtpRequest(BaseModel):
    email: EmailStr
    otp: str = Field(pattern=r"^\d{6}$")


class RegisterResendOtpRequest(BaseModel):
    email: EmailStr


class GoogleSyncRequest(BaseModel):
    access_token: str = Field(min_length=1)
    refresh_token: str | None = None


class CompleteSchoolIdRequest(BaseModel):
    school_id: str = Field(min_length=1, max_length=50)

    @field_validator("school_id")
    @classmethod
    def _clean_school_id(cls, value: str) -> str:
        return _strip_required(value)


class UserNameUpdateRequest(BaseModel):
    first_name: str = Field(min_length=1, max_length=100)
    middle_name: str | None = Field(default=None, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)

    @field_validator("first_name", "last_name")
    @classmethod
    def _clean_req_name(cls, value: str) -> str:
        return _strip_required(value)

    @field_validator("middle_name")
    @classmethod
    def _clean_opt_name(cls, value: str | None) -> str | None:
        return _strip_optional(value)


class ForgotPasswordRequest(BaseModel):
    email: EmailStr
    portal_role: PortalRole


class ResetPasswordVerifyResponse(BaseModel):
    valid: bool
    email: str
    role: PortalRole
    redirect_login_path: str


class ResetPasswordConfirmRequest(BaseModel):
    token: str = Field(min_length=10)
    new_password: str = Field(min_length=8, max_length=128)


class ResetPasswordConfirmResponse(BaseModel):
    message: str
    role: PortalRole
    redirect_login_path: str


class MaintenanceInviteVerifyResponse(BaseModel):
    valid: bool
    email: str
    department: str | None = None
    assigned_categories: list[CategoryBadge]


class MaintenanceActivateRequest(BaseModel):
    token: str = Field(min_length=10)
    first_name: str = Field(min_length=1, max_length=100)
    middle_name: str | None = Field(default=None, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    phone_number: str | None = Field(default=None, max_length=30)
    department: str | None = Field(default=None, max_length=100)
    password: str = Field(min_length=8, max_length=128)

    @field_validator("first_name", "last_name")
    @classmethod
    def _clean_req(cls, value: str) -> str:
        return _strip_required(value)

    @field_validator("middle_name", "phone_number", "department")
    @classmethod
    def _clean_opt(cls, value: str | None) -> str | None:
        return _strip_optional(value)

