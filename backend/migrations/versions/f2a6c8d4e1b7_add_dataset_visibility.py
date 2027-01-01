from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "f2a6c8d4e1b7"
down_revision = "7b9e4c2a8d10"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("datasets") as batch_op:
        batch_op.add_column(
            sa.Column("visibility", sa.String(length=16), nullable=False, server_default="private")
        )
    op.execute(sa.text("UPDATE datasets SET visibility = 'public' WHERE is_public = 1"))
    op.execute(sa.text("UPDATE datasets SET is_public = 0 WHERE visibility = 'private'"))
    with op.batch_alter_table("datasets") as batch_op:
        batch_op.create_index("ix_datasets_visibility", ["visibility"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("datasets") as batch_op:
        batch_op.drop_index("ix_datasets_visibility")
        batch_op.drop_column("visibility")
