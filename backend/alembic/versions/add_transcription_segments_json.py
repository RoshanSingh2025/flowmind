"""add_transcription_segments_json

Revision ID: add_transcription_segments_json
Revises: increase_password_hash_length
Create Date: 2026-12-01 00:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "add_transcription_segments_json"
down_revision: str | None = "increase_password_hash_length"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "uploads",
        sa.Column("transcription_segments_json", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("uploads", "transcription_segments_json")
