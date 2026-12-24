"""Multimodal reasoning service that correlates audio and visual evidence.

This is the core intelligence layer that determines:
- What the speaker instructed (from transcript)
- What action is visible (from visual analysis)
- When the action occurred
- Which interface element was involved
- What changed afterward
- What result was expected
- Whether the action is supported by evidence

It distinguishes between:
1. Directly observed visual actions (explicit)
2. Explicitly spoken instructions (explicit)
3. Actions supported by both sources (corroborated)
4. Reasonable but uncertain inferences (inferred)
5. Contradictory or missing evidence (flagged for review)
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import structlog

from app.models.workflow import (
    compute_confidence_level as compute_confidence_level,
)
from app.models.workflow import (
    compute_overall_review_status as compute_overall_review_status,
)

if TYPE_CHECKING:
    from app.services.visual_analysis_service import FrameAnalysis

logger = structlog.get_logger(__name__)

_NON_LATIN_ALPHA_RE = re.compile(r"[^\x00-\u024F\d\s\W_]", re.UNICODE)
_ALPHA_CHAR_RE = re.compile(r"[^\W\d_]", re.UNICODE)
_TRAILING_FILLER_WORDS: frozenset[str] = frozenset(
    {
        "in",
        "on",
        "to",
        "at",
        "by",
        "for",
        "from",
        "with",
        "of",
        "the",
        "a",
        "an",
        "and",
        "or",
        "then",
        "that",
        "this",
        "it",
        "is",
        "are",
        "be",
        "so",
        "as",
        "into",
        "when",
        "while",
        "where",
        "which",
        "your",
        "my",
        "our",
        "their",
    }
)
_ACTION_EQUIVALENCE_STOP_WORDS: frozenset[str] = _TRAILING_FILLER_WORDS | frozenset(
    {
        "user",
        "click",
        "clicked",
        "clicking",
        "select",
        "selected",
        "selecting",
        "choose",
        "chosen",
        "open",
        "opened",
        "opening",
        "switch",
        "switched",
        "tap",
        "tapped",
        "press",
        "pressed",
        "navigate",
        "navigated",
        "go",
        "went",
        "now",
        "next",
        "first",
        "finally",
        "bar",
        "top",
        "left",
        "right",
        "bottom",
        "screen",
        "page",
    }
)
_ACTION_VERB_PATTERNS: tuple[tuple[str, str], ...] = (
    ("click", "Click"),
    ("select", "Select"),
    ("choose", "Choose"),
    ("open", "Open"),
    ("close", "Close"),
    ("save", "Save"),
    ("delete", "Delete"),
    ("remove", "Remove"),
    ("submit", "Submit"),
    ("press", "Press"),
    ("type", "Type"),
    ("enter", "Enter"),
    ("navigate", "Navigate to"),
    ("go to", "Go to"),
    ("scroll", "Scroll"),
    ("configure", "Configure"),
    ("create", "Create"),
    ("update", "Update"),
    ("upload", "Upload"),
    ("download", "Download"),
    ("search", "Search"),
    ("filter", "Filter"),
    ("enable", "Enable"),
    ("disable", "Disable"),
    ("check", "Check"),
    ("verify", "Verify"),
    ("review", "Review"),
    ("export", "Export"),
    ("import", "Import"),
    ("run", "Run"),
    ("start", "Start"),
    ("stop", "Stop"),
)

# --- Evidence Source Types ---

SOURCE_AUDIO = "audio"
SOURCE_VISUAL = "visual"
SOURCE_BOTH = "both"
SOURCE_INFERRED = "inferred"
SOURCE_UNCERTAIN = "uncertain"
SOURCE_CONTRADICTORY = "contradictory"

# --- Evidence Action Types ---

ACTION_EXPLICIT_AUDIO = "explicit_audio"  # Speaker explicitly said to do this
ACTION_EXPLICIT_VISUAL = "explicit_visual"  # Clearly visible in frame
ACTION_CORROBORATED = "corroborated"  # Both audio and visual agree
ACTION_INFERRED = "inferred"  # Reasonable inference, not directly observed
ACTION_UNCERTAIN = "uncertain"  # Conflicting or missing evidence


@dataclass(frozen=True, slots=True)
class EvidenceSegment:
    """A segment of evidence with source, timestamp, and text/content."""

    source: str  # SOURCE_AUDIO, SOURCE_VISUAL, SOURCE_BOTH, etc.
    timestamp_start: float
    timestamp_end: float
    text: str
    confidence: float = 1.0
    evidence_type: str = "unknown"  # transcript, visual_analysis, etc.
    action_type: str | None = None  # ACTION_EXPLICIT_AUDIO, etc.
    frame_index: int | None = None
    application_id: str | None = None
    ui_elements: tuple[str, ...] = ()
    detected_action_descriptions: tuple[str, ...] = ()
    is_uncertain: bool = False

    def __repr__(self) -> str:
        return (
            f"<EvidenceSegment source={self.source} "
            f"t={self.timestamp_start:.2f}-{self.timestamp_end:.2f}s "
            f"conf={self.confidence:.2f} type={self.evidence_type}>"
        )


@dataclass(frozen=True, slots=True)
class MatchedEvidence:
    """A pair of correlated audio and visual evidence segments."""

    audio_segment: EvidenceSegment | None
    visual_segment: EvidenceSegment | None
    temporal_distance: float
    match_confidence: float
    agreement: str  # "agree", "partial", "disagree", "audio_only", "visual_only"


@dataclass(frozen=True, slots=True)
class InferredStep:
    """A reconstructed workflow step with evidence and confidence."""

    step_id: str
    step_number: int
    action_title: str
    detailed_instructions: str
    interface_location: str | None
    user_action: str
    expected_result: str
    start_timestamp: float
    end_timestamp: float
    transcript_evidence: list[str]
    screenshot_evidence: list[str]
    evidence_sources: list[str]  # List of SOURCE_* for each evidence piece
    action_type: str  # ACTION_EXPLICIT_AUDIO, ACTION_CORROBORATED, etc.
    confidence_assessment: float
    review_required: bool
    user_approved: bool | None = None
    uncertainty_explanation: str | None = None
    missing_evidence: list[str] = field(default_factory=list)
    contradictory_evidence: list[str] = field(default_factory=list)

    def __repr__(self) -> str:
        return (
            f"<InferredStep number={self.step_number} "
            f"title={self.action_title!r} "
            f"type={self.action_type} "
            f"conf={self.confidence_assessment:.2f} "
            f"review={self.review_required}>"
        )

    @property
    def is_explicit(self) -> bool:
        """True if this step is based on explicit evidence (not inferred)."""
        return self.action_type in (
            ACTION_EXPLICIT_AUDIO,
            ACTION_EXPLICIT_VISUAL,
            ACTION_CORROBORATED,
        )

    @property
    def is_corroborated(self) -> bool:
        """True if both audio and visual evidence support this step."""
        return self.action_type == ACTION_CORROBORATED


@dataclass(frozen=True, slots=True)
class MultimodalCorrelationResult:
    """Result of correlating audio and visual evidence."""

    upload_id: str
    workflow_steps: tuple[InferredStep, ...]
    audio_evidence: tuple[EvidenceSegment, ...]
    visual_evidence: tuple[EvidenceSegment, ...]
    matched_evidence: tuple[MatchedEvidence, ...]
    unresolved_disagreements: tuple[str, ...]
    missing_visual_evidence: tuple[EvidenceSegment, ...]  # Audio with no visual match
    missing_audio_evidence: tuple[EvidenceSegment, ...]  # Visual with no audio match
    processing_time_seconds: float
    confidence_metrics: dict[str, float]
    error: str | None = None


class MultimodalReasoningError(Exception):
    """Raised when multimodal reasoning fails."""


class MultimodalReasoningService:
    """Correlates audio transcript with visual frame analysis to reconstruct
    ordered workflow steps with evidence.

    Key improvements in v2:
    - Configurable temporal correlation windows
    - Explicit vs inferred action classification
    - Missing evidence detection
    - Contradiction detection
    - Better action ordering based on timestamps
    - Uncertainty explanations for each step
    """

    def __init__(
        self,
        *,
        correlation_window_seconds: float = 3.0,
        ui_change_window_seconds: float = 1.5,
        min_correlation_confidence: float = 0.6,
        disagreement_threshold: float = 0.3,
    ) -> None:
        self.correlation_window_seconds = correlation_window_seconds
        self.ui_change_window_seconds = ui_change_window_seconds
        self.min_correlation_confidence = min_correlation_confidence
        self.disagreement_threshold = disagreement_threshold
        self._step_counter = 0

    def correlate(
        self,
        transcript_segments: list[EvidenceSegment],
        visual_analyses: tuple[FrameAnalysis, ...],
    ) -> MultimodalCorrelationResult:
        """Correlate audio and visual evidence to reconstruct workflow steps.

        Args:
            transcript_segments: List of transcript evidence segments with timestamps.
            visual_analyses: Tuple of FrameAnalysis objects from keyframe analysis.

        Returns:
            MultimodalCorrelationResult with reconstructed workflow steps
            and correlated evidence.
        """
        start_time = time.time()
        self._step_counter = 0

        # Index visual evidence by timestamp
        visual_by_timestamp: list[tuple[float, FrameAnalysis]] = []
        for analysis in visual_analyses:
            if not analysis.error:
                visual_by_timestamp.append((analysis.timestamp_seconds, analysis))
        visual_by_timestamp.sort(key=lambda x: x[0])

        # Index audio evidence by timestamp
        audio_by_timestamp: list[EvidenceSegment] = list(transcript_segments)
        audio_by_timestamp.sort(key=lambda x: x.timestamp_start)

        # Find temporal correlations with configurable windows
        matched = self._find_temporal_correlations(
            audio_by_timestamp,
            visual_by_timestamp,
        )

        # Identify missing evidence
        missing_visual = self._find_missing_visual_evidence(audio_by_timestamp, visual_by_timestamp)
        missing_audio = self._find_missing_audio_evidence(audio_by_timestamp, visual_by_timestamp)

        # Identify disagreements between audio and visual
        disagreements = self._identify_disagreements(matched)

        # Reconstruct workflow steps from correlated evidence
        steps = self._reconstruct_workflow_steps(
            matched,
            missing_visual,
            missing_audio,
        )

        end_time = time.time()
        processing_time = round(end_time - start_time, 2)

        # Compute confidence metrics
        confidence_metrics = self._compute_confidence_metrics(
            steps,
            matched,
            missing_visual,
            missing_audio,
            disagreements,
        )

        result = MultimodalCorrelationResult(
            upload_id="",
            workflow_steps=tuple(steps) if steps else (),
            audio_evidence=tuple(audio_by_timestamp),
            visual_evidence=tuple(analysis for _, analysis in visual_by_timestamp),
            matched_evidence=tuple(matched),
            unresolved_disagreements=tuple(disagreements),
            missing_visual_evidence=tuple(missing_visual),
            missing_audio_evidence=tuple(missing_audio),
            processing_time_seconds=processing_time,
            confidence_metrics=confidence_metrics,
        )

        logger.info(
            "multimodal_correlation_complete",
            audio_segments=len(audio_by_timestamp),
            visual_analyses=len(visual_by_timestamp),
            matched_pairs=len(matched),
            workflow_steps=len(steps),
            missing_visual=len(missing_visual),
            missing_audio=len(missing_audio),
            disagreements=len(disagreements),
            processing_time=processing_time,
        )

        return result

    @staticmethod
    def _segment_time_distance(timestamp: float, audio_seg: EvidenceSegment) -> float:
        """Compute distance from a visual timestamp to an audio segment interval."""
        if audio_seg.timestamp_start <= timestamp <= audio_seg.timestamp_end:
            return 0.0
        return min(
            abs(timestamp - audio_seg.timestamp_start),
            abs(timestamp - audio_seg.timestamp_end),
        )

    def _build_visual_segment(
        self,
        visual_ts: float,
        visual_analysis: FrameAnalysis,
        confidence: float,
    ) -> EvidenceSegment:
        ui_elements = tuple(
            f"{elem.element_type}: {elem.label}".strip(": ") if elem.label else elem.element_type
            for elem in visual_analysis.interface_elements
            if elem.label or elem.element_type != "unknown"
        )
        detected_actions = tuple(
            (action.description or action.action_type).strip()
            for action in visual_analysis.detected_actions
            if (action.description and action.description.strip())
            or (action.action_type and action.action_type != "unknown")
        )
        return EvidenceSegment(
            source=SOURCE_VISUAL,
            timestamp_start=max(0.0, visual_ts - self.ui_change_window_seconds),
            timestamp_end=visual_ts + self.ui_change_window_seconds,
            text=(visual_analysis.visible_text or "").strip(),
            confidence=confidence,
            evidence_type="visual_analysis",
            action_type=ACTION_EXPLICIT_VISUAL if visual_analysis.detected_actions else None,
            frame_index=getattr(visual_analysis, "frame_index", None),
            application_id=getattr(visual_analysis, "application_id", None),
            ui_elements=ui_elements,
            detected_action_descriptions=detected_actions,
            is_uncertain=bool(getattr(visual_analysis, "uncertain", False)),
        )

    def _find_temporal_correlations(
        self,
        audio_segments: list[EvidenceSegment],
        visual_segments: list[tuple[float, FrameAnalysis]],
    ) -> list[MatchedEvidence]:
        """Find temporal correlations between audio and visual evidence.

        Each audio segment is paired once with its closest visual frame (if within
        the correlation window). Unmatched visual frames remain `visual_only`
        without duplicating existing audio segments.
        """
        matched: list[MatchedEvidence] = []

        for audio_seg in audio_segments:
            best_visual: tuple[float, FrameAnalysis] | None = None
            best_diff = float("inf")
            best_visual_confidence = 0.0

            # Find closest visual match overlapping or near the audio interval
            for visual_ts, visual_analysis in visual_segments:
                time_diff = self._segment_time_distance(visual_ts, audio_seg)
                if time_diff <= self.correlation_window_seconds and time_diff < best_diff:
                    best_diff = time_diff
                    best_visual = (visual_ts, visual_analysis)
                    best_visual_confidence = 1.0 if not visual_analysis.error else 0.3

            if best_visual is not None:
                visual_ts, visual_analysis = best_visual
                agreement = self._assess_agreement(audio_seg, visual_analysis)
                match_confidence = self._compute_match_confidence(
                    audio_seg, visual_analysis, best_diff, agreement
                )

                matched.append(
                    MatchedEvidence(
                        audio_segment=audio_seg,
                        visual_segment=self._build_visual_segment(
                            visual_ts, visual_analysis, best_visual_confidence
                        ),
                        temporal_distance=best_diff,
                        match_confidence=match_confidence,
                        agreement=agreement,
                    )
                )
            else:
                matched.append(
                    MatchedEvidence(
                        audio_segment=audio_seg,
                        visual_segment=None,
                        temporal_distance=float("inf"),
                        match_confidence=audio_seg.confidence * 0.5,
                        agreement="audio_only",
                    )
                )

        # Track frames already paired above so we never clone audio onto them
        matched_frame_indices = {
            m.visual_segment.frame_index
            for m in matched
            if m.visual_segment and m.visual_segment.frame_index is not None
        }
        matched_timestamps = {
            round(m.visual_segment.timestamp_start + self.ui_change_window_seconds, 2)
            for m in matched
            if m.visual_segment and m.visual_segment.frame_index is None
        }

        for visual_ts, visual_analysis in visual_segments:
            if visual_analysis.error:
                continue

            frame_idx = getattr(visual_analysis, "frame_index", None)
            already_matched = (
                frame_idx in matched_frame_indices
                if frame_idx is not None
                else round(visual_ts, 2) in matched_timestamps
            )
            if already_matched:
                continue

            # Keep unmatched visuals strictly visual-only (do NOT duplicate closest_audio)
            closest_diff = min(
                (self._segment_time_distance(visual_ts, a) for a in audio_segments),
                default=float("inf"),
            )
            matched.append(
                MatchedEvidence(
                    audio_segment=None,
                    visual_segment=self._build_visual_segment(visual_ts, visual_analysis, 0.8),
                    temporal_distance=closest_diff,
                    match_confidence=(
                        0.65 if closest_diff <= self.correlation_window_seconds * 2 else 0.55
                    ),
                    agreement="visual_only",
                )
            )

        return matched

    def _assess_agreement(
        self,
        audio_seg: EvidenceSegment | None,
        visual_analysis: FrameAnalysis,
    ) -> str:
        """Assess whether audio and visual evidence agree, using elements and actions."""
        if audio_seg is None:
            return "visual_only"
        if visual_analysis.error:
            return "audio_only"

        audio_text = audio_seg.text.lower()
        element_labels = " ".join(
            (e.label or "") for e in visual_analysis.interface_elements if e.label
        ).lower()
        action_descs = " ".join(
            f"{a.action_type} {a.description or ''}" for a in visual_analysis.detected_actions
        ).lower()
        ocr_text = (visual_analysis.visible_text or "").lower()
        combined_visual = " ".join(
            part for part in (element_labels, action_descs, ocr_text) if part
        )

        if audio_text and combined_visual:
            # Check for explicit contradiction with word boundaries first, skipping
            # sentences that legitimately narrate a transition using both verbs.
            contradiction_pairs = (
                ("error", "success"),
                ("save", "discard"),
                ("delete", "create"),
                ("open", "close"),
                ("enable", "disable"),
            )
            for word1, word2 in contradiction_pairs:
                p1 = re.compile(rf"\b{word1}(?:s|ed|d|ing)?\b")
                p2 = re.compile(rf"\b{word2}(?:s|ed|d|ing)?\b")
                audio_has_1 = bool(p1.search(audio_text))
                audio_has_2 = bool(p2.search(audio_text))
                vis_has_1 = bool(p1.search(combined_visual))
                vis_has_2 = bool(p2.search(combined_visual))
                # Only flag when audio asserts one pole exclusively and visual asserts the opposite
                if audio_has_1 and not audio_has_2 and vis_has_2 and not vis_has_1:
                    return "disagree"
                if audio_has_2 and not audio_has_1 and vis_has_1 and not vis_has_2:
                    return "disagree"

            action_keywords = (
                "click",
                "select",
                "open",
                "close",
                "save",
                "delete",
                "type",
                "enter",
                "press",
                "export",
                "upload",
                "submit",
            )
            audio_has_action = any(re.search(rf"\b{kw}\w*\b", audio_text) for kw in action_keywords)
            visual_has_action = len(visual_analysis.detected_actions) > 0 or any(
                re.search(rf"\b{kw}\w*\b", combined_visual) for kw in action_keywords
            )

            stop_words = {
                "the",
                "a",
                "an",
                "to",
                "on",
                "in",
                "of",
                "and",
                "or",
                "is",
                "it",
                "for",
                "with",
                "this",
                "that",
            }
            audio_tokens = {
                tok for tok in re.findall(r"[a-z0-9_]+", audio_text) if tok not in stop_words
            }
            visual_tokens = {
                tok for tok in re.findall(r"[a-z0-9_]+", combined_visual) if tok not in stop_words
            }
            common = audio_tokens & visual_tokens
            if audio_has_action and visual_has_action and len(common) >= 2:
                return "agree"
            if common and visual_analysis.interface_elements:
                element_tokens = {
                    tok
                    for tok in re.findall(r"[a-z0-9_]+", element_labels)
                    if tok not in stop_words
                }
                if audio_tokens & element_tokens:
                    return "agree"

        if audio_text and not combined_visual:
            return "audio_only"
        if combined_visual and not audio_text:
            return "visual_only"

        return "partial"

    def _compute_match_confidence(
        self,
        audio_seg: EvidenceSegment | None,
        visual_analysis: FrameAnalysis,
        temporal_distance: float,
        agreement: str,
    ) -> float:
        """Compute confidence score for a matched pair."""
        base_confidence = 0.5

        # Temporal proximity bonus
        if temporal_distance < 0.5:
            base_confidence += 0.2
        elif temporal_distance < 1.0:
            base_confidence += 0.15
        elif temporal_distance < 2.0:
            base_confidence += 0.1

        # Agreement bonus/penalty
        if agreement == "agree":
            base_confidence += 0.25
        elif agreement == "partial":
            base_confidence += 0.1
        elif agreement == "disagree":
            base_confidence -= 0.3
        elif agreement in ("audio_only", "visual_only"):
            base_confidence -= 0.1

        # Audio confidence factor
        if audio_seg:
            base_confidence *= 0.5 + audio_seg.confidence * 0.5

        # Visual confidence factor
        if not visual_analysis.error:
            base_confidence *= 1.1
        else:
            base_confidence *= 0.5

        return max(0.0, min(1.0, base_confidence))

    def _find_missing_visual_evidence(
        self,
        audio_segments: list[EvidenceSegment],
        visual_segments: list[tuple[float, FrameAnalysis]],
    ) -> list[EvidenceSegment]:
        """Find audio segments that have no corresponding visual evidence."""
        missing: list[EvidenceSegment] = []

        for audio_seg in audio_segments:
            has_visual = any(
                self._segment_time_distance(visual_ts, audio_seg) <= self.correlation_window_seconds
                for visual_ts, _ in visual_segments
            )

            if not has_visual:
                missing.append(
                    EvidenceSegment(
                        source=SOURCE_UNCERTAIN,
                        timestamp_start=audio_seg.timestamp_start,
                        timestamp_end=audio_seg.timestamp_end,
                        text=f"[NO VISUAL EVIDENCE] {audio_seg.text}",
                        confidence=audio_seg.confidence * 0.5,
                        evidence_type="transcript",
                        action_type=ACTION_UNCERTAIN,
                    )
                )

        return missing

    def _find_missing_audio_evidence(
        self,
        audio_segments: list[EvidenceSegment],
        visual_segments: list[tuple[float, FrameAnalysis]],
    ) -> list[EvidenceSegment]:
        """Find visual segments that have no corresponding audio evidence."""
        missing: list[EvidenceSegment] = []

        for visual_ts, visual_analysis in visual_segments:
            if visual_analysis.error or not visual_analysis.detected_actions:
                continue

            has_audio = any(
                self._segment_time_distance(visual_ts, audio_seg) <= self.correlation_window_seconds
                for audio_seg in audio_segments
            )

            if not has_audio:
                action_desc = ", ".join(
                    a.description or a.action_type for a in visual_analysis.detected_actions
                )
                missing.append(
                    EvidenceSegment(
                        source=SOURCE_UNCERTAIN,
                        timestamp_start=max(0.0, visual_ts - self.ui_change_window_seconds),
                        timestamp_end=visual_ts + self.ui_change_window_seconds,
                        text=f"[NO AUDIO EVIDENCE] Visual action: {action_desc}",
                        confidence=0.7,
                        evidence_type="visual_analysis",
                        action_type=ACTION_INFERRED,
                    )
                )

        return missing

    def _identify_disagreements(
        self,
        matched: list[MatchedEvidence],
    ) -> list[str]:
        """Identify disagreements between audio and visual evidence."""
        disagreements: list[str] = []

        for match in matched:
            if match.agreement == "disagree":
                audio_text = match.audio_segment.text if match.audio_segment else "none"
                visual_text = match.visual_segment.text if match.visual_segment else "none"
                ts = (
                    match.audio_segment.timestamp_start
                    if match.audio_segment
                    else (match.visual_segment.timestamp_start if match.visual_segment else 0)
                )
                disagreements.append(
                    f"At {ts:.1f}s: Audio says '{audio_text[:60]}' "
                    f"but visual shows '{visual_text[:60]}'"
                )

        return disagreements

    def _reconstruct_workflow_steps(
        self,
        matched: list[MatchedEvidence],
        missing_visual: list[EvidenceSegment],
        missing_audio: list[EvidenceSegment],
    ) -> list[InferredStep]:
        """Reconstruct ordered workflow steps from correlated evidence.

        Groups temporally adjacent evidence into steps, classifies
        each step as explicit/corroborated/inferred/uncertain.
        """
        if not matched:
            return []

        self._step_counter = 0
        steps: list[InferredStep] = []

        # Group matched evidence by temporal proximity
        groups = self._group_evidence_temporally(matched)

        for group in groups:
            step = self._build_step_from_group(group, missing_visual, missing_audio)
            if step is not None:
                steps.append(step)

        # Sort by start timestamp
        steps.sort(key=lambda s: s.start_timestamp)

        return steps

    def _group_evidence_temporally(
        self,
        matched: list[MatchedEvidence],
    ) -> list[list[MatchedEvidence]]:
        """Group correlated evidence into coherent workflow steps.

        Merges mid-sentence continuations and attaches corroborating keyframes
        overlapping an active step while keeping distinct sequential or
        repeated user actions separate.
        """
        if not matched:
            return []

        def get_start_ts(match: MatchedEvidence) -> float:
            if match.audio_segment:
                return match.audio_segment.timestamp_start
            if match.visual_segment:
                return match.visual_segment.timestamp_start + self.ui_change_window_seconds
            return 0.0

        def get_end_ts(match: MatchedEvidence) -> float:
            if match.audio_segment:
                return match.audio_segment.timestamp_end
            if match.visual_segment:
                return match.visual_segment.timestamp_end - self.ui_change_window_seconds
            return 0.0

        sorted_matches = sorted(
            matched,
            key=lambda m: (get_start_ts(m), 0 if m.audio_segment else 1),
        )

        groups: list[list[MatchedEvidence]] = []
        current_group: list[MatchedEvidence] = [sorted_matches[0]]

        for match in sorted_matches[1:]:
            group_start_ts = min(get_start_ts(m) for m in current_group)
            group_end_ts = max(get_end_ts(m) for m in current_group)
            match_start_ts = get_start_ts(match)
            match_end_ts = get_end_ts(match)
            gap = match_start_ts - group_end_ts

            last_audio = next(
                (m.audio_segment for m in reversed(current_group) if m.audio_segment),
                None,
            )

            # Attach nearby visual-only frames when passive, lacking conflicting action,
            # repeating the exact same visual action, or overlapping the spoken action
            # target already represented in the current group (e.g., "open the Settings tab"
            # corroborated + "User selected the Settings tab" visual-only).
            if match.audio_segment is None and match.visual_segment is not None:
                has_distinct_action = bool(match.visual_segment.detected_action_descriptions)
                has_group_visual = any(m.visual_segment is not None for m in current_group)
                near_group = (
                    gap <= self.correlation_window_seconds
                    and match_start_ts >= group_start_ts - 1.0
                )
                existing_group_actions = {
                    act.strip().lower()
                    for m in current_group
                    if m.visual_segment is not None
                    for act in m.visual_segment.detected_action_descriptions
                }
                incoming_actions = {
                    act.strip().lower() for act in match.visual_segment.detected_action_descriptions
                }
                same_visual_action = bool(
                    incoming_actions and incoming_actions.issubset(existing_group_actions)
                )
                group_audio_text = " ".join(
                    m.audio_segment.text for m in current_group if m.audio_segment is not None
                )
                incoming_target_tokens = self._action_target_tokens(" ".join(incoming_actions))
                group_target_tokens = self._action_target_tokens(
                    f"{group_audio_text} {' '.join(existing_group_actions)}"
                )
                overlapping_tokens = incoming_target_tokens & group_target_tokens
                same_target_as_group = bool(
                    incoming_target_tokens
                    and (
                        len(overlapping_tokens) >= 2
                        or (
                            len(incoming_target_tokens) == 1
                            and incoming_target_tokens.issubset(group_target_tokens)
                        )
                    )
                )
                if near_group and (
                    not has_distinct_action
                    or not has_group_visual
                    or same_visual_action
                    or same_target_as_group
                ):
                    current_group.append(match)
                    continue

            if match.audio_segment is not None and last_audio is not None:
                prev_text = last_audio.text.rstrip()
                prev_incomplete = bool(prev_text) and not prev_text.endswith((".", "!", "?"))
                prev_action = self._extract_action_from_text(last_audio.text)
                next_action = self._extract_action_from_text(match.audio_segment.text)
                distinct_verbs = bool(prev_action and next_action and prev_action != next_action)
                same_action_continuation = bool(
                    prev_action and next_action == prev_action and gap <= 1.5
                )

                if (
                    gap <= 2.0
                    and (match_end_ts - group_start_ts) <= 18.0
                    and not distinct_verbs
                    and (prev_incomplete or same_action_continuation)
                ):
                    current_group.append(match)
                    continue

            groups.append(current_group)
            current_group = [match]

        if current_group:
            groups.append(current_group)

        return groups

    @staticmethod
    def _is_latin_dominant(texts: list[str]) -> bool:
        """Return True if texts are predominantly Latin-script (e.g. English)."""
        joined = " ".join(texts)
        alpha = _ALPHA_CHAR_RE.findall(joined)
        if not alpha:
            return False
        non_latin = _NON_LATIN_ALPHA_RE.findall(joined)
        return (len(non_latin) / len(alpha)) < 0.15

    @staticmethod
    def _filter_visual_text_for_audio(visual_text: str, audio_is_latin: bool) -> str:
        """Exclude stray non-Latin OCR/subtitle text when spoken workflow is Latin-script."""
        text = " ".join((visual_text or "").split())
        if not text:
            return ""
        if not audio_is_latin:
            return text
        alpha = _ALPHA_CHAR_RE.findall(text)
        if not alpha:
            return text
        non_latin_ratio = len(_NON_LATIN_ALPHA_RE.findall(text)) / len(alpha)
        if non_latin_ratio > 0.3:
            latin_tokens = [tok for tok in text.split() if not _NON_LATIN_ALPHA_RE.search(tok)]
            return " ".join(latin_tokens).strip(" ,;:-|")
        return text

    def _build_step_from_group(
        self,
        group: list[MatchedEvidence],
        missing_visual: list[EvidenceSegment],
        missing_audio: list[EvidenceSegment],
    ) -> InferredStep | None:
        """Build a single InferredStep from a group of matched evidence."""
        if not group:
            return None

        # Deduplicate audio and visual segments while preserving chronological order
        audio_segments: list[EvidenceSegment] = []
        seen_audio_keys: set[tuple[float, float, str]] = set()
        for m in group:
            if m.audio_segment is not None:
                key = (
                    round(m.audio_segment.timestamp_start, 2),
                    round(m.audio_segment.timestamp_end, 2),
                    m.audio_segment.text.strip(),
                )
                if key not in seen_audio_keys:
                    seen_audio_keys.add(key)
                    audio_segments.append(m.audio_segment)

        visual_segments: list[EvidenceSegment] = []
        seen_visual_keys: set[int | float] = set()
        for m in group:
            if m.visual_segment is not None:
                vkey: int | float = (
                    m.visual_segment.frame_index
                    if m.visual_segment.frame_index is not None
                    else round(m.visual_segment.timestamp_start, 2)
                )
                if vkey not in seen_visual_keys:
                    seen_visual_keys.add(vkey)
                    visual_segments.append(m.visual_segment)

        group_start = min(
            (
                m.audio_segment.timestamp_start
                if m.audio_segment
                else m.visual_segment.timestamp_start if m.visual_segment else 0
            )
            for m in group
        )
        group_end = max(
            (
                m.audio_segment.timestamp_end
                if m.audio_segment
                else m.visual_segment.timestamp_end if m.visual_segment else 0
            )
            for m in group
        )

        group_missing_visual = [
            m.text for m in missing_visual if group_start <= m.timestamp_start <= group_end
        ]
        group_missing_audio = [
            m.text for m in missing_audio if group_start <= m.timestamp_start <= group_end
        ]

        has_audio = len(audio_segments) > 0
        has_visual = len(visual_segments) > 0
        has_agreement = any(m.agreement == "agree" for m in group)
        has_disagreement = any(m.agreement == "disagree" for m in group)
        has_visual_action_or_ui = any(
            seg.detected_action_descriptions or seg.ui_elements for seg in visual_segments
        )
        visual_marked_uncertain = any(seg.is_uncertain for seg in visual_segments)

        # Classify action type using ActionType-compatible values (never emit "both")
        if has_disagreement:
            action_type = SOURCE_CONTRADICTORY
            base_confidence = 0.3
        elif has_audio and has_visual and (has_agreement or has_visual_action_or_ui):
            action_type = ACTION_CORROBORATED
            base_confidence = 0.9 if has_agreement else 0.78
        elif has_audio and has_visual:
            action_type = ACTION_EXPLICIT_AUDIO
            base_confidence = 0.7
        elif has_audio and not has_visual:
            action_type = ACTION_EXPLICIT_AUDIO
            base_confidence = 0.6
        elif has_visual and not has_audio:
            action_type = ACTION_EXPLICIT_VISUAL
            base_confidence = 0.68 if has_visual_action_or_ui else 0.5
        else:
            action_type = ACTION_INFERRED
            base_confidence = 0.4

        avg_match_conf = sum(m.match_confidence for m in group) / len(group)
        confidence = (base_confidence + avg_match_conf) / 2

        if group_missing_visual:
            confidence -= 0.08 * min(2, len(group_missing_visual))
        if group_missing_audio:
            confidence -= 0.05 * min(2, len(group_missing_audio))
        if visual_marked_uncertain:
            confidence = min(confidence, 0.68)

        confidence = max(0.05, min(1.0, confidence))

        # Deduplicated evidence lists preserving spoken and visual frame order
        transcript_evidence: list[str] = []
        seen_texts: set[str] = set()
        for seg in audio_segments:
            txt = seg.text.strip()
            if txt and txt not in seen_texts:
                seen_texts.add(txt)
                transcript_evidence.append(txt)

        screenshot_evidence: list[str] = []
        seen_shots: set[str] = set()
        for seg in visual_segments:
            if seg.frame_index is not None:
                shot = f"frame_{seg.frame_index}"
                if shot not in seen_shots:
                    seen_shots.add(shot)
                    screenshot_evidence.append(shot)

        evidence_sources = []
        for m in group:
            if m.audio_segment and m.visual_segment:
                evidence_sources.append(SOURCE_BOTH)
            elif m.audio_segment:
                evidence_sources.append(SOURCE_AUDIO)
            elif m.visual_segment:
                evidence_sources.append(SOURCE_VISUAL)

        audio_is_latin = self._is_latin_dominant([s.text for s in audio_segments])

        action_title, detailed_instructions = self._derive_action_details(
            audio_segments,
            visual_segments,
            action_type,
            audio_is_latin=audio_is_latin,
        )
        user_action = self._derive_user_action(
            audio_segments,
            visual_segments,
            action_type,
            audio_is_latin=audio_is_latin,
        )
        expected_result = self._derive_expected_result(
            audio_segments,
            visual_segments,
            action_type,
            audio_is_latin=audio_is_latin,
        )
        interface_location = self._derive_interface_location(
            visual_segments,
            [s.text for s in audio_segments],
            audio_is_latin=audio_is_latin,
        )

        # Flag uncertainty whenever visual UI confirmation is absent or partial
        uncertainty_parts: list[str] = []
        if group_missing_visual or (has_audio and not has_visual):
            uncertainty_parts.append(
                "No corroborating keyframe visual analysis within correlation window"
            )
        elif has_audio and has_visual and not has_visual_action_or_ui:
            uncertainty_parts.append(
                "Visual frame shows screen/OCR context without a directly observed UI action"
            )
        elif visual_marked_uncertain:
            uncertainty_parts.append("Visual frame interpretation flagged as uncertain")
        if group_missing_audio or (has_visual and not has_audio):
            uncertainty_parts.append("No matching spoken instruction for visual segment")
        if has_disagreement:
            uncertainty_parts.append("Audio and visual evidence disagree")
        uncertainty_explanation = "; ".join(uncertainty_parts) if uncertainty_parts else None

        review_required = (
            confidence < 0.7
            or has_disagreement
            or visual_marked_uncertain
            or not has_visual
            or (has_audio and not has_visual_action_or_ui)
            or bool(group_missing_visual)
            or bool(group_missing_audio)
            or action_type in (ACTION_INFERRED, ACTION_UNCERTAIN, SOURCE_CONTRADICTORY)
        )

        self._step_counter += 1
        step_id = f"step_{self._step_counter:03d}"

        return InferredStep(
            step_id=step_id,
            step_number=self._step_counter,
            action_title=action_title,
            detailed_instructions=detailed_instructions,
            interface_location=interface_location,
            user_action=user_action,
            expected_result=expected_result,
            start_timestamp=round(group_start, 2),
            end_timestamp=round(group_end, 2),
            transcript_evidence=transcript_evidence,
            screenshot_evidence=screenshot_evidence,
            evidence_sources=evidence_sources,
            action_type=action_type,
            confidence_assessment=round(confidence, 2),
            review_required=review_required,
            uncertainty_explanation=uncertainty_explanation,
            missing_evidence=group_missing_visual + group_missing_audio,
            contradictory_evidence=[
                (
                    f"At {(m.audio_segment.timestamp_start if m.audio_segment else m.visual_segment.timestamp_start if m.visual_segment else 0):.1f}s: "  # noqa: E501
                    f"Audio '{m.audio_segment.text[:60] if m.audio_segment else 'none'}' vs "
                    f"Visual '{self._format_visual_snippet(m.visual_segment, audio_is_latin)}'"
                )
                for m in group
                if m.agreement == "disagree"
            ],
        )

    def _format_visual_snippet(
        self, visual_segment: EvidenceSegment | None, audio_is_latin: bool
    ) -> str:
        if not visual_segment:
            return "none"
        return self._filter_visual_text_for_audio(visual_segment.text, audio_is_latin)[:60]

    @staticmethod
    def _summarize_clause_title(text: str, *, prefix: str = "Review") -> str:
        """Build a concise title from spoken or visual prose without generic placeholders."""
        cleaned = " ".join((text or "").split()).strip()
        if not cleaned:
            return "Inspect unlabelled segment (uncertain)"

        clause = re.split(r"[.!?;]+", cleaned)[0].strip()
        clause = re.sub(
            r"^(?:and|but|so|then|now|okay|ok|well|however|meanwhile)\b[\s,]*",
            "",
            clause,
            flags=re.IGNORECASE,
        ).strip()
        if not clause:
            clause = cleaned

        words = clause.split()
        trimmed = words[:7]
        while len(trimmed) > 1 and trimmed[-1].strip(",:-").lower() in _TRAILING_FILLER_WORDS:
            trimmed.pop()
        excerpt = " ".join(trimmed).rstrip(",:-")
        if len(words) > len(trimmed):
            excerpt = f"{excerpt}..."
        if excerpt:
            excerpt = excerpt[0].upper() + excerpt[1:]
        return f"{prefix}: {excerpt}" if prefix else excerpt

    @staticmethod
    def _action_target_tokens(text: str) -> set[str]:
        """Extract meaningful target-element tokens (excluding generic verbs/fillers)."""
        tokens = re.findall(r"[a-z0-9_]+", (text or "").lower())
        return {tok for tok in tokens if len(tok) > 1 and tok not in _ACTION_EQUIVALENCE_STOP_WORDS}

    @staticmethod
    def _clean_action_target(raw_target: str) -> str:
        """Trim dangling prepositions/articles and stop at clause boundaries."""
        # Cut before trailing purpose clauses ("to save", "so that", etc.)
        target = re.split(
            r"\b(?:to\s+(?:open|close|save|download|upload|export|import|view|see|confirm|"
            r"complete|submit|verify|enable|disable|create|delete|edit|update|access|start|"
            r"finish|apply|show|hide)|in\s+the\s+(?:top|bottom|left|right|main|upper|lower)|"
            r"from\s+the|so\s+that|which|where|when|while|and\s+then)\b",
            raw_target,
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0]
        target = target.strip(" .,;:!?\"'")
        words = target.split()
        while words and words[-1].strip(" .,;:!?\"'").lower() in _TRAILING_FILLER_WORDS:
            words.pop()
        while words and words[0].strip(" .,;:!?\"'").lower() in {"the", "a", "an"}:
            words.pop(0)
        return " ".join(words).strip(" .,;:!?\"'")

    def _derive_action_details(
        self,
        audio_segments: list[EvidenceSegment],
        visual_segments: list[EvidenceSegment],
        action_type: str,
        *,
        audio_is_latin: bool = True,
    ) -> tuple[str, str]:
        """Derive specific, evidence-backed action title and detailed instructions."""
        seen_audio: list[str] = []
        for s in audio_segments:
            t = " ".join((s.text or "").split())
            if t and t not in seen_audio:
                seen_audio.append(t)
        audio_text = " ".join(seen_audio).strip()

        visual_actions: list[str] = []
        visual_ui_labels: list[str] = []
        filtered_ocr_parts: list[str] = []
        for seg in visual_segments:
            for act in seg.detected_action_descriptions:
                if act and act not in visual_actions:
                    visual_actions.append(act)
            for elem in seg.ui_elements:
                if elem and elem not in visual_ui_labels:
                    visual_ui_labels.append(elem)
            ocr = self._filter_visual_text_for_audio(seg.text, audio_is_latin)
            if ocr and ocr not in filtered_ocr_parts:
                filtered_ocr_parts.append(ocr)

        visual_action_text = "; ".join(visual_actions)
        filtered_visual_text = "; ".join(filtered_ocr_parts)

        if action_type == SOURCE_CONTRADICTORY:
            summary_hint = self._extract_action_from_text(audio_text) or (
                visual_actions[0] if visual_actions else None
            )
            title = (
                f"Verify conflicting evidence: {summary_hint}"
                if summary_hint
                else "Verify conflicting audio and visual evidence"
            )
            visual_desc = visual_action_text or filtered_visual_text or "unclear screen"
            details = (
                f"Audio: '{audio_text}' | Visual: '{visual_desc}' | "
                "Requires human review due to conflicting cues."
            )
            return title, details

        action_title = (
            self._extract_action_from_text(audio_text)
            or (visual_actions[0][:1].upper() + visual_actions[0][1:] if visual_actions else None)
            or self._extract_action_from_text(visual_action_text or filtered_visual_text)
        )
        if not action_title:
            if audio_text:
                action_title = self._summarize_clause_title(audio_text, prefix="Review")
            elif visual_ui_labels:
                action_title = f"Inspect {', '.join(visual_ui_labels[:2])}"
            elif filtered_visual_text:
                action_title = self._summarize_clause_title(
                    filtered_visual_text, prefix="Inspect screen"
                )
            else:
                action_title = "Inspect visual frame (limited text)"

        detail_parts: list[str] = []
        if audio_text:
            detail_parts.append(f"Spoken context: {audio_text}")
        if visual_action_text:
            detail_parts.append(f"Observed UI action: {visual_action_text}")
        elif visual_ui_labels:
            detail_parts.append(f"Visible UI elements: {', '.join(visual_ui_labels[:4])}")
        elif filtered_visual_text:
            detail_parts.append(f"Visible on screen: {filtered_visual_text[:160]}")
        elif visual_segments:
            detail_parts.append(
                "Keyframe captured (no matching-script UI text or interaction detected)"
            )

        details = " | ".join(detail_parts) if detail_parts else "Limited audio and visual evidence."
        return action_title, details

    def _extract_action_from_text(self, text: str) -> str | None:
        """Extract a concise, well-formed imperative action title preserving UI casing."""
        if not text:
            return None

        cleaned = " ".join(text.split())
        for verb, title_verb in _ACTION_VERB_PATTERNS:
            match = re.search(
                rf"\b{re.escape(verb)}\b(?:\s+(?:the|a|an|on|to|in))?\s+" r"([^.,;!?]+)",
                cleaned,
                flags=re.IGNORECASE,
            )
            if match:
                raw_clause = match.group(1)
                candidate = self._clean_action_target(" ".join(raw_clause.split()[:6]))
                stop_targets = {"it", "this", "that", "something", "nothing", "anything"}
                if candidate and candidate.lower() not in stop_targets and len(candidate) > 1:
                    # Keep concise titles (<= 4 target words), re-trimming any dangling filler
                    words = candidate.split()[:4]
                    while words and words[-1].lower() in _TRAILING_FILLER_WORDS:
                        words.pop()
                    final_target = " ".join(words).strip(" .,;:!?\"'")
                    if final_target and final_target.lower() not in stop_targets:
                        return f"{title_verb} {final_target}"
                return f"{title_verb} element"

        return None

    def _derive_user_action(
        self,
        audio_segments: list[EvidenceSegment],
        visual_segments: list[EvidenceSegment],
        action_type: str,
        *,
        audio_is_latin: bool = True,
    ) -> str:
        """Derive a specific, non-generic user action description."""
        audio_text = " ".join(s.text for s in audio_segments).strip()
        for seg in visual_segments:
            if seg.detected_action_descriptions:
                return seg.detected_action_descriptions[0]

        extracted = self._extract_action_from_text(audio_text)
        if extracted:
            return extracted

        if audio_text:
            return self._summarize_clause_title(audio_text, prefix="Follow narration")

        visual_text = " ".join(
            self._filter_visual_text_for_audio(s.text, audio_is_latin) for s in visual_segments
        ).strip()
        if visual_text:
            return self._summarize_clause_title(visual_text, prefix="Review screen")

        return "Review recorded visual frame (uncertain action)"

    def _derive_expected_result(
        self,
        audio_segments: list[EvidenceSegment],
        visual_segments: list[EvidenceSegment],
        action_type: str,
        *,
        audio_is_latin: bool = True,
    ) -> str:
        """Derive a grounded expected result without emitting generic filler."""
        audio_text = " ".join(s.text for s in audio_segments).strip()
        audio_lower = audio_text.lower()
        visual_actions = " ".join(
            act for s in visual_segments for act in s.detected_action_descriptions
        ).lower()
        visual_text = " ".join(
            self._filter_visual_text_for_audio(s.text, audio_is_latin) for s in visual_segments
        ).strip()
        visual_lower = visual_text.lower()

        combined_visual = f"{visual_actions} {visual_lower}"
        # Ignore dashboard KPI labels such as "Error Rate: 0.02%" that are not actual error states.
        sanitized_visual = re.sub(r"\berror\s+rate\b", "", combined_visual)
        if re.search(
            r"\b(?:error(?:\s+(?:occurred|message|state|banner|page))?|failed|failure|exception)\b",
            sanitized_visual,
        ):
            return "Error state visible on screen — verify condition"
        if (
            "success" in combined_visual
            or "saved" in combined_visual
            or "completed" in combined_visual
        ):
            return "Operation confirmation visible on screen"
        if "dialog" in combined_visual or "modal" in combined_visual or "menu" in combined_visual:
            return "Target dialog or menu opens on screen"

        purpose_match = re.search(
            r"(?<!\bgo\s)(?<!\bnavigate\s)(?<!\bswitch\s)\b(?:to|so that|until)\s+([^.,;!?]{4,60})",
            audio_lower,
        )
        if purpose_match:
            outcome = purpose_match.group(1).strip()
            return outcome[0].upper() + outcome[1:]

        first_visual_action = next(
            (act for seg in visual_segments for act in seg.detected_action_descriptions if act),
            None,
        )
        if first_visual_action:
            return f"UI reflects: {first_visual_action}"

        if action_type == SOURCE_CONTRADICTORY:
            return "Manual verification required to resolve audio/visual discrepancy"

        if audio_text:
            return "Spoken step recorded; specific UI state change requires visual confirmation"

        return "Visual frame state captured; user intent unconfirmed"

    def _derive_interface_location(
        self,
        visual_segments: list[EvidenceSegment],
        transcript_parts: list[str],
        *,
        audio_is_latin: bool = True,
    ) -> str | None:
        """Derive UI location solely from structured UI controls or explicit UI mentions."""
        explicit_elements: list[str] = []
        app_ids: list[str] = []
        for seg in visual_segments:
            if (
                seg.application_id
                and seg.application_id.lower() not in {"unknown", "none", "null"}
                and seg.application_id not in app_ids
            ):
                app_ids.append(seg.application_id)
            for elem in seg.ui_elements:
                clean_elem = self._filter_visual_text_for_audio(elem, audio_is_latin)
                if clean_elem and clean_elem not in explicit_elements:
                    explicit_elements.append(clean_elem)

        if explicit_elements:
            loc = ", ".join(explicit_elements[:3])
            if app_ids:
                return f"{app_ids[0]} ({loc})"
            return loc[:100]

        if app_ids:
            return app_ids[0][:100]

        candidate_texts = [
            self._filter_visual_text_for_audio(seg.text, audio_is_latin) for seg in visual_segments
        ] + list(transcript_parts)
        for text in candidate_texts:
            if not text:
                continue
            if re.search(r"[A-Za-z][A-Za-z0-9_ ]{1,25}\s*>\s*[A-Za-z][A-Za-z0-9_ ]{1,25}", text):
                return text[:100]
            ui_match = re.search(
                r"\b([A-Za-z0-9_-]{2,20}\s+(?:button|menu|tab|dialog|panel|window|page|field|screen))\b",
                text,
                re.IGNORECASE,
            )
            if ui_match:
                return ui_match.group(1).strip()

        return None

    def _compute_confidence_metrics(
        self,
        steps: list[InferredStep],
        matched: list[MatchedEvidence],
        missing_visual: list[EvidenceSegment],
        missing_audio: list[EvidenceSegment],
        disagreements: list[str],
    ) -> dict[str, float]:
        """Compute overall confidence metrics for the correlation result."""
        if not steps:
            return {
                "overall_confidence": 0.0,
                "steps_explicit_audio": 0.0,
                "steps_explicit_visual": 0.0,
                "steps_corroborated": 0.0,
                "steps_inferred": 0.0,
                "steps_uncertain": 0.0,
                "disagreement_rate": 1.0,
                "missing_visual_rate": 1.0,
                "missing_audio_rate": 1.0,
                "evidence_coverage": 0.0,
            }

        total = len(steps)
        explicit_audio = sum(1 for s in steps if s.action_type == ACTION_EXPLICIT_AUDIO)
        explicit_visual = sum(1 for s in steps if s.action_type == ACTION_EXPLICIT_VISUAL)
        corroborated = sum(1 for s in steps if s.action_type == ACTION_CORROBORATED)
        inferred = sum(1 for s in steps if s.action_type == ACTION_INFERRED)
        uncertain = sum(
            1 for s in steps if s.action_type in (ACTION_UNCERTAIN, SOURCE_CONTRADICTORY)
        )

        # Evidence coverage: proportion of audio segments that have visual matches
        audio_total = len({m.audio_segment for m in matched if m.audio_segment})
        audio_matched = len(
            {m.audio_segment for m in matched if m.audio_segment and m.visual_segment}
        )
        evidence_coverage = audio_matched / max(1, audio_total)

        return {
            "overall_confidence": round(sum(s.confidence_assessment for s in steps) / total, 3),
            "steps_explicit_audio": round(explicit_audio / total, 3),
            "steps_explicit_visual": round(explicit_visual / total, 3),
            "steps_corroborated": round(corroborated / total, 3),
            "steps_inferred": round(inferred / total, 3),
            "steps_uncertain": round(uncertain / total, 3),
            "disagreement_rate": round(len(disagreements) / max(1, total), 3),
            "missing_visual_rate": round(len(missing_visual) / max(1, audio_total), 3),
            "missing_audio_rate": round(
                len(missing_audio)
                / max(1, len({m.visual_segment for m in matched if m.visual_segment})),
                3,
            ),
            "evidence_coverage": round(evidence_coverage, 3),
        }
