from __future__ import annotations

import base64
import json
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from app.core.config import Settings

TWILIO_API_BASE = "https://api.twilio.com"


def _post(*, url: str, data: bytes, headers: dict[str, str]) -> None:
    request = Request(url, data=data, headers=headers, method="POST")
    try:
        with urlopen(request, timeout=10) as response:
            response.read()
    except Exception:
        # Provider responses and URLs can echo credentials or the OTP. Never let
        # them propagate into application logs.
        raise RuntimeError("SMS provider delivery failed") from None


def _message(settings: Settings, otp: str) -> str:
    return (
        f"Your MedDataHub password reset code is {otp}. "
        f"This code expires in {settings.otp_ttl_seconds // 60} minutes. "
        "If you did not request a password reset, you can ignore this message."
    )


def _send_webhook(*, settings: Settings, to_number: str, message: str) -> None:
    headers = {"Content-Type": "application/json"}
    if settings.sms_api_key:
        headers["Authorization"] = f"Bearer {settings.sms_api_key}"
    _post(
        url=settings.sms_api_url,
        data=json.dumps({"to": to_number, "message": message}).encode("utf-8"),
        headers=headers,
    )


def _send_msg91(*, settings: Settings, to_number: str, otp: str) -> None:
    params = {
        "template_id": settings.msg91_template_id.strip(),
        "mobile": to_number.lstrip("+"),
        "otp": otp,
        "otp_length": "6",
        "otp_expiry": str(max(1, settings.otp_ttl_seconds // 60)),
        "sender": settings.msg91_sender_id.strip(),
    }
    separator = "&" if "?" in settings.msg91_api_url else "?"
    url = f"{settings.msg91_api_url.strip()}{separator}{urlencode(params)}"
    _post(
        url=url,
        data=b"{}",
        headers={
            "Content-Type": "application/json",
            "authkey": settings.msg91_auth_key.strip(),
        },
    )


def _send_twilio(*, settings: Settings, to_number: str, message: str) -> None:
    sid = settings.twilio_account_sid.strip()
    url = f"{TWILIO_API_BASE}/2010-04-01/Accounts/{quote(sid, safe='')}/Messages.json"
    form = {"To": to_number, "Body": message}
    if settings.twilio_messaging_service_sid.strip():
        form["MessagingServiceSid"] = settings.twilio_messaging_service_sid.strip()
    else:
        form["From"] = settings.twilio_from_number.strip()
    credentials = base64.b64encode(
        f"{sid}:{settings.twilio_auth_token.strip()}".encode("utf-8")
    ).decode("ascii")
    _post(
        url=url,
        data=urlencode(form).encode("utf-8"),
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Authorization": f"Basic {credentials}",
        },
    )


def send_password_reset_sms(*, settings: Settings, to_number: str, otp: str) -> None:
    if not settings.sms_is_configured:
        raise RuntimeError("SMS is not configured")

    message = _message(settings, otp)
    if settings.sms_provider == "msg91":
        _send_msg91(settings=settings, to_number=to_number, otp=otp)
    elif settings.sms_provider == "twilio":
        _send_twilio(settings=settings, to_number=to_number, message=message)
    else:
        _send_webhook(settings=settings, to_number=to_number, message=message)
