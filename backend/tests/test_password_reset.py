from urllib.parse import parse_qs, urlparse

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.routes import auth as auth_routes
from app.models import AuditLog, PasswordResetOTP, PasswordResetToken, User
from app.models.enums import UserRole


@pytest.fixture()
def sent_otps(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    captured: list[str] = []
    monkeypatch.setattr(
        auth_routes,
        "send_password_reset_email",
        lambda *, settings, to_email, otp: captured.append(otp),
    )
    return captured


@pytest.fixture()
def sent_links(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    captured: list[str] = []
    monkeypatch.setattr(
        auth_routes,
        "send_password_reset_link",
        lambda *, settings, to_email, token: captured.append(token),
    )
    return captured


@pytest.fixture()
def sent_sms(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    captured: list[tuple[str, str]] = []
    monkeypatch.setattr(
        auth_routes,
        "send_password_reset_sms",
        lambda *, settings, to_number, otp: captured.append((to_number, otp)),
    )
    return captured


def register(client: TestClient, email: str = "user@example.com", phone: str | None = None) -> dict:
    payload = {
        "email": email,
        "password": "Abc123",
        "full_name": "Test User",
        "organisation": "Test Org",
        "title": "Researcher",
    }
    if phone is not None:
        payload["phone_number"] = phone
    return client.post("/api/v1/auth/register", json=payload).json()


def request_reset(
    client: TestClient, email: str = "user@example.com", delivery: str = "code"
):
    return client.post(
        "/api/v1/auth/forgot-password", json={"email": email, "delivery": delivery}
    )


def request_link_reset(client: TestClient, email: str = "user@example.com"):
    return client.post(
        "/api/v1/auth/forgot-password", json={"email": email, "delivery": "link"}
    )


def request_sms_reset(client: TestClient, phone: str = "+15551234567"):
    return client.post("/api/v1/auth/forgot-password", json={"channel": "sms", "phone_number": phone})


def test_registration_accepts_and_returns_phone(client: TestClient, db_session: Session) -> None:
    response = client.post(
        "/api/v1/auth/register",
        json={
            "email": "phone@example.com",
            "phone_number": "+15551234567",
            "password": "Abc123",
            "full_name": "Phone User",
        },
    )
    assert response.status_code == 201
    assert response.json()["phone_number"] == "+15551234567"


def test_registration_rejects_invalid_phone(client: TestClient, db_session: Session) -> None:
    response = client.post(
        "/api/v1/auth/register",
        json={
            "email": "bad@example.com",
            "phone_number": "12345",
            "password": "Abc123",
            "full_name": "Bad Phone",
        },
    )
    assert response.status_code == 422


def test_otp_reset_flow(client: TestClient, db_session: Session, sent_otps: list[str]) -> None:
    register(client)
    assert request_reset(client).status_code == 202
    assert len(sent_otps) == 1
    otp = sent_otps[0]
    assert len(otp) == 6 and otp.isdigit()

    wrong_otp = "000000" if otp != "000000" else "111111"
    wrong = client.post(
        "/api/v1/auth/forgot-password/verify",
        json={
            "email": "user@example.com",
            "otp": wrong_otp,
            "new_password": "Def456",
        },
    )
    assert wrong.status_code == 400

    correct = client.post(
        "/api/v1/auth/forgot-password/verify",
        json={"email": "user@example.com", "otp": otp, "new_password": "Def456"},
    )
    assert correct.status_code == 204

    assert client.post(
        "/api/v1/auth/login", json={"email": "user@example.com", "password": "Abc123"}
    ).status_code == 401
    assert client.post(
        "/api/v1/auth/login", json={"email": "user@example.com", "password": "Def456"}
    ).status_code == 200


def test_otp_cannot_be_reused(client: TestClient, db_session: Session, sent_otps: list[str]) -> None:
    register(client)
    request_reset(client)
    otp = sent_otps[0]
    payload = {"email": "user@example.com", "otp": otp, "new_password": "Def456"}
    assert client.post("/api/v1/auth/forgot-password/verify", json=payload).status_code == 204
    assert client.post("/api/v1/auth/forgot-password/verify", json=payload).status_code == 400


def test_expired_otp_is_rejected(
    client: TestClient, db_session: Session, sent_otps: list[str], app: FastAPI
) -> None:
    app.state.settings.otp_ttl_seconds = -1
    register(client)
    request_reset(client)
    response = client.post(
        "/api/v1/auth/forgot-password/verify",
        json={"email": "user@example.com", "otp": sent_otps[0], "new_password": "Def456"},
    )
    assert response.status_code == 400


def test_unconfigured_smtp_returns_503_without_creating_otp(
    client: TestClient, db_session: Session, app: FastAPI, sent_otps: list[str]
) -> None:
    app.state.settings.smtp_host = ""
    register(client)

    response = request_reset(client)

    assert response.status_code == 503
    assert response.json()["detail"] == "Password reset email is not configured."
    assert sent_otps == []
    assert db_session.scalars(select(PasswordResetOTP)).all() == []
    assert db_session.scalar(
        select(AuditLog).where(AuditLog.action == "user.password_reset_requested")
    ) is None


def test_otp_is_not_exposed_in_response_or_logs(
    client: TestClient, db_session: Session, sent_otps: list[str], caplog: pytest.LogCaptureFixture
) -> None:
    register(client)
    with caplog.at_level("DEBUG"):
        response = request_reset(client)

    assert response.status_code == 202
    assert response.json() == {"message": "If the email is registered, a password reset code has been requested."}
    assert len(sent_otps) == 1
    assert sent_otps[0] not in response.text
    assert sent_otps[0] not in caplog.text


def test_too_many_attempts(client: TestClient, db_session: Session, sent_otps: list[str], app: FastAPI) -> None:
    app.state.settings.otp_max_attempts = 1
    register(client)
    request_reset(client)
    client.post(
        "/api/v1/auth/forgot-password/verify",
        json={"email": "user@example.com", "otp": "000000", "new_password": "Def456"},
    )
    response = client.post(
        "/api/v1/auth/forgot-password/verify",
        json={"email": "user@example.com", "otp": sent_otps[0], "new_password": "Def456"},
    )
    assert response.status_code == 429


def test_unknown_email_is_generic(client: TestClient, db_session: Session, sent_otps: list[str]) -> None:
    response = request_reset(client, "missing@example.com")
    assert response.status_code == 202
    assert sent_otps == []


def test_reset_requests_are_throttled(client: TestClient, db_session: Session, sent_otps: list[str]) -> None:
    register(client)
    assert request_reset(client).status_code == 202
    assert request_reset(client).status_code == 202
    assert len(sent_otps) == 1


def test_delivery_failure_does_not_persist_otp(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_send(**kwargs: object) -> None:
        raise RuntimeError("SMTP unavailable")

    monkeypatch.setattr(auth_routes, "send_password_reset_email", fail_send)
    register(client)

    assert request_reset(client).status_code == 202
    assert db_session.scalars(select(PasswordResetOTP)).all() == []
    audit = db_session.scalar(
        select(AuditLog).where(AuditLog.action == "user.password_reset_requested")
    )
    assert audit is None
    assert client.post(
        "/api/v1/auth/forgot-password/verify",
        json={"email": "user@example.com", "otp": "000000", "new_password": "Def456"},
    ).status_code == 400


def test_failed_resend_preserves_previous_otp(
    client: TestClient, db_session: Session, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: list[str] = []

    def send_success(**kwargs: object) -> None:
        captured.append(str(kwargs["otp"]))

    def fail_send(**kwargs: object) -> None:
        raise RuntimeError("SMTP unavailable")

    monkeypatch.setattr(auth_routes, "send_password_reset_email", send_success)
    register(client)
    assert request_reset(client).status_code == 202
    first_otp = captured[0]

    app.state.settings.otp_request_cooldown_seconds = 0
    monkeypatch.setattr(auth_routes, "send_password_reset_email", fail_send)
    assert request_reset(client).status_code == 202

    assert client.post(
        "/api/v1/auth/forgot-password/verify",
        json={"email": "user@example.com", "otp": first_otp, "new_password": "Def456"},
    ).status_code == 204


def test_sms_reset_flow(client: TestClient, db_session: Session, sent_sms: list[tuple[str, str]]) -> None:
    register(client, phone="+15551234567")
    response = request_sms_reset(client)

    assert response.status_code == 202
    assert response.json() == {
        "message": "If the phone number is registered, a password reset request has been received."
    }
    assert len(sent_sms) == 1
    assert sent_sms[0][0] == "+15551234567"
    otp = sent_sms[0][1]
    verify_payload = {
        "channel": "sms",
        "phone_number": "+15551234567",
        "otp": otp,
        "new_password": "Def456",
    }
    assert client.post("/api/v1/auth/forgot-password/verify", json=verify_payload).status_code == 204
    assert client.post(
        "/api/v1/auth/login", json={"email": "user@example.com", "password": "Def456"}
    ).status_code == 200


def test_sms_channel_requires_phone_number(client: TestClient) -> None:
    response = client.post("/api/v1/auth/forgot-password", json={"channel": "sms"})
    assert response.status_code == 422


def test_unconfigured_sms_returns_503_without_creating_otp(
    client: TestClient, db_session: Session, app: FastAPI, sent_sms: list[tuple[str, str]]
) -> None:
    app.state.settings.sms_api_url = ""
    register(client, phone="+15551234567")

    response = request_sms_reset(client)

    assert response.status_code == 503
    assert response.json()["detail"] == "Password reset SMS is not configured."
    assert sent_sms == []
    assert db_session.scalars(select(PasswordResetOTP)).all() == []
    assert db_session.scalar(
        select(AuditLog).where(AuditLog.action == "user.password_reset_requested")
    ) is None


def test_sms_delivery_failure_does_not_persist_otp(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_send(**kwargs: object) -> None:
        raise RuntimeError("SMS provider unavailable")

    monkeypatch.setattr(auth_routes, "send_password_reset_sms", fail_send)
    register(client, phone="+15551234567")

    assert request_sms_reset(client).status_code == 202
    assert db_session.scalars(select(PasswordResetOTP)).all() == []
    assert client.post(
        "/api/v1/auth/forgot-password/verify",
        json={
            "channel": "sms",
            "phone_number": "+15551234567",
            "otp": "000000",
            "new_password": "Def456",
        },
    ).status_code == 400


def test_dev_preview_email_returns_usable_code_without_provider(
    client: TestClient, db_session: Session, app: FastAPI, sent_otps: list[str]
) -> None:
    app.state.settings.environment = "development"
    app.state.settings.smtp_host = ""
    register(client)

    response = request_reset(client)

    assert response.status_code == 202
    code = response.json()["preview_code"]
    assert len(code) == 6 and code.isdigit()
    assert sent_otps == []
    assert client.post(
        "/api/v1/auth/forgot-password/verify",
        json={"email": "user@example.com", "otp": code, "new_password": "Def456"},
    ).status_code == 204


def test_dev_preview_sms_returns_usable_code_without_provider(
    client: TestClient, db_session: Session, app: FastAPI, sent_sms: list[tuple[str, str]]
) -> None:
    app.state.settings.environment = "development"
    app.state.settings.sms_api_url = ""
    register(client, email="sms-user@example.com", phone="+15557654321")

    response = request_sms_reset(client, "+15557654321")

    assert response.status_code == 202
    code = response.json()["preview_code"]
    assert len(code) == 6 and code.isdigit()
    assert sent_sms == []
    assert client.post(
        "/api/v1/auth/forgot-password/verify",
        json={
            "channel": "sms",
            "phone_number": "+15557654321",
            "otp": code,
            "new_password": "Def456",
        },
    ).status_code == 204


def test_preview_can_be_disabled_in_development(client: TestClient, app: FastAPI) -> None:
    app.state.settings.environment = "development"
    app.state.settings.password_reset_dev_preview = False
    app.state.settings.smtp_host = ""
    register(client)

    response = request_reset(client)

    assert response.status_code == 503
    assert response.json()["detail"] == "Password reset email is not configured."


def test_password_reset_link_flow(
    client: TestClient, db_session: Session, sent_links: list[str], caplog: pytest.LogCaptureFixture
) -> None:
    register(client)
    with caplog.at_level("DEBUG"):
        response = request_link_reset(client)

    assert response.status_code == 202
    assert response.json() == {
        "message": "If the email is registered, a password reset link has been requested."
    }
    assert len(sent_links) == 1
    token = sent_links[0]
    assert len(token) >= 32
    assert token not in response.text
    assert token not in caplog.text
    assert db_session.scalar(select(PasswordResetToken)).token_hash != token

    invalid = client.post(
        "/api/v1/auth/reset-password",
        json={"token": "invalid-token-with-enough-characters", "new_password": "Def456"},
    )
    assert invalid.status_code == 400
    assert invalid.json()["detail"] == "Invalid or expired reset link"

    valid = client.post(
        "/api/v1/auth/reset-password",
        json={"token": token, "new_password": "Def456"},
    )
    assert valid.status_code == 204
    assert client.post(
        "/api/v1/auth/login", json={"email": "user@example.com", "password": "Abc123"}
    ).status_code == 401
    assert client.post(
        "/api/v1/auth/login", json={"email": "user@example.com", "password": "Def456"}
    ).status_code == 200


def test_reset_token_cannot_be_reused(
    client: TestClient, db_session: Session, sent_links: list[str]
) -> None:
    register(client)
    request_link_reset(client)
    token = sent_links[0]
    payload = {"token": token, "new_password": "Def456"}
    assert client.post("/api/v1/auth/reset-password", json=payload).status_code == 204
    assert client.post("/api/v1/auth/reset-password", json=payload).status_code == 400


def test_expired_reset_token_is_rejected(
    client: TestClient, db_session: Session, sent_links: list[str], app: FastAPI
) -> None:
    app.state.settings.password_reset_token_expire_minutes = -1
    register(client)
    request_link_reset(client)

    response = client.post(
        "/api/v1/auth/reset-password",
        json={"token": sent_links[0], "new_password": "Def456"},
    )
    assert response.status_code == 400


def test_new_link_invalidates_previous_unused_token(
    client: TestClient, db_session: Session, sent_links: list[str], app: FastAPI
) -> None:
    app.state.settings.otp_request_cooldown_seconds = 0
    register(client)
    request_link_reset(client)
    first = sent_links[0]
    request_link_reset(client)
    second = sent_links[1]

    assert client.post(
        "/api/v1/auth/reset-password", json={"token": first, "new_password": "Def456"}
    ).status_code == 400
    assert client.post(
        "/api/v1/auth/reset-password", json={"token": second, "new_password": "Def456"}
    ).status_code == 204


def test_unknown_email_does_not_create_reset_token(
    client: TestClient, db_session: Session, sent_links: list[str]
) -> None:
    response = request_link_reset(client, "missing@example.com")

    assert response.status_code == 202
    assert sent_links == []
    assert db_session.scalars(select(PasswordResetToken)).all() == []


def test_link_delivery_failure_does_not_persist_token(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_send(**kwargs: object) -> None:
        raise RuntimeError("SMTP unavailable")

    monkeypatch.setattr(auth_routes, "send_password_reset_link", fail_send)
    register(client)

    assert request_link_reset(client).status_code == 202
    assert db_session.scalars(select(PasswordResetToken)).all() == []
    assert db_session.scalar(
        select(AuditLog).where(AuditLog.action == "user.password_reset_requested")
    ) is None
    assert client.post(
        "/api/v1/auth/reset-password",
        json={"token": "x" * 32, "new_password": "Def456"},
    ).status_code == 400


def test_failed_link_resend_preserves_previous_token(
    client: TestClient, db_session: Session, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: list[str] = []

    def send_success(**kwargs: object) -> None:
        captured.append(str(kwargs["token"]))

    def fail_send(**kwargs: object) -> None:
        raise RuntimeError("SMTP unavailable")

    monkeypatch.setattr(auth_routes, "send_password_reset_link", send_success)
    register(client)
    request_link_reset(client)
    first = captured[0]

    app.state.settings.otp_request_cooldown_seconds = 0
    monkeypatch.setattr(auth_routes, "send_password_reset_link", fail_send)
    assert request_link_reset(client).status_code == 202

    assert client.post(
        "/api/v1/auth/reset-password",
        json={"token": first, "new_password": "Def456"},
    ).status_code == 204


def test_dev_preview_email_returns_usable_link_without_provider(
    client: TestClient, db_session: Session, app: FastAPI, sent_links: list[str]
) -> None:
    app.state.settings.environment = "development"
    app.state.settings.smtp_host = ""
    register(client)

    response = request_link_reset(client)

    assert response.status_code == 202
    assert sent_links == []
    preview_url = response.json()["preview_url"]
    assert preview_url.startswith("http://localhost:5173/reset-password?token=")
    token = parse_qs(urlparse(preview_url).query)["token"][0]
    assert client.post(
        "/api/v1/auth/reset-password",
        json={"token": token, "new_password": "Def456"},
    ).status_code == 204


def test_password_reset_revokes_existing_access_token(
    client: TestClient, db_session: Session, sent_links: list[str]
) -> None:
    register(client)
    login = client.post(
        "/api/v1/auth/login", json={"email": "user@example.com", "password": "Abc123"}
    )
    access_token = login.json()["access_token"]
    headers = {"Authorization": f"Bearer {access_token}"}
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 200

    request_link_reset(client)
    reset = client.post(
        "/api/v1/auth/reset-password",
        json={"token": sent_links[0], "new_password": "Def456"},
    )
    assert reset.status_code == 204

    revoked = client.get("/api/v1/auth/me", headers=headers)
    assert revoked.status_code == 401
    assert revoked.json()["detail"] == "Authentication token has been revoked"
    assert client.post(
        "/api/v1/auth/login", json={"email": "user@example.com", "password": "Def456"}
    ).status_code == 200


def test_smtp_test_endpoint_requires_admin(
    client: TestClient,
    db_session: Session,
    app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(auth_routes, "validate_smtp_configuration", lambda **kwargs: None)
    monkeypatch.setattr(auth_routes, "send_test_email", lambda **kwargs: None)
    register(client)
    user = db_session.scalar(select(User).where(User.email == "user@example.com"))
    assert user is not None
    user.role = UserRole.ADMINISTRATOR
    db_session.commit()

    login = client.post(
        "/api/v1/auth/login", json={"email": "user@example.com", "password": "Abc123"}
    )
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    response = client.post(
        "/api/v1/auth/email/test", json={"email": "admin@example.com"}, headers=headers
    )
    assert response.status_code == 200
    assert db_session.scalar(select(AuditLog).where(AuditLog.action == "email.test_sent")) is not None


def test_new_password_limit_is_six_characters_across_all_flows(
    client: TestClient,
    app: FastAPI,
    sent_links: list[str],
    sent_otps: list[str],
) -> None:
    payload = {
        "email": "user@example.com",
        "full_name": "Test User",
        "organisation": "Test Org",
        "title": "Researcher",
    }
    assert client.post("/api/v1/auth/register", json={**payload, "password": "Seven77"}).status_code == 422
    assert client.post("/api/v1/auth/register", json={**payload, "password": "Abc123"}).status_code == 201

    login = client.post("/api/v1/auth/login", json={"email": "user@example.com", "password": "Abc123"})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert client.post(
        "/api/v1/auth/me/password",
        json={"current_password": "Abc123", "new_password": "Seven77"},
        headers=headers,
    ).status_code == 422
    assert client.post(
        "/api/v1/auth/me/password",
        json={"current_password": "Abc123", "new_password": "Qwe456"},
        headers=headers,
    ).status_code == 204

    assert request_link_reset(client).status_code == 202
    assert len(sent_links) == 1
    assert client.post(
        "/api/v1/auth/reset-password", json={"token": sent_links[0], "new_password": "Seven77"}
    ).status_code == 422
    assert client.post(
        "/api/v1/auth/reset-password", json={"token": sent_links[0], "new_password": "Zxc789"}
    ).status_code == 204

    app.state.settings.otp_request_cooldown_seconds = 0
    assert request_reset(client).status_code == 202
    assert len(sent_otps) == 1
    assert client.post(
        "/api/v1/auth/forgot-password/verify",
        json={"email": "user@example.com", "otp": sent_otps[0], "new_password": "Seven77"},
    ).status_code == 422
    assert client.post(
        "/api/v1/auth/forgot-password/verify",
        json={"email": "user@example.com", "otp": sent_otps[0], "new_password": "Asd456"},
    ).status_code == 204
    assert client.post(
        "/api/v1/auth/login", json={"email": "user@example.com", "password": "Asd456"}
    ).status_code == 200


def test_smtp_test_endpoint_rejects_non_admin(client: TestClient, db_session: Session) -> None:
    register(client)
    login = client.post(
        "/api/v1/auth/login", json={"email": "user@example.com", "password": "Abc123"}
    )
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    response = client.post(
        "/api/v1/auth/email/test", json={"email": "admin@example.com"}, headers=headers
    )
    assert response.status_code == 403


def test_otp_is_stored_only_as_hash_and_expires_in_five_minutes(
    client: TestClient, db_session: Session, sent_sms: list[tuple[str, str]]
) -> None:
    register(client, phone="+15551234567")
    assert request_sms_reset(client).status_code == 202

    otp = sent_sms[0][1]
    record = db_session.scalar(select(PasswordResetOTP))
    assert record is not None
    assert record.otp_hash != otp
    assert otp not in record.otp_hash
    lifetime = (_as_utc(record.expires_at) - _as_utc(record.created_at)).total_seconds()
    assert 299 <= lifetime <= 301


def _as_utc(value):
    from datetime import UTC

    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def test_sms_otp_cannot_be_redeemed_through_email_channel(
    client: TestClient, sent_sms: list[tuple[str, str]]
) -> None:
    register(client, email="sms@example.com", phone="+15551234567")
    assert request_sms_reset(client).status_code == 202
    otp = sent_sms[0][1]

    assert client.post(
        "/api/v1/auth/forgot-password/verify",
        json={"email": "sms@example.com", "otp": otp, "new_password": "Def456"},
    ).status_code == 400
    assert client.post(
        "/api/v1/auth/forgot-password/verify",
        json={
            "channel": "sms",
            "phone_number": "+15551234567",
            "otp": otp,
            "new_password": "Def456",
        },
    ).status_code == 204


def test_phone_recovery_accepts_local_number_for_unique_stored_e164(
    client: TestClient, sent_sms: list[tuple[str, str]]
) -> None:
    register(client, email="phone@example.com", phone="+919876543210")
    response = client.post("/api/v1/auth/forgot-password", json={"channel": "sms", "phone_number": "9876543210"})
    assert response.status_code == 202
    assert len(sent_sms) == 1
    assert sent_sms[0][0] == "+919876543210"

    otp = sent_sms[0][1]
    assert client.post(
        "/api/v1/auth/forgot-password/verify",
        json={"channel": "sms", "phone_number": "9876543210", "otp": otp, "new_password": "Def456"},
    ).status_code == 204
    assert client.post(
        "/api/v1/auth/login", json={"email": "phone@example.com", "password": "Def456"}
    ).status_code == 200


def test_sms_provider_failure_does_not_log_otp_or_credentials(
    client: TestClient, db_session: Session, app: FastAPI, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    app.state.settings.sms_provider = "msg91"
    app.state.settings.msg91_auth_key = "secret-msg91-key"
    app.state.settings.msg91_template_id = "TPL123"
    app.state.settings.msg91_sender_id = "MDHUB"

    def fail_send(**kwargs: object) -> None:
        raise RuntimeError(f"provider rejected {kwargs['otp']} with secret-msg91-key")

    monkeypatch.setattr(auth_routes, "send_password_reset_sms", fail_send)
    register(client, phone="+15551234567")

    with caplog.at_level("DEBUG"):
        assert request_sms_reset(client).status_code == 202

    assert "secret-msg91-key" not in caplog.text
    assert "123456" not in caplog.text
    assert db_session.scalars(select(PasswordResetOTP)).all() == []
    audit = db_session.scalar(select(AuditLog).where(AuditLog.action == "user.password_reset_requested"))
    assert audit is None
