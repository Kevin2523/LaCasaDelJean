"""Add super_admin role and service_logs table for Hermes/MCP observability.

Revision ID: 20261203_0006
Revises: 20261127_0005
Create Date: 2026-12-03 10:18:00+00:00
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261203_0006"
down_revision: str | None = "20261127_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "service_logs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("level", sa.String(length=16), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("actor_telegram_id", sa.BigInteger(), nullable=True),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("request_id", sa.String(length=128), nullable=True),
        sa.Column(
            "details",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name="fk_service_logs_actor_user_id_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_service_logs"),
    )
    op.create_index("ix_service_logs_source", "service_logs", ["source"], unique=False)
    op.create_index("ix_service_logs_level", "service_logs", ["level"], unique=False)
    op.create_index("ix_service_logs_event_type", "service_logs", ["event_type"], unique=False)
    op.create_index("ix_service_logs_actor_telegram_id", "service_logs", ["actor_telegram_id"], unique=False)
    op.create_index("ix_service_logs_actor_user_id", "service_logs", ["actor_user_id"], unique=False)
    op.create_index("ix_service_logs_request_id", "service_logs", ["request_id"], unique=False)
    op.create_index("ix_service_logs_created_at", "service_logs", ["created_at"], unique=False)

    conn = op.get_bind()
    super_admin_role_id = uuid.uuid4()
    conn.execute(
        sa.text(
            """
            INSERT INTO roles (id, name, description, created_at)
            VALUES (:id, 'super_admin', 'Superadministrador de plataforma y observabilidad', now())
            ON CONFLICT (name) DO NOTHING
            """
        ),
        {"id": super_admin_role_id},
    )

    resolved_super_role_id = conn.execute(
        sa.text("SELECT id FROM roles WHERE name = 'super_admin'")
    ).scalar_one()

    super_admin_count = conn.execute(
        sa.text("SELECT COUNT(*) FROM users WHERE role_id = :role_id"),
        {"role_id": resolved_super_role_id},
    ).scalar_one()

    if int(super_admin_count or 0) == 0:
        initial_admin = conn.execute(
            sa.text(
                """
                SELECT u.id, u.email
                FROM users u
                JOIN roles r ON r.id = u.role_id
                WHERE r.name = 'admin' AND u.is_active = true
                ORDER BY u.created_at ASC
                LIMIT 1
                """
            )
        ).first()
        if initial_admin is not None:
            conn.execute(
                sa.text(
                    "UPDATE users SET role_id = :super_role_id, updated_at = now() WHERE id = :user_id"
                ),
                {"super_role_id": resolved_super_role_id, "user_id": initial_admin.id},
            )
            conn.execute(
                sa.text(
                    """
                    INSERT INTO audit_events (
                        id, actor_user_id, entity_type, entity_id, action,
                        before_state, after_state, metadata, created_at
                    )
                    VALUES (
                        :audit_id, :user_id, 'user', :user_id, 'role_migrated_to_super_admin',
                        CAST(:before_state AS jsonb), CAST(:after_state AS jsonb),
                        CAST(:metadata AS jsonb), now()
                    )
                    """
                ),
                {
                    "audit_id": uuid.uuid4(),
                    "user_id": initial_admin.id,
                    "before_state": '{"role": "admin"}',
                    "after_state": '{"role": "super_admin"}',
                    "metadata": '{"source": "migration_20261203_0006"}',
                },
            )


def downgrade() -> None:
    conn = op.get_bind()
    admin_role_id = conn.execute(sa.text("SELECT id FROM roles WHERE name = 'admin'")).scalar_one_or_none()
    super_role_id = conn.execute(sa.text("SELECT id FROM roles WHERE name = 'super_admin'")).scalar_one_or_none()
    if admin_role_id is not None and super_role_id is not None:
        conn.execute(
            sa.text("UPDATE users SET role_id = :admin_role_id WHERE role_id = :super_role_id"),
            {"admin_role_id": admin_role_id, "super_role_id": super_role_id},
        )
        conn.execute(
            sa.text("DELETE FROM roles WHERE id = :super_role_id"),
            {"super_role_id": super_role_id},
        )

    op.drop_index("ix_service_logs_created_at", table_name="service_logs")
    op.drop_index("ix_service_logs_request_id", table_name="service_logs")
    op.drop_index("ix_service_logs_actor_user_id", table_name="service_logs")
    op.drop_index("ix_service_logs_actor_telegram_id", table_name="service_logs")
    op.drop_index("ix_service_logs_event_type", table_name="service_logs")
    op.drop_index("ix_service_logs_level", table_name="service_logs")
    op.drop_index("ix_service_logs_source", table_name="service_logs")
    op.drop_table("service_logs")
