"""add public identities, follows, and dataset visibility

Revision ID: b6d8e0f1a2c3
Revises: 9e4b7c2a1d6f
Create Date: 2026-11-28 12:00:00.000000
"""

from __future__ import annotations

import hashlib

from alembic import op
import sqlalchemy as sa

revision = "b6d8e0f1a2c3"
down_revision = "9e4b7c2a1d6f"
branch_labels = None
depends_on = None


def _unique_public_id(connection, user_id: str, seed: str) -> str:
    counter = 0
    while True:
        digest = hashlib.sha256(f"{user_id}:{seed}:{counter}".encode("utf-8")).hexdigest()[:8].upper()
        candidate = f"MDB-{digest}"
        existing = connection.execute(
            sa.text("SELECT id FROM users WHERE public_user_id = :candidate"),
            {"candidate": candidate},
        ).scalar_one_or_none()
        if existing is None or existing == user_id:
            return candidate
        counter += 1


def upgrade() -> None:
    op.add_column("users", sa.Column("public_user_id", sa.String(length=12), nullable=True))
    op.add_column("users", sa.Column("bio", sa.String(length=300), nullable=True))
    op.add_column(
        "datasets",
        sa.Column("is_public", sa.Boolean(), nullable=False, server_default=sa.false()),
    )

    connection = op.get_bind()
    users = connection.execute(
        sa.text("SELECT id, created_at FROM users ORDER BY created_at, id")
    ).fetchall()
    for user_id, created_at in users:
        public_user_id = _unique_public_id(connection, user_id, str(created_at or ""))
        connection.execute(
            sa.text("UPDATE users SET public_user_id = :public_user_id WHERE id = :user_id"),
            {"public_user_id": public_user_id, "user_id": user_id},
        )

    connection.execute(
        sa.text("UPDATE users SET bio = '' WHERE bio IS NULL"),
    )

    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.alter_column(
            "public_user_id",
            existing_type=sa.String(length=12),
            nullable=False,
        )
        batch_op.alter_column(
            "bio",
            existing_type=sa.String(length=300),
            nullable=False,
        )
    op.create_index("ix_users_public_user_id", "users", ["public_user_id"], unique=True)
    op.create_index(
        "ix_datasets_public_owner_created",
        "datasets",
        ["is_public", "owner_id", "created_at"],
        unique=False,
    )

    op.create_table(
        "user_follows",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("follower_user_id", sa.String(length=36), nullable=False),
        sa.Column("followed_user_id", sa.String(length=36), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_user_follows"),
        sa.ForeignKeyConstraint(
            ["follower_user_id"],
            ["users.id"],
            name="fk_user_follows_follower_user_id_users",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["followed_user_id"],
            ["users.id"],
            name="fk_user_follows_followed_user_id_users",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("follower_user_id", "followed_user_id", name="uq_user_follows_pair"),
        sa.CheckConstraint(
            "follower_user_id != followed_user_id", name="ck_user_follows_no_self"
        ),
    )
    op.create_index(
        "ix_user_follows_follower_user_id", "user_follows", ["follower_user_id"], unique=False
    )
    op.create_index(
        "ix_user_follows_followed_user_id", "user_follows", ["followed_user_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_user_follows_followed_user_id", table_name="user_follows")
    op.drop_index("ix_user_follows_follower_user_id", table_name="user_follows")
    op.drop_table("user_follows")
    op.drop_index("ix_datasets_public_owner_created", table_name="datasets")
    op.drop_index("ix_users_public_user_id", table_name="users")
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_column("bio")
        batch_op.drop_column("public_user_id")
    with op.batch_alter_table("datasets", schema=None) as batch_op:
        batch_op.drop_column("is_public")
