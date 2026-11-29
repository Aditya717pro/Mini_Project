from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import Boolean, CheckConstraint, Enum, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin
from app.models.enums import UserRole
from app.services.public_identity import generate_public_user_id

if TYPE_CHECKING:
    from app.models.access import AccessRequest
    from app.models.audit import AuditLog
    from app.models.dataset import Dataset
    from app.models.etl import ETLJob

ROLE_ENUM = Enum(
    UserRole,
    native_enum=False,
    values_callable=lambda values: [value.value for value in values],
    length=32,
)


class User(Base, TimestampMixin):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    public_user_id: Mapped[str] = mapped_column(
        String(12), nullable=False, unique=True, index=True, default=generate_public_user_id
    )
    email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True, index=True)
    phone_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    bio: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    hashed_password: Mapped[str] = mapped_column(String(500), nullable=False)
    role: Mapped[UserRole] = mapped_column(ROLE_ENUM, nullable=False, default=UserRole.CONTRIBUTOR)
    organisation: Mapped[str] = mapped_column(String(200), nullable=False, default="Independent")
    title: Mapped[str] = mapped_column(String(120), nullable=False, default="Researcher")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    token_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    datasets: Mapped[list[Dataset]] = relationship(
        back_populates="owner", foreign_keys="Dataset.owner_id", cascade="all, delete-orphan"
    )
    approved_datasets: Mapped[list[Dataset]] = relationship(
        back_populates="approver", foreign_keys="Dataset.approved_by_id"
    )
    etl_jobs: Mapped[list[ETLJob]] = relationship(
        back_populates="initiator", foreign_keys="ETLJob.initiated_by_id"
    )
    access_requests: Mapped[list[AccessRequest]] = relationship(
        back_populates="requester", foreign_keys="AccessRequest.requester_id"
    )
    decided_requests: Mapped[list[AccessRequest]] = relationship(
        back_populates="decider", foreign_keys="AccessRequest.decided_by_id"
    )
    audit_logs: Mapped[list[AuditLog]] = relationship(back_populates="actor")
    following: Mapped[list[UserFollow]] = relationship(
        back_populates="follower",
        foreign_keys="UserFollow.follower_user_id",
        cascade="all, delete-orphan",
    )
    followers: Mapped[list[UserFollow]] = relationship(
        back_populates="followed",
        foreign_keys="UserFollow.followed_user_id",
        cascade="all, delete-orphan",
    )

    __table_args__ = (Index("ix_users_role_active", "role", "is_active"),)

    def __repr__(self) -> str:
        return f"User(id={self.id!r}, email={self.email!r}, role={self.role!r})"


class UserFollow(Base, TimestampMixin):
    __tablename__ = "user_follows"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    follower_user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    followed_user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )

    follower: Mapped[User] = relationship(
        back_populates="following", foreign_keys=[follower_user_id]
    )
    followed: Mapped[User] = relationship(
        back_populates="followers", foreign_keys=[followed_user_id]
    )

    __table_args__ = (
        UniqueConstraint("follower_user_id", "followed_user_id", name="uq_user_follows_pair"),
        CheckConstraint("follower_user_id != followed_user_id", name="ck_user_follows_no_self"),
    )
