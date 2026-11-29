import json
from urllib.request import Request, urlopen

from app.core.config import Settings


def send_password_reset_sms(*, settings: Settings, to_number: str, otp: str) -> None:
    if not settings.sms_is_configured:
        raise RuntimeError("SMS is not configured")

    message = (
        f"Your MedDataHub password reset code is {otp}. "
        f"This code expires in {settings.otp_ttl_seconds // 60} minutes. "
        "If you did not request a password reset, you can ignore this message."
    )
    headers = {"Content-Type": "application/json"}
    if settings.sms_api_key:
        headers["Authorization"] = f"Bearer {settings.sms_api_key}"
    request = Request(
        settings.sms_api_url,
        data=json.dumps({"to": to_number, "message": message}).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urlopen(request, timeout=10) as response:
        response.read()
