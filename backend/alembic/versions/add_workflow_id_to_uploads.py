"""add_workflow_id_to_uploads

Revision ID: add_workflow_id_to_uploads
Revises: add_evidence_fields
Create Date: 2026-11-26 00:00:00.000000

"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "add_workflow_id_to_uploads"
down_revision: str | None = "add_evidence_fields"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    # Add workflow_id column and index to uploads table
    op.add_column(
        "uploads",
        sa.Column(
            "workflow_id",
            sa.String(length=36),
            nullable=True,
        ),
    )
    op.create_index("ix_uploads_workflow_id", "uploads", ["workflow_id"])


def downgrade() -> None:
    op.drop_index("ix_uploads_workflow_id", table_name="uploads")
    with op.batch_alter_table("uploads") as batch_op:
        batch_op.drop_column("workflow_id")