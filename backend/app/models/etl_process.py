from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import JSON, DateTime, Enum, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin
from app.models.enums import FileFormat

if TYPE_CHECKING:
    from app.models.user import User

FILE_FORMAT_ENUM = Enum(
    FileFormat,
    native_enum=False,
    values_callable=lambda values: [value.value for value in values],
    length=16,
)


class EtlProcessJob(Base, TimestampMixin):
    __tablename__ = "etl_process_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    owner_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    title: Mapped[str] = mapped_column(String(250), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_format: Mapped[FileFormat] = mapped_column(FILE_FORMAT_ENUM, nullable=False)
    checksum_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    raw_file_path: Mapped[str] = mapped_column(Text, nullable=False)
    processed_file_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    processed_checksum_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    report_file_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="Processing", server_default="Processing")
    current_stage: Mapped[str] = mapped_column(String(32), nullable=False, default="extract", server_default="extract")
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    rows_in: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    rows_out: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    columns_in: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    columns_out: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    options_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    logs_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    summary_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    repository_dataset_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    progress_stage_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    progress_stage_label: Mapped[str | None] = mapped_column(String(120), nullable=True)
    progress_stage_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    progress_stage_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    progress_last_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    progress_details_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default=text("'{}'"))
    worker_pid: Mapped[int | None] = mapped_column(Integer, nullable=True)

    owner: Mapped[User] = relationship()

    __table_args__ = (
        Index("ix_etl_process_jobs_owner_created", "owner_id", "created_at"),
        Index("ix_etl_process_jobs_status_created", "status", "created_at"),
    )
