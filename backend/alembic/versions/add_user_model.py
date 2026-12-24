"""add_user_model

Revision ID: add_user_model
Revises: add_annotations_table
Create Date: 2026-11-26 00:00:00.000000

"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "add_user_model"
down_revision: str | None = "add_annotations_table"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    # Create users table
    op.create_table(
        "users",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("username", sa.String(length=100), nullable=False),
        sa.Column("password_hash", sa.String(length=128), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, default=True),
        sa.Column("last_login", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("email"),
        sa.UniqueConstraint("username"),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)
    op.create_index("ix_users_username", "users", ["username"], unique=True)

    # Create api_keys table
    op.create_table(
        "api_keys",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("key_hash", sa.String(length=128), nullable=False),
        sa.Column("key_prefix", sa.String(length=16), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, default=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_api_keys_key_hash", "api_keys", ["key_hash"])
    op.create_index("ix_api_keys_user_id", "api_keys", ["user_id"])
    op.create_index("ix_api_keys_user_active", "api_keys", ["user_id", "is_active"])

    # Create sessions table
    op.create_table(
        "sessions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("refresh_token_hash", sa.String(length=128), nullable=False),
        sa.Column("user_agent", sa.String(length=500), nullable=True),
        sa.Column("ip_address", sa.String(length=45), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_sessions_user_id", "sessions", ["user_id"])
    op.create_index("ix_sessions_refresh_token_hash", "sessions", ["refresh_token_hash"])
    op.create_index("ix_sessions_user_active", "sessions", ["user_id", "revoked_at"])

    # Ensure a default system user exists before adding non-null FK columns
    connection = op.get_bind()
    connection.execute(sa.text("""
        INSERT INTO users (id, email, username, password_hash, role, is_active, created_at, updated_at)
        VALUES ('system', 'system@flowmind.local', 'system', 'system', 'admin', true, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        ON CONFLICT (id) DO NOTHING
    """))

    # Add user_id to uploads table
    with op.batch_alter_table("uploads") as batch_op:
        batch_op.add_column(
            sa.Column(
                "user_id",
                sa.String(length=36),
                nullable=False,
                server_default="system",
            )
        )
        batch_op.create_foreign_key(
            "fk_uploads_user_id_users",
            "users",
            ["user_id"],
            ["id"],
            ondelete="CASCADE",
        )
    op.create_index("ix_uploads_user_id", "uploads", ["user_id"])
    op.create_index("ix_uploads_user_status", "uploads", ["user_id", "status"])

    # Add user_id to workflows table
    with op.batch_alter_table("workflows") as batch_op:
        batch_op.add_column(
            sa.Column(
                "user_id",
                sa.String(length=36),
                nullable=False,
                server_default="system",
            )
        )
        batch_op.create_foreign_key(
            "fk_workflows_user_id_users",
            "users",
            ["user_id"],
            ["id"],
            ondelete="CASCADE",
        )
    op.create_index("ix_workflows_user_id", "workflows", ["user_id"])
    op.create_index("ix_workflows_user_status", "workflows", ["user_id", "status"])


def downgrade() -> None:
    # Drop indexes
    op.drop_index("ix_workflows_user_status", "workflows")
    op.drop_index("ix_workflows_user_id", "workflows")
    op.drop_index("ix_uploads_user_status", "uploads")
    op.drop_index("ix_uploads_user_id", "uploads")
    op.drop_index("ix_sessions_user_active", "sessions")
    op.drop_index("ix_sessions_refresh_token_hash", "sessions")
    op.drop_index("ix_sessions_user_id", "sessions")
    op.drop_index("ix_api_keys_user_active", "api_keys")
    op.drop_index("ix_api_keys_user_id", "api_keys")
    op.drop_index("ix_api_keys_key_hash", "api_keys")
    op.drop_index("ix_users_username", "users")
    op.drop_index("ix_users_email", "users")

    # Drop columns and FK constraints safely across SQLite and PostgreSQL
    with op.batch_alter_table("workflows") as batch_op:
        batch_op.drop_constraint("fk_workflows_user_id_users", type_="foreignkey")
        batch_op.drop_column("user_id")
    with op.batch_alter_table("uploads") as batch_op:
        batch_op.drop_constraint("fk_uploads_user_id_users", type_="foreignkey")
        batch_op.drop_column("user_id")

    # Drop tables
    op.drop_table("sessions")
    op.drop_table("api_keys")
    op.drop_table("users")