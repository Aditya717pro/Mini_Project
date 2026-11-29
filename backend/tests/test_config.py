import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_cors_origins_accept_comma_separated_env_value() -> None:
    settings = Settings(
        environment="test",
        cors_origins="http://localhost:5173, http://127.0.0.1:5173",
    )

    assert settings.cors_origins == [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]


def test_cors_origins_accept_comma_separated_process_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CORS_ORIGINS", "http://example.test,http://api.test")

    settings = Settings(_env_file=None, environment="test")

    assert settings.cors_origins == ["http://example.test", "http://api.test"]


def test_api_prefix_is_normalized() -> None:
    settings = Settings(environment="test", api_v1_prefix="/api/v2/")

    assert settings.api_v1_prefix == "/api/v2"


def test_api_prefix_must_start_with_slash() -> None:
    with pytest.raises(ValidationError):
        Settings(environment="test", api_v1_prefix="api/v1")


def test_synthmed_stale_job_recovery_defaults() -> None:
    settings = Settings(environment="test")

    assert settings.synthmed_stale_job_recovery_enabled is True
    assert settings.synthmed_stale_job_after_seconds == 0


def test_synthmed_stale_job_after_seconds_must_not_be_negative() -> None:
    with pytest.raises(ValidationError):
        Settings(environment="test", synthmed_stale_job_after_seconds=-1)


def test_smtp_username_env_alias_is_supported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SMTP_USERNAME", "alias-user")
    monkeypatch.delenv("SMTP_USER", raising=False)

    settings = Settings(_env_file=None, environment="test")

    assert settings.smtp_user == "alias-user"


def test_smtp_is_configured_is_fail_closed() -> None:
    assert Settings(environment="test", smtp_host="").smtp_is_configured is False
    assert (
        Settings(
            environment="test",
            smtp_host="smtp.test.local",
            smtp_username="user",
            smtp_password="",
        ).smtp_is_configured
        is False
    )
    assert (
        Settings(
            environment="test",
            smtp_host="smtp.test.local",
            smtp_username="user",
            smtp_password="secret",
        ).smtp_is_configured
        is True
    )


def test_sms_is_configured_is_fail_closed() -> None:
    assert Settings(environment="test", sms_api_url="").sms_is_configured is False
    assert Settings(environment="test", sms_api_url="sms.test.local/send").sms_is_configured is False
    assert Settings(environment="test", sms_api_url="https://sms.test.local/send").sms_is_configured is True


def test_password_reset_preview_is_development_only() -> None:
    assert Settings(environment="development").password_reset_preview_enabled is True
    assert Settings(environment="test").password_reset_preview_enabled is False
    assert (
        Settings(environment="development", password_reset_dev_preview=False).password_reset_preview_enabled
        is False
    )


def test_frontend_url_is_normalized() -> None:
    settings = Settings(environment="test", frontend_url="  https://app.example.test/path/  ")

    assert settings.frontend_url == "https://app.example.test/path"


def test_frontend_url_must_be_absolute() -> None:
    with pytest.raises(ValidationError):
        Settings(environment="test", frontend_url="app.example.test/reset-password")


def test_frontend_url_requires_https_in_production() -> None:
    with pytest.raises(ValidationError, match="HTTPS"):
        Settings(
            environment="production",
            secret_key="a-strong-production-secret",
            frontend_url="http://app.example.test",
        )


def test_password_reset_token_expiry_bounds() -> None:
    assert Settings(environment="test").password_reset_token_expire_minutes == 15
    with pytest.raises(ValidationError):
        Settings(environment="test", password_reset_token_expire_minutes=0)
    with pytest.raises(ValidationError):
        Settings(environment="test", password_reset_token_expire_minutes=1441)
