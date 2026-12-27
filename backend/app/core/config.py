from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlparse

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Application settings loaded from environment variables and backend/.env."""

    model_config = SettingsConfigDict(
        env_file=BACKEND_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        populate_by_name=True,
    )

    app_name: str = "MedDataHub API"
    app_version: str = "0.2.0"
    environment: Literal["development", "test", "staging", "production"] = "development"
    debug: bool = False
    api_v1_prefix: str = "/api/v1"
    frontend_url: str = "http://localhost:5173"

    secret_key: str = "dev-only-insecure-secret-change-via-SECRET_KEY"
    access_token_expire_minutes: int = 60
    allow_registration: bool = True
    password_reset_dev_preview: bool = True

    mail_provider: Literal["smtp"] = "smtp"
    smtp_host: str = ""
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_user: str = Field(
        default="",
        validation_alias=AliasChoices("SMTP_USERNAME", "SMTP_USER", "smtp_user", "smtp_username"),
    )
    smtp_password: str = ""
    smtp_from_email: str = "no-reply@meddatahub.local"
    smtp_from_name: str = "MedDataHub"
    smtp_use_tls: bool = True
    smtp_use_ssl: bool = False
    sms_provider: Literal["webhook", "msg91", "twilio"] = "webhook"
    sms_api_url: str = ""
    sms_api_key: str = ""
    msg91_auth_key: str = ""
    msg91_template_id: str = ""
    msg91_sender_id: str = ""
    msg91_api_url: str = "https://control.msg91.com/api/v5/otp"
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_from_number: str = ""
    twilio_messaging_service_sid: str = ""
    password_reset_token_expire_minutes: int = Field(default=15, ge=1, le=1440)
    otp_ttl_seconds: int = 300
    otp_max_attempts: int = 5
    otp_request_cooldown_seconds: int = 60

    database_url: str = "sqlite:///./meddatahub.db"
    database_connect_timeout: int = 5
    sql_echo: bool = False

    cors_origins: Annotated[list[str], NoDecode] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]

    max_upload_bytes: int = 25 * 1024 * 1024
    etl_process_inline: bool = False
    raw_storage_dir: Path = BACKEND_ROOT / "storage" / "raw"
    processed_storage_dir: Path = BACKEND_ROOT / "storage" / "processed"
    synthmed_storage_dir: Path = BACKEND_ROOT / "storage" / "synthmed"
    synthmed_ctgan_default_epochs: int = Field(default=20, ge=1, le=200)
    synthmed_ctgan_max_epochs: int = Field(default=200, ge=1, le=10000)
    synthmed_ctgan_default_batch_size: int = Field(default=100, ge=11, le=10000)
    synthmed_ctgan_max_records: int = Field(default=200000, ge=1, le=1000000)
    synthmed_generation_chunk_size: int = Field(default=5000, ge=500, le=50000)
    synthmed_generation_worker_count: int = Field(default=1, ge=1, le=8)
    synthmed_generation_inline: bool = False
    synthmed_stale_job_recovery_enabled: bool = True
    synthmed_stale_job_after_seconds: int = Field(default=0, ge=0)
    synthmed_resume_queued_on_startup: bool = False

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    @property
    def smtp_is_configured(self) -> bool:
        host = self.smtp_host.strip()
        sender = self.smtp_from_email.strip()
        username = self.smtp_user.strip()
        password = self.smtp_password.strip()
        credentials_valid = (not username and not password) or bool(username and password)
        return bool(host and sender and 1 <= self.smtp_port <= 65535) and credentials_valid

    @property
    def sms_is_configured(self) -> bool:
        if self.sms_provider == "msg91":
            parsed = urlparse(self.msg91_api_url.strip())
            return bool(
                self.msg91_auth_key.strip()
                and self.msg91_template_id.strip()
                and self.msg91_sender_id.strip()
                and parsed.scheme in {"http", "https"}
                and parsed.netloc
            )
        if self.sms_provider == "twilio":
            return bool(
                self.twilio_account_sid.strip()
                and self.twilio_auth_token.strip()
                and (self.twilio_from_number.strip() or self.twilio_messaging_service_sid.strip())
            )
        parsed = urlparse(self.sms_api_url.strip())
        return parsed.scheme in {"http", "https"} and bool(parsed.netloc)

    @property
    def password_reset_preview_enabled(self) -> bool:
        return self.environment == "development" and self.password_reset_dev_preview

    @field_validator("api_v1_prefix")
    @classmethod
    def normalize_api_prefix(cls, value: str) -> str:
        prefix = value.strip()
        if not prefix.startswith("/"):
            raise ValueError("API_V1_PREFIX must start with '/'")
        return prefix.rstrip("/") or "/"

    @field_validator("frontend_url")
    @classmethod
    def normalize_frontend_url(cls, value: str, info) -> str:
        parsed = urlparse(value.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("FRONTEND_URL must be an absolute http(s) URL")
        if info.data.get("environment") == "production" and parsed.scheme != "https":
            raise ValueError("FRONTEND_URL must use HTTPS in production")
        return value.strip().rstrip("/")

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @field_validator("secret_key")
    @classmethod
    def validate_secret_key(cls, value: str, info) -> str:
        environment = info.data.get("environment")
        if environment == "production" and (
            not value.strip() or value.startswith("dev-only-insecure-secret")
        ):
            raise ValueError("SECRET_KEY must be set to a strong value in production")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
