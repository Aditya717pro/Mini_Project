from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.password_reset import PasswordResetToken
from app.models.user import User

INVALID_TOKEN_DETAIL = "Invalid or expired reset link"


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _latest(db: Session, user: User) -> PasswordResetToken | None:
    return db.scalar(
        select(PasswordResetToken)
        .where(PasswordResetToken.user_id == user.id)
        .order_by(PasswordResetToken.created_at.desc())
    )


def issue_reset_token(
    db: Session, *, settings: Settings, user: User, commit: bool = True
) -> str | None:
    latest = _latest(db, user)
    now = datetime.now(UTC)
    if (
        latest is not None
        and (now - _as_utc(latest.created_at)).total_seconds() < settings.otp_request_cooldown_seconds
    ):
        return None

    for previous in db.scalars(
        select(PasswordResetToken).where(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.used_at.is_(None),
        )
    ):
        previous.used_at = now

    token = secrets.token_urlsafe(32)
    db.add(
        PasswordResetToken(
            user_id=user.id,
            token_hash=_hash_token(token),
            expires_at=now + timedelta(minutes=settings.password_reset_token_expire_minutes),
        )
    )
    if commit:
        db.commit()
    return token


def consume_reset_token(db: Session, *, token: str) -> User:
    record = db.scalar(
        select(PasswordResetToken).where(
            PasswordResetToken.token_hash == _hash_token(token),
            PasswordResetToken.used_at.is_(None),
        )
    )
    if record is None or datetime.now(UTC) > _as_utc(record.expires_at):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=INVALID_TOKEN_DETAIL)

    user = db.get(User, record.user_id)
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=INVALID_TOKEN_DETAIL)

    record.used_at = datetime.now(UTC)
    return user
