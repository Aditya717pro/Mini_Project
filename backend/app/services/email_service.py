from __future__ import annotations

import smtplib
from email.message import EmailMessage
from email.utils import formataddr
from html import escape
from urllib.parse import quote

from app.core.config import Settings

RESET_SUBJECT = "Reset your MedDataHub password"


def validate_smtp_configuration(*, settings: Settings) -> None:
    if settings.mail_provider != "smtp":
        raise RuntimeError("Unsupported mail provider")
    if settings.smtp_use_tls and settings.smtp_use_ssl:
        raise RuntimeError("SMTP cannot use STARTTLS and SSL at the same time")
    if not settings.smtp_is_configured:
        raise RuntimeError("SMTP is not configured")


def build_reset_url(*, settings: Settings, token: str) -> str:
    return f"{settings.frontend_url}/reset-password?token={quote(token, safe='')}"


def _message(*, settings: Settings, to_email: str, subject: str, text: str, html: str) -> EmailMessage:
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = formataddr((settings.smtp_from_name, settings.smtp_from_email))
    message["To"] = to_email
    message.set_content(text)
    message.add_alternative(html, subtype="html")
    return message


def _send_message(*, settings: Settings, message: EmailMessage) -> None:
    validate_smtp_configuration(settings=settings)
    if settings.smtp_use_ssl:
        client = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=10)
    else:
        client = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10)
    with client:
        if settings.smtp_use_tls:
            client.starttls()
            client.ehlo()
        if settings.smtp_user:
            client.login(settings.smtp_user, settings.smtp_password)
        client.send_message(message)


def send_password_reset_link(*, settings: Settings, to_email: str, token: str) -> None:
    link = build_reset_url(settings=settings, token=token)
    minutes = settings.password_reset_token_expire_minutes
    safe_link = escape(link, quote=True)
    text = (
        "Hello,\n\n"
        "We received a request to reset your MedDataHub account password.\n\n"
        "Click the button below to create a new password.\n\n"
        f"Reset Password: {link}\n\n"
        f"This link expires in {minutes} minutes.\n\n"
        "If you did not request a password reset, you can safely ignore this email.\n\n"
        "Regards,\n"
        "MedDataHub Team\n"
    )
    html = f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>{RESET_SUBJECT}</title>
  </head>
  <body style="margin:0;padding:0;background:#f2f5f9;font-family:Arial,Helvetica,sans-serif;color:#0b2545;">
    <table role="presentation" width="100%" cellspacing="0" cellpadding="0"
      style="background:#f2f5f9;padding:28px 12px;">
      <tr>
        <td align="center" style="max-width:600px;">
          <table role="presentation" width="100%" cellspacing="0" cellpadding="0"
            style="background:#ffffff;border-radius:16px;overflow:hidden;border:1px solid #dbe4ef;">
            <tr>
              <td
                style="background:#0b2545;padding:22px 28px;color:#fff;font-size:19px;font-weight:700;"
              >
                MedDataHub
              </td>
            </tr>
            <tr>
              <td style="padding:32px 28px 12px;">
                <h1 style="margin:0 0 22px;font-size:23px;line-height:1.3;color:#0b2545;">Reset your password</h1>
                <p style="margin:0 0 16px;font-size:15px;line-height:1.6;color:#34455e;">Hello,</p>
                <p style="margin:0 0 16px;font-size:15px;line-height:1.6;color:#34455e;">
                  We received a request to reset your MedDataHub account password.
                </p>
                <p style="margin:0 0 24px;font-size:15px;line-height:1.6;color:#34455e;">
                  Click the button below to create a new password.
                </p>
              </td>
            </tr>
            <tr>
              <td align="center" style="padding:0 28px 26px;">
                <table role="presentation" cellspacing="0" cellpadding="0">
                  <tr>
                    <td style="border-radius:10px;background:#0b2545;">
                      <a href="{safe_link}"
                        style="display:inline-block;padding:14px 26px;color:#fff;text-decoration:none;font-weight:700;"
                      >
                        Reset Password
                      </a>
                    </td>
                  </tr>
                </table>
              </td>
            </tr>
            <tr>
              <td style="padding:0 28px 30px;">
                <p style="margin:0 0 16px;font-size:14px;line-height:1.6;color:#34455e;">
                  This link expires in {minutes} minutes.
                </p>
                <p style="margin:0 0 16px;font-size:14px;line-height:1.6;color:#34455e;">
                  If you did not request a password reset, you can safely ignore this email.
                </p>
                <p style="margin:24px 0 0;font-size:14px;line-height:1.6;color:#34455e;">
                  Regards,<br />
                  <strong>MedDataHub Team</strong>
                </p>
              </td>
            </tr>
          </table>
          <p style="margin:18px 0 0;font-size:12px;line-height:1.5;color:#7b8aa0;">
            If the button does not work, copy this link into your browser: {safe_link}
          </p>
        </td>
      </tr>
    </table>
  </body>
</html>
"""
    _send_message(
        settings=settings,
        message=_message(settings=settings, to_email=to_email, subject=RESET_SUBJECT, text=text, html=html),
    )


def send_test_email(*, settings: Settings, to_email: str) -> None:
    text = "This is a test email from MedDataHub. No action is required."
    html = (
        '<!doctype html><html lang="en"><body style="margin:0;padding:28px;'
        'font-family:Arial,Helvetica,sans-serif;color:#0b2545;background:#f2f5f9;">'
        '<div style="max-width:600px;margin:0 auto;background:#ffffff;padding:28px;'
        'border-radius:16px;border:1px solid #dbe4ef;">'
        '<h1 style="font-size:20px;margin:0 0 16px;">MedDataHub SMTP test</h1>'
        '<p style="font-size:15px;line-height:1.6;margin:0;">'
        "This is a test email from MedDataHub. No action is required."
        "</p></div></body></html>"
    )
    _send_message(
        settings=settings,
        message=_message(
            settings=settings,
            to_email=to_email,
            subject="MedDataHub SMTP test",
            text=text,
            html=html,
        ),
    )
