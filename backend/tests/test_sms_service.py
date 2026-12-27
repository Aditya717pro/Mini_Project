from __future__ import annotations

import base64
import json
import logging
from urllib.parse import parse_qs, urlparse
from urllib.request import Request

import pytest

from app.core.config import Settings
from app.services import sms_service


class _FakeResponse:
    def read(self) -> bytes:
        return b"{}"

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *args: object) -> None:
        return None


@pytest.fixture()
def captured_requests(monkeypatch: pytest.MonkeyPatch) -> list[Request]:
    captured: list[Request] = []

    def fake_urlopen(request: Request, timeout: int = 10) -> _FakeResponse:
        captured.append(request)
        return _FakeResponse()

    monkeypatch.setattr(sms_service, "urlopen", fake_urlopen)
    return captured


def _settings(**overrides: object) -> Settings:
    return Settings(environment="test", **overrides)


def test_msg91_sends_custom_six_digit_otp_with_five_minute_expiry(
    captured_requests: list[Request],
) -> None:
    settings = _settings(
        sms_provider="msg91",
        msg91_auth_key="msg91-test-key",
        msg91_template_id="TPL123",
        msg91_sender_id="MDHUB",
    )

    sms_service.send_password_reset_sms(settings=settings, to_number="+919876543210", otp="123456")

    assert len(captured_requests) == 1
    request = captured_requests[0]
    parsed = urlparse(request.full_url)
    query = parse_qs(parsed.query)
    assert parsed.scheme == "https" and parsed.netloc == "control.msg91.com"
    assert query["template_id"] == ["TPL123"]
    assert query["mobile"] == ["919876543210"]
    assert query["otp"] == ["123456"]
    assert query["otp_length"] == ["6"]
    assert query["otp_expiry"] == ["5"]
    assert query["sender"] == ["MDHUB"]
    assert request.get_header("Authkey") == "msg91-test-key"
    assert b"123456" not in (request.data or b"")


def test_twilio_sends_otp_message_with_basic_auth(captured_requests: list[Request]) -> None:
    settings = _settings(
        sms_provider="twilio",
        twilio_account_sid="AC1234567890",
        twilio_auth_token="twilio-test-token",
        twilio_from_number="+15551234567",
    )

    sms_service.send_password_reset_sms(settings=settings, to_number="+15557654321", otp="654321")

    assert len(captured_requests) == 1
    request = captured_requests[0]
    assert request.full_url.endswith("/Accounts/AC1234567890/Messages.json")
    form = parse_qs((request.data or b"").decode("utf-8"))
    assert form["To"] == ["+15557654321"]
    assert form["From"] == ["+15551234567"]
    assert "654321" in form["Body"][0]
    assert "5 minutes" in form["Body"][0]
    expected = base64.b64encode(b"AC1234567890:twilio-test-token").decode("ascii")
    assert request.get_header("Authorization") == f"Basic {expected}"


def test_twilio_supports_messaging_service_sid(captured_requests: list[Request]) -> None:
    settings = _settings(
        sms_provider="twilio",
        twilio_account_sid="AC1234567890",
        twilio_auth_token="twilio-test-token",
        twilio_messaging_service_sid="MG1234567890",
    )

    sms_service.send_password_reset_sms(settings=settings, to_number="+15557654321", otp="654321")

    form = parse_qs((captured_requests[0].data or b"").decode("utf-8"))
    assert form["MessagingServiceSid"] == ["MG1234567890"]
    assert "From" not in form


def test_webhook_provider_sends_json_and_bearer_key(captured_requests: list[Request]) -> None:
    settings = _settings(
        sms_provider="webhook",
        sms_api_url="https://sms.test.local/send",
        sms_api_key="webhook-test-key",
    )

    sms_service.send_password_reset_sms(settings=settings, to_number="+15557654321", otp="112233")

    request = captured_requests[0]
    body = json.loads((request.data or b"").decode("utf-8"))
    assert body == {
        "to": "+15557654321",
        "message": (
            "Your MedDataHub password reset code is 112233. "
            "This code expires in 5 minutes. "
            "If you did not request a password reset, you can ignore this message."
        ),
    }
    assert request.get_header("Authorization") == "Bearer webhook-test-key"


def test_provider_failures_never_leak_credentials_or_otp(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def fail_urlopen(request: Request, timeout: int = 10) -> _FakeResponse:
        raise RuntimeError(f"provider rejected {request.full_url} with key msg91-test-key")

    monkeypatch.setattr(sms_service, "urlopen", fail_urlopen)
    settings = _settings(
        sms_provider="msg91",
        msg91_auth_key="msg91-test-key",
        msg91_template_id="TPL123",
        msg91_sender_id="MDHUB",
    )

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(RuntimeError, match="SMS provider delivery failed") as caught:
            sms_service.send_password_reset_sms(
                settings=settings, to_number="+919876543210", otp="123456"
            )

    assert "msg91-test-key" not in str(caught.value)
    assert "123456" not in str(caught.value)
    assert "msg91-test-key" not in caplog.text
    assert "123456" not in caplog.text


def test_unconfigured_provider_raises_without_network_call(
    captured_requests: list[Request],
) -> None:
    with pytest.raises(RuntimeError, match="SMS is not configured"):
        sms_service.send_password_reset_sms(
            settings=_settings(sms_provider="msg91"), to_number="+919876543210", otp="123456"
        )
    assert captured_requests == []
