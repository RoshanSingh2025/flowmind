"""align_postgres_timestamp_timezones

Revision ID: align_pg_timestamps_tz
Revises: add_transcription_segments_json
Create Date: 2026-12-01 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "align_pg_timestamps_tz"
down_revision: str | None = "add_transcription_segments_json"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

_TABLES = ("workflows", "workflow_steps", "frame_annotations")


def upgrade() -> None:
    for table_name in _TABLES:
        with op.batch_alter_table(table_name) as batch_op:
            batch_op.alter_column(
                "created_at",
                existing_type=sa.DateTime(),
                type_=sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            )
            batch_op.alter_column(
                "updated_at",
                existing_type=sa.DateTime(),
                type_=sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            )


def downgrade() -> None:
    for table_name in reversed(_TABLES):
        with op.batch_alter_table(table_name) as batch_op:
            batch_op.alter_column(
                "updated_at",
                existing_type=sa.DateTime(timezone=True),
                type_=sa.DateTime(),
                server_default=None,
                nullable=False,
            )
            batch_op.alter_column(
                "created_at",
                existing_type=sa.DateTime(timezone=True),
                type_=sa.DateTime(),
                server_default=None,
                nullable=False,
            )
