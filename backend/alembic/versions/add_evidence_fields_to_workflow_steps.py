"""add_evidence_fields_to_workflow_steps

Revision ID: add_evidence_fields
Revises: add_workflow_tables
Create Date: 2026-11-26 00:00:00.000000

"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "add_evidence_fields"
down_revision: str | None = "add_workflow_tables"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    # Add evidence_type column
    op.add_column(
        "workflow_steps",
        sa.Column(
            "evidence_type",
            sa.String(length=20),
            nullable=False,
            server_default="uncertain",
        ),
    )

    # Add evidence_completeness column
    op.add_column(
        "workflow_steps",
        sa.Column(
            "evidence_completeness",
            sa.String(length=20),
            nullable=False,
            server_default="minimal",
        ),
    )

    # Add action_type column
    op.add_column(
        "workflow_steps",
        sa.Column(
            "action_type",
            sa.String(length=20),
            nullable=False,
            server_default="uncertain",
        ),
    )

    # Add uncertainty_explanation column
    op.add_column(
        "workflow_steps",
        sa.Column(
            "uncertainty_explanation",
            sa.Text(),
            nullable=True,
        ),
    )

    # Add missing_evidence column
    op.add_column(
        "workflow_steps",
        sa.Column(
            "missing_evidence",
            sa.Text(),
            nullable=True,
        ),
    )

    # Add contradictory_evidence column
    op.add_column(
        "workflow_steps",
        sa.Column(
            "contradictory_evidence",
            sa.Text(),
            nullable=True,
        ),
    )


def downgrade() -> None:
    # Drop columns in reverse order
    op.drop_column("workflow_steps", "contradictory_evidence")
    op.drop_column("workflow_steps", "missing_evidence")
    op.drop_column("workflow_steps", "uncertainty_explanation")
    op.drop_column("workflow_steps", "action_type")
    op.drop_column("workflow_steps", "evidence_completeness")
    op.drop_column("workflow_steps", "evidence_type")