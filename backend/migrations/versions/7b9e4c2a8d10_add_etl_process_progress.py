"""add persisted etl process progress tracking

Revision ID: 7b9e4c2a8d10
Revises: c3f9a7b2e5d8
Create Date: 2026-12-24 13:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "7b9e4c2a8d10"
down_revision = "c3f9a7b2e5d8"
branch_labels = None
depends_on = None

_COLUMNS = (
    ("progress_stage_key", sa.String(length=64), True, None),
    ("progress_stage_label", sa.String(length=120), True, None),
    ("progress_stage_status", sa.String(length=20), True, None),
    ("progress_stage_started_at", sa.DateTime(timezone=True), True, None),
    ("progress_last_updated_at", sa.DateTime(timezone=True), True, None),
    ("progress_details_json", sa.JSON(), False, sa.text("'{}'")),
    ("worker_pid", sa.Integer(), True, None),
)


def upgrade() -> None:
    existing = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("etl_process_jobs")}
    for name, column_type, nullable, server_default in _COLUMNS:
        if name not in existing:
            op.add_column(
                "etl_process_jobs",
                sa.Column(name, column_type, nullable=nullable, server_default=server_default),
            )


def downgrade() -> None:
    existing = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("etl_process_jobs")}
    for name, _, _, _ in reversed(_COLUMNS):
        if name in existing:
            op.drop_column("etl_process_jobs", name)
