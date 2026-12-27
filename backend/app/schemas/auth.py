from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.enums import UserRole

EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
PHONE_PATTERN = r"^\+?[1-9]\d{6,14}$"
# New passwords are capped at 6 characters. Login and current_password keep the
# wider 1-128 range so accounts created under earlier rules remain usable.
PASSWORD_MIN_LENGTH = 1
PASSWORD_MAX_LENGTH = 6
LEGACY_PASSWORD_MAX_LENGTH = 128


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    public_user_id: str
    email: str
    phone_number: str | None = None
    full_name: str
    bio: str = ""
    role: UserRole
    organisation: str
    title: str
    is_active: bool


class RegisterRequest(BaseModel):
    email: str = Field(pattern=EMAIL_PATTERN, max_length=320)
    phone_number: str | None = Field(default=None, pattern=PHONE_PATTERN, max_length=32)
    password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)
    full_name: str = Field(min_length=2, max_length=200)
    bio: str = Field(default="", max_length=300)
    organisation: str = Field(default="Independent", max_length=200)
    title: str = Field(default="Researcher", max_length=120)
    role: UserRole = UserRole.CONTRIBUTOR


class LoginRequest(BaseModel):
    email: str = Field(pattern=EMAIL_PATTERN, max_length=320)
    password: str = Field(min_length=1, max_length=LEGACY_PASSWORD_MAX_LENGTH)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserResponse


class RoleUpdateRequest(BaseModel):
    role: UserRole


class ProfileUpdateRequest(BaseModel):
    full_name: str = Field(min_length=2, max_length=200)
    phone_number: str | None = Field(default=None, pattern=PHONE_PATTERN, max_length=32)
    bio: str = Field(default="", max_length=300)
    organisation: str = Field(default="Independent", max_length=200)
    title: str = Field(default="Researcher", max_length=120)


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=LEGACY_PASSWORD_MAX_LENGTH)
    new_password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)


class ForgotPasswordRequest(BaseModel):
    channel: Literal["email", "sms"] = "email"
    delivery: Literal["link", "code"] | None = None
    email: str | None = Field(default=None, pattern=EMAIL_PATTERN, max_length=320)
    phone_number: str | None = Field(default=None, pattern=PHONE_PATTERN, max_length=32)

    @model_validator(mode="after")
    def require_matching_identifier(self) -> "ForgotPasswordRequest":
        if self.delivery is None:
            self.delivery = "link" if self.channel == "email" else "code"
        if self.channel == "sms" and self.delivery != "code":
            raise ValueError("The SMS channel only supports code delivery")
        if self.channel == "email" and not self.email:
            raise ValueError("Email is required when the email channel is selected")
        if self.channel == "sms" and not self.phone_number:
            raise ValueError("Phone number is required when the SMS channel is selected")
        return self


class ForgotPasswordResponse(BaseModel):
    message: str
    preview_code: str | None = None
    preview_url: str | None = None


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    new_password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)


class EmailTestRequest(BaseModel):
    email: str = Field(pattern=EMAIL_PATTERN, max_length=320)


class EmailTestResponse(BaseModel):
    message: str


class VerifyOtpRequest(BaseModel):
    channel: Literal["email", "sms"] = "email"
    email: str | None = Field(default=None, pattern=EMAIL_PATTERN, max_length=320)
    phone_number: str | None = Field(default=None, pattern=PHONE_PATTERN, max_length=32)
    otp: str = Field(pattern=r"^\d{6}$")
    new_password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)

    @model_validator(mode="after")
    def require_matching_identifier(self) -> "VerifyOtpRequest":
        if self.channel == "email" and not self.email:
            raise ValueError("Email is required when the email channel is selected")
        if self.channel == "sms" and not self.phone_number:
            raise ValueError("Phone number is required when the SMS channel is selected")
        return self
