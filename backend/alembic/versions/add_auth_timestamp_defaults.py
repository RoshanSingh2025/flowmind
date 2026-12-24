"""add_auth_timestamp_defaults

Revision ID: add_auth_ts_defaults
Revises: align_pg_timestamps_tz
Create Date: 2026-12-02 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "add_auth_ts_defaults"
down_revision: str | None = "align_pg_timestamps_tz"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

_AUTH_TABLES = ("users", "api_keys", "sessions")


def upgrade() -> None:
    for table_name in _AUTH_TABLES:
        with op.batch_alter_table(table_name) as batch_op:
            batch_op.alter_column(
                "created_at",
                existing_type=sa.DateTime(timezone=True),
                type_=sa.DateTime(timezone=True),
                existing_nullable=False,
                server_default=sa.func.now(),
                nullable=False,
            )
            batch_op.alter_column(
                "updated_at",
                existing_type=sa.DateTime(timezone=True),
                type_=sa.DateTime(timezone=True),
                existing_nullable=False,
                server_default=sa.func.now(),
                nullable=False,
            )


def downgrade() -> None:
    for table_name in reversed(_AUTH_TABLES):
        with op.batch_alter_table(table_name) as batch_op:
            batch_op.alter_column(
                "updated_at",
                existing_type=sa.DateTime(timezone=True),
                type_=sa.DateTime(timezone=True),
                existing_nullable=False,
                server_default=None,
                nullable=False,
            )
            batch_op.alter_column(
                "created_at",
                existing_type=sa.DateTime(timezone=True),
                type_=sa.DateTime(timezone=True),
                existing_nullable=False,
                server_default=None,
                nullable=False,
            )
