"""Screenshot annotation models.

Defines the canonical representation of annotations on extracted screenshots.
Annotations are stored separately from the original frames to preserve the
original screenshot while enabling rich visual markup for documentation.
"""

from __future__ import annotations

import enum
import uuid
from typing import TYPE_CHECKING

from sqlalchemy import (
    Enum as SQLEnum,
)
from sqlalchemy import (
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import (
    Mapped,
    Relationship,
    mapped_column,
)

from app.database.base import Base, TimestampMixin

if TYPE_CHECKING:
    from app.models.workflow import WorkflowStep


# --- Enum: Annotation Type ---


class AnnotationType(str, enum.Enum):
    """Type of annotation element."""

    ARROW = "arrow"  # Arrow pointing to UI element
    RECTANGLE = "rectangle"  # Rectangle highlighting an area
    MARKER = "marker"  # Numbered marker (1, 2, 3...)
    TEXT_LABEL = "text_label"  # Text label/description
    BLUR = "blur"  # Blur region for sensitive info
    HIGHLIGHT = "highlight"  # Semi-transparent highlight
    CALLOUT = "callout"  # Callout box with text


# --- Enum: Annotation Color ---


class AnnotationColor(str, enum.Enum):
    """Standard annotation colors."""

    RED = "red"
    BLUE = "blue"
    GREEN = "green"
    YELLOW = "yellow"
    ORANGE = "orange"
    PURPLE = "purple"
    PINK = "pink"
    BLACK = "black"
    WHITE = "white"


# --- Annotation Model ---


class FrameAnnotation(TimestampMixin, Base):
    """An annotation on a specific frame/screenshot.

    Each annotation is linked to a frame (by frame reference) and contains
    all geometric and styling information needed to render it.
    """

    __tablename__ = "frame_annotations"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )

    # Frame reference - links to a specific extracted frame
    frame_reference: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        index=True,
    )  # e.g., "frame_0", "step_1_frame_2", or frame file path

    # Workflow step this annotation belongs to (optional)
    step_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("workflow_steps.step_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # Annotation type and geometry
    annotation_type: Mapped[AnnotationType] = mapped_column(
        SQLEnum(AnnotationType, name="annotation_type", native_enum=False),
        nullable=False,
    )

    # Normalized coordinates (0-1) relative to frame dimensions
    x: Mapped[float] = mapped_column(Float, nullable=False)  # Left/top
    y: Mapped[float] = mapped_column(Float, nullable=False)
    width: Mapped[float] = mapped_column(Float, nullable=False)
    height: Mapped[float] = mapped_column(Float, nullable=False)

    # For arrows: end point (normalized)
    end_x: Mapped[float | None] = mapped_column(Float, nullable=True)
    end_y: Mapped[float | None] = mapped_column(Float, nullable=True)

    # For markers: the number
    marker_number: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # For text labels/callouts: the text content
    text: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Styling
    color: Mapped[AnnotationColor] = mapped_column(
        SQLEnum(AnnotationColor, name="annotation_color", native_enum=False),
        default=AnnotationColor.RED,
        nullable=False,
    )
    stroke_width: Mapped[float] = mapped_column(Float, default=2.0, nullable=False)
    fill_opacity: Mapped[float] = mapped_column(
        Float, default=0.0, nullable=False
    )  # 0 = outline only
    font_size: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Order for rendering (lower = rendered first)
    z_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # Metadata
    label: Mapped[str | None] = mapped_column(String(255), nullable=True)  # User-friendly label
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_sensitive: Mapped[bool] = mapped_column(default=False, nullable=False)  # For blur regions

    # Relationship to workflow step
    step: Mapped[WorkflowStep] = Relationship(
        back_populates="annotations",
        lazy="select",
    )

    __table_args__ = (Index("ix_frame_annotations_frame_step", "frame_reference", "step_id"),)

    def __repr__(self) -> str:
        return (
            f"<FrameAnnotation {self.id} type={self.annotation_type.value} "
            f"frame={self.frame_reference} step={self.step_id}>"
        )

    def to_dict(self) -> dict:
        """Convert annotation to dictionary for JSON serialization."""
        return {
            "id": self.id,
            "frame_reference": self.frame_reference,
            "step_id": self.step_id,
            "annotation_type": self.annotation_type.value,
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
            "end_x": self.end_x,
            "end_y": self.end_y,
            "marker_number": self.marker_number,
            "text": self.text,
            "color": self.color.value,
            "stroke_width": self.stroke_width,
            "fill_opacity": self.fill_opacity,
            "font_size": self.font_size,
            "z_index": self.z_index,
            "label": self.label,
            "description": self.description,
            "is_sensitive": self.is_sensitive,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }

    @classmethod
    def from_dict(cls, data: dict) -> FrameAnnotation:
        """Create annotation from dictionary."""
        return cls(
            frame_reference=data["frame_reference"],
            step_id=data.get("step_id"),
            annotation_type=AnnotationType(data["annotation_type"]),
            x=data["x"],
            y=data["y"],
            width=data["width"],
            height=data["height"],
            end_x=data.get("end_x"),
            end_y=data.get("end_y"),
            marker_number=data.get("marker_number"),
            text=data.get("text"),
            color=AnnotationColor(data.get("color", "red")),
            stroke_width=data.get("stroke_width", 2.0),
            fill_opacity=data.get("fill_opacity", 0.0),
            font_size=data.get("font_size"),
            z_index=data.get("z_index", 0),
            label=data.get("label"),
            description=data.get("description"),
            is_sensitive=data.get("is_sensitive", False),
        )


# --- Annotation Collection ---


class FrameAnnotationSet:
    """A collection of annotations for a single frame."""

    def __init__(self, frame_reference: str, annotations: list[FrameAnnotation] | None = None):
        self.frame_reference = frame_reference
        self.annotations = annotations or []

    def add(self, annotation: FrameAnnotation) -> None:
        self.annotations.append(annotation)

    def remove(self, annotation_id: str) -> bool:
        for i, ann in enumerate(self.annotations):
            if ann.id == annotation_id:
                self.annotations.pop(i)
                return True
        return False

    def get_by_type(self, annotation_type: AnnotationType) -> list[FrameAnnotation]:
        return [a for a in self.annotations if a.annotation_type == annotation_type]

    def to_dict(self) -> dict:
        return {
            "frame_reference": self.frame_reference,
            "annotations": [a.to_dict() for a in self.annotations],
        }

    @classmethod
    def from_dict(cls, data: dict) -> FrameAnnotationSet:
        annotations = [FrameAnnotation.from_dict(a) for a in data.get("annotations", [])]
        return cls(frame_reference=data["frame_reference"], annotations=annotations)


# --- Helper Functions ---


def compute_annotation_bounds(
    annotations: list[FrameAnnotation],
) -> tuple[float, float, float, float] | None:
    """Compute the bounding box of all annotations (normalized 0-1)."""
    if not annotations:
        return None

    min_x = min(a.x for a in annotations)
    min_y = min(a.y for a in annotations)
    max_x = max(a.x + a.width for a in annotations)
    max_y = max(a.y + a.height for a in annotations)

    return (min_x, min_y, max_x - min_x, max_y - min_y)


def filter_annotations_for_export(
    annotations: list[FrameAnnotation],
    include_sensitive: bool = False,
) -> list[FrameAnnotation]:
    """Filter annotations for export (e.g., exclude sensitive blur regions)."""
    if include_sensitive:
        return annotations
    return [a for a in annotations if not a.is_sensitive]
