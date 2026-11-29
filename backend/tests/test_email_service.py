import pytest

from app.core.config import Settings
from app.services import email_service


def _settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "environment": "test",
        "smtp_host": "smtp.test.local",
        "smtp_port": 587,
        "smtp_username": "test-user",
        "smtp_password": "test-password",
        "smtp_from_email": "no-reply@example.test",
        "smtp_from_name": "MedDataHub",
        "frontend_url": "https://app.example.test",
        "password_reset_token_expire_minutes": 15,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


class FakeSMTP:
    def __init__(self, host: str, port: int, timeout: float | None = None) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self.started_tls = False
        self.sent_ehlo = False
        self.login_args: tuple[str, str] | None = None
        self.messages: list[object] = []

    def __enter__(self) -> "FakeSMTP":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def starttls(self) -> None:
        self.started_tls = True

    def ehlo(self) -> None:
        self.sent_ehlo = True

    def login(self, username: str, password: str) -> None:
        self.login_args = (username, password)

    def send_message(self, message: object) -> None:
        self.messages.append(message)


def test_send_password_reset_link_uses_starttls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created: list[FakeSMTP] = []

    def factory(host: str, port: int, timeout: float | None = None) -> FakeSMTP:
        client = FakeSMTP(host, port, timeout)
        created.append(client)
        return client

    monkeypatch.setattr(email_service.smtplib, "SMTP", factory)
    settings = _settings()
    token = "reset-token_123"

    email_service.send_password_reset_link(settings=settings, to_email="user@example.test", token=token)

    assert len(created) == 1
    client = created[0]
    assert client.host == "smtp.test.local"
    assert client.port == 587
    assert client.started_tls is True
    assert client.sent_ehlo is True
    assert client.login_args == ("test-user", "test-password")
    assert len(client.messages) == 1
    message = client.messages[0]
    body = message.as_string()
    assert "Reset your MedDataHub password" in body
    assert "https://app.example.test/reset-password?token=reset-token_123" in body
    assert "expires in 15 minutes" in body
    assert "test-password" not in body


def test_send_password_reset_link_can_use_implicit_ssl(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created: list[FakeSMTP] = []

    def factory(host: str, port: int, timeout: float | None = None) -> FakeSMTP:
        client = FakeSMTP(host, port, timeout)
        created.append(client)
        return client

    monkeypatch.setattr(email_service.smtplib, "SMTP_SSL", factory)
    monkeypatch.setattr(
        email_service.smtplib,
        "SMTP",
        lambda *args, **kwargs: pytest.fail("SMTP must not be used in SSL mode"),
    )
    settings = _settings(smtp_port=465, smtp_use_tls=False, smtp_use_ssl=True)

    email_service.send_password_reset_link(
        settings=settings, to_email="user@example.test", token="token_123"
    )

    assert len(created) == 1
    assert created[0].started_tls is False
    assert created[0].messages


def test_validate_smtp_configuration_rejects_conflicting_security_modes() -> None:
    settings = _settings(smtp_use_ssl=True)

    with pytest.raises(RuntimeError, match="STARTTLS and SSL"):
        email_service.validate_smtp_configuration(settings=settings)


def test_validate_smtp_configuration_rejects_unconfigured_provider() -> None:
    settings = _settings(smtp_host="", smtp_username="", smtp_password="")

    with pytest.raises(RuntimeError, match="not configured"):
        email_service.validate_smtp_configuration(settings=settings)


def test_build_reset_url_encodes_token() -> None:
    url = email_service.build_reset_url(settings=_settings(), token="a/b+c=d")

    assert url == "https://app.example.test/reset-password?token=a%2Fb%2Bc%3Dd"
