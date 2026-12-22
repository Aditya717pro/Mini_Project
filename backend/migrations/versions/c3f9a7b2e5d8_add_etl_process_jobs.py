"""add standalone etl process jobs

Revision ID: c3f9a7b2e5d8
Revises: e9c4f7a1b2d3
Create Date: 2026-12-22 12:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "c3f9a7b2e5d8"
down_revision = "e9c4f7a1b2d3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "etl_process_jobs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("owner_id", sa.String(length=36), nullable=False),
        sa.Column("title", sa.String(length=250), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("file_format", sa.String(length=16), nullable=False),
        sa.Column("checksum_sha256", sa.String(length=64), nullable=False),
        sa.Column("file_size_bytes", sa.Integer(), nullable=False),
        sa.Column("raw_file_path", sa.Text(), nullable=False),
        sa.Column("processed_file_path", sa.Text(), nullable=True),
        sa.Column("processed_checksum_sha256", sa.String(length=64), nullable=True),
        sa.Column("report_file_path", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="Processing"),
        sa.Column("current_stage", sa.String(length=32), nullable=False, server_default="extract"),
        sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rows_in", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rows_out", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("columns_in", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("columns_out", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("options_json", sa.JSON(), nullable=False),
        sa.Column("logs_json", sa.JSON(), nullable=False),
        sa.Column("summary_json", sa.JSON(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("repository_dataset_id", sa.String(length=36), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name="fk_etl_process_jobs_owner_id_users",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_etl_process_jobs"),
    )
    op.create_index("ix_etl_process_jobs_owner_created", "etl_process_jobs", ["owner_id", "created_at"])
    op.create_index("ix_etl_process_jobs_status_created", "etl_process_jobs", ["status", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_etl_process_jobs_status_created", table_name="etl_process_jobs")
    op.drop_index("ix_etl_process_jobs_owner_created", table_name="etl_process_jobs")
    op.drop_table("etl_process_jobs")
