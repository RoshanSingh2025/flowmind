"""increase_password_hash_length

Revision ID: increase_password_hash_length
Revises: add_user_model
Create Date: 2026-11-27 00:00:00.000000

"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "increase_password_hash_length"
down_revision: str | None = "add_user_model"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    # Increase password_hash column length from 128 to 256 for Argon2 hashes
    with op.batch_alter_table("users") as batch_op:
        batch_op.alter_column(
            "password_hash",
            existing_type=sa.String(length=128),
            type_=sa.String(length=256),
            nullable=False,
        )


def downgrade() -> None:
    # Revert password_hash column length back to 128
    # WARNING: This will truncate Argon2 hashes and break authentication!
    with op.batch_alter_table("users") as batch_op:
        batch_op.alter_column(
            "password_hash",
            existing_type=sa.String(length=256),
            type_=sa.String(length=128),
            nullable=False,
        )