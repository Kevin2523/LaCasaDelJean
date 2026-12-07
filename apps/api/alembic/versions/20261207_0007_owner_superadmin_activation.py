"""Add superadmin_activation_tokens table and revert unsafe admin@ placeholder promotion.

Revision ID: 20261207_0007
Revises: 20261203_0006
Create Date: 2026-12-07 23:25:00+00:00
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261207_0007"
down_revision: str | None = "20261203_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "superadmin_activation_tokens",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("telegram_user_id", sa.BigInteger(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("request_id", sa.String(length=128), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_superadmin_activation_tokens"),
        sa.UniqueConstraint("token_hash", name="uq_superadmin_activation_tokens_token_hash"),
    )
    op.create_index(
        "ix_superadmin_activation_tokens_email",
        "superadmin_activation_tokens",
        ["email"],
        unique=False,
    )
    op.create_index(
        "ix_superadmin_activation_tokens_telegram_user_id",
        "superadmin_activation_tokens",
        ["telegram_user_id"],
        unique=False,
    )
    op.create_index(
        "ix_superadmin_activation_tokens_token_hash",
        "superadmin_activation_tokens",
        ["token_hash"],
        unique=True,
    )
    op.create_index(
        "ix_superadmin_activation_tokens_expires_at",
        "superadmin_activation_tokens",
        ["expires_at"],
        unique=False,
    )
    op.create_index(
        "ix_superadmin_activation_tokens_created_at",
        "superadmin_activation_tokens",
        ["created_at"],
        unique=False,
    )

    # Revert unsafe automatic promotion of placeholder admin@lacasadeljean.com from 20261203_0006
    conn = op.get_bind()
    admin_role_id = conn.execute(
        sa.text("SELECT id FROM roles WHERE name = 'admin'")
    ).scalar_one_or_none()
    super_role_id = conn.execute(
        sa.text("SELECT id FROM roles WHERE name = 'super_admin'")
    ).scalar_one_or_none()

    if admin_role_id is not None and super_role_id is not None:
        placeholder_user = conn.execute(
            sa.text(
                """
                SELECT u.id
                FROM users u
                WHERE lower(u.email) = 'admin@lacasadeljean.com'
                  AND u.role_id = :super_role_id
                  AND EXISTS (
                      SELECT 1
                      FROM audit_events ae
                      WHERE ae.entity_type = 'user'
                        AND ae.entity_id = u.id
                        AND ae.action = 'role_migrated_to_super_admin'
                  )
                """
            ),
            {"super_role_id": super_role_id},
        ).first()

        if placeholder_user is not None:
            conn.execute(
                sa.text(
                    "UPDATE users SET role_id = :admin_role_id, updated_at = now() WHERE id = :user_id"
                ),
                {"admin_role_id": admin_role_id, "user_id": placeholder_user.id},
            )
            conn.execute(
                sa.text(
                    """
                    INSERT INTO audit_events (
                        id, actor_user_id, entity_type, entity_id, action,
                        before_state, after_state, metadata, created_at
                    )
                    VALUES (
                        :audit_id, :user_id, 'user', :user_id, 'role_reverted_from_super_admin',
                        CAST(:before_state AS jsonb), CAST(:after_state AS jsonb),
                        CAST(:metadata AS jsonb), now()
                    )
                    """
                ),
                {
                    "audit_id": uuid.uuid4(),
                    "user_id": placeholder_user.id,
                    "before_state": '{"role": "super_admin"}',
                    "after_state": '{"role": "admin"}',
                    "metadata": '{"source": "migration_20261207_0007", "reason": "placeholder_admin_not_owner"}',
                },
            )


def downgrade() -> None:
    op.drop_index("ix_superadmin_activation_tokens_created_at", table_name="superadmin_activation_tokens")
    op.drop_index("ix_superadmin_activation_tokens_expires_at", table_name="superadmin_activation_tokens")
    op.drop_index("ix_superadmin_activation_tokens_token_hash", table_name="superadmin_activation_tokens")
    op.drop_index(
        "ix_superadmin_activation_tokens_telegram_user_id",
        table_name="superadmin_activation_tokens",
    )
    op.drop_index("ix_superadmin_activation_tokens_email", table_name="superadmin_activation_tokens")
    op.drop_table("superadmin_activation_tokens")
