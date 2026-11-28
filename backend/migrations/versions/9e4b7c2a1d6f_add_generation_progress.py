"""add synthmed generation progress fields

Revision ID: 9e4b7c2a1d6f
Revises: d7f0a1b2c3e4
Create Date: 2026-11-28 00:00:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "9e4b7c2a1d6f"
down_revision = "d7f0a1b2c3e4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("synthmed_generation_jobs", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("progress_percent", sa.Integer(), nullable=False, server_default="0")
        )
        batch_op.add_column(
            sa.Column(
                "progress_operation",
                sa.String(length=80),
                nullable=False,
                server_default="Queued",
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("synthmed_generation_jobs", schema=None) as batch_op:
        batch_op.drop_column("progress_operation")
        batch_op.drop_column("progress_percent")
