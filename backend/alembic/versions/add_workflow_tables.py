"""add_workflow_tables

Revision ID: add_workflow_tables
Revises: 8f1a2b3c4d5e
Create Date: 2026-11-25 00:00:00.000000

"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "add_workflow_tables"
down_revision: str | None = "8f1a2b3c4d5e"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    # Create workflows table
    op.create_table(
        "workflows",
        sa.Column(
            "workflow_id",
            sa.String(length=36),
            nullable=False,
        ),
        sa.Column(
            "workflow_title",
            sa.String(length=255),
            nullable=False,
        ),
        sa.Column(
            "application_context",
            sa.String(length=500),
            nullable=True,
        ),
        sa.Column(
            "overview",
            sa.Text(),
            nullable=True,
        ),
        sa.Column(
            "prerequisites",
            sa.Text(),
            nullable=True,
        ),
        sa.Column(
            "required_permissions",
            sa.Text(),
            nullable=True,
        ),
        sa.Column(
            "status",
            sa.String(length=20),
            nullable=False,
        ),
        sa.Column(
            "steps_data",
            sa.Text(),
            nullable=True,
        ),
        sa.Column(
            "estimated_completion",
            sa.Float(),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("workflow_id"),
    )

    # Create workflow_steps table
    op.create_table(
        "workflow_steps",
        sa.Column(
            "step_id",
            sa.String(length=36),
            nullable=False,
        ),
        sa.Column(
            "workflow_id",
            sa.String(length=36),
            nullable=False,
        ),
        sa.Column(
            "step_number",
            sa.Integer(),
            nullable=False,
        ),
        sa.Column(
            "action_title",
            sa.String(length=500),
            nullable=False,
        ),
        sa.Column(
            "detailed_instructions",
            sa.Text(),
            nullable=True,
        ),
        sa.Column(
            "interface_location",
            sa.String(length=500),
            nullable=True,
        ),
        sa.Column(
            "user_action",
            sa.String(length=500),
            nullable=True,
        ),
        sa.Column(
            "expected_result",
            sa.Text(),
            nullable=True,
        ),
        sa.Column(
            "start_timestamp",
            sa.Float(),
            nullable=False,
        ),
        sa.Column(
            "end_timestamp",
            sa.Float(),
            nullable=True,
        ),
        sa.Column(
            "transcript_evidence",
            sa.Text(),
            nullable=True,
        ),
        sa.Column(
            "screenshot_evidence",
            sa.Text(),
            nullable=True,
        ),
        sa.Column(
            "confidence_assessment",
            sa.Float(),
            nullable=False,
        ),
        sa.Column(
            "review_required",
            sa.Boolean(),
            nullable=False,
        ),
        sa.Column(
            "user_approved",
            sa.Boolean(),
            nullable=True,
        ),
        sa.Column(
            "review_status",
            sa.String(length=20),
            nullable=False,
        ),
        sa.Column(
            "review_notes",
            sa.Text(),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["workflow_id"],
            ["workflows.workflow_id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("step_id"),
    )

    # Create indexes
    op.create_index(
        "ix_workflows_workflow_id",
        "workflows",
        ["workflow_id"],
        unique=True,
    )
    op.create_index(
        "ix_workflow_steps_workflow_id",
        "workflow_steps",
        ["workflow_id"],
    )
    op.create_index(
        "ix_workflow_steps_workflow_id_step_number",
        "workflow_steps",
        ["workflow_id", "step_number"],
        unique=True,
    )
    op.create_index(
        "ix_workflow_steps_step_id",
        "workflow_steps",
        ["step_id"],
    )


def downgrade() -> None:
    # Drop indexes first
    op.drop_index(
        "ix_workflow_steps_workflow_id_step_number",
        "workflow_steps",
    )
    op.drop_index(
        "ix_workflow_steps_step_id",
        "workflow_steps",
    )
    op.drop_index(
        "ix_workflow_steps_workflow_id",
        "workflow_steps",
    )
    op.drop_index(
        "ix_workflows_workflow_id",
        "workflows",
    )

    # Drop tables
    op.drop_table("workflow_steps")
    op.drop_table("workflows")