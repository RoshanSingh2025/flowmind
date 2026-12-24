"""add_annotations_table

Revision ID: add_annotations_table
Revises: add_workflow_id_to_uploads
Create Date: 2026-11-26 00:00:00.000000

"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "add_annotations_table"
down_revision: str | None = "add_workflow_id_to_uploads"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    # Create frame_annotations table
    op.create_table(
        "frame_annotations",
        sa.Column(
            "id",
            sa.String(length=36),
            nullable=False,
        ),
        sa.Column(
            "frame_reference",
            sa.String(length=100),
            nullable=False,
        ),
        sa.Column(
            "step_id",
            sa.String(length=36),
            sa.ForeignKey("workflow_steps.step_id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "annotation_type",
            sa.String(length=20),
            nullable=False,
        ),
        sa.Column(
            "x",
            sa.Float(),
            nullable=False,
        ),
        sa.Column(
            "y",
            sa.Float(),
            nullable=False,
        ),
        sa.Column(
            "width",
            sa.Float(),
            nullable=False,
        ),
        sa.Column(
            "height",
            sa.Float(),
            nullable=False,
        ),
        sa.Column(
            "end_x",
            sa.Float(),
            nullable=True,
        ),
        sa.Column(
            "end_y",
            sa.Float(),
            nullable=True,
        ),
        sa.Column(
            "marker_number",
            sa.Integer(),
            nullable=True,
        ),
        sa.Column(
            "text",
            sa.Text(),
            nullable=True,
        ),
        sa.Column(
            "color",
            sa.String(length=20),
            nullable=False,
        ),
        sa.Column(
            "stroke_width",
            sa.Float(),
            nullable=False,
            default=2.0,
        ),
        sa.Column(
            "fill_opacity",
            sa.Float(),
            nullable=False,
            default=0.0,
        ),
        sa.Column(
            "font_size",
            sa.Integer(),
            nullable=True,
        ),
        sa.Column(
            "z_index",
            sa.Integer(),
            nullable=False,
            default=0,
        ),
        sa.Column(
            "label",
            sa.String(length=255),
            nullable=True,
        ),
        sa.Column(
            "description",
            sa.Text(),
            nullable=True,
        ),
        sa.Column(
            "is_sensitive",
            sa.Boolean(),
            nullable=False,
            default=False,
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
        sa.PrimaryKeyConstraint("id"),
    )

    # Create indexes
    op.create_index(
        "ix_frame_annotations_frame_reference",
        "frame_annotations",
        ["frame_reference"],
    )
    op.create_index(
        "ix_frame_annotations_step_id",
        "frame_annotations",
        ["step_id"],
    )
    op.create_index(
        "ix_frame_annotations_frame_step",
        "frame_annotations",
        ["frame_reference", "step_id"],
    )


def downgrade() -> None:
    # Drop indexes
    op.drop_index(
        "ix_frame_annotations_frame_step",
        "frame_annotations",
    )
    op.drop_index(
        "ix_frame_annotations_step_id",
        "frame_annotations",
    )
    op.drop_index(
        "ix_frame_annotations_frame_reference",
        "frame_annotations",
    )

    # Drop table
    op.drop_table("frame_annotations")