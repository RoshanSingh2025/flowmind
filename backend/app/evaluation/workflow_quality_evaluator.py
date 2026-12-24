"""Workflow quality evaluation framework.

Measures the quality of generated workflows across multiple dimensions:
- Step completeness
- Evidence coverage
- Timestamp accuracy
- Duplicate step detection
- Unsupported instruction detection
- Audio-visual agreement

Uses a small set of representative test recordings or synthetic fixtures.
Does NOT present LLM-generated confidence scores as calibrated statistical
probabilities.

Provides clear quality metrics and explains how they are calculated.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum

import structlog

logger = structlog.get_logger(__name__)

_GENERIC_TITLES = frozenset(
    {
        "perform workflow step",
        "follow audio instruction",
        "interface interaction",
        "inferred action",
        "unknown step",
        "perform action",
        "step",
    }
)
_GENERIC_EXPECTED_RESULTS = frozenset(
    {
        "action performed",
        "instruction followed",
        "step completed successfully",
        "interface state changed",
    }
)
_FRAME_REF_RE = re.compile(r"^frame_(\d+)(?:\.png)?$")
_NON_LATIN_ALPHA_RE = re.compile(r"[^\x00-\u024F\d\s\W_]", re.UNICODE)
_ALPHA_CHAR_RE = re.compile(r"[^\W\d_]", re.UNICODE)


class EvaluationDimension(str, Enum):
    """Dimensions along which workflow quality is evaluated."""

    STEP_COMPLETENESS = "step_completeness"
    EVIDENCE_COVERAGE = "evidence_coverage"
    TIMESTAMP_ACCURACY = "timestamp_accuracy"
    DUPLICATE_DETECTION = "duplicate_detection"
    UNSUPPORTED_INSTRUCTION = "unsupported_instruction"
    AUDIO_VISUAL_AGREEMENT = "audio_visual_agreement"
    OVERALL = "overall"


class QualityRating(Enum):
    """Overall quality rating categories."""

    EXCELLENT = "excellent"  # >= 0.9
    GOOD = "good"  # >= 0.7
    FAIR = "fair"  # >= 0.5
    POOR = "poor"  # >= 0.3
    VERY_POOR = "very_poor"  # < 0.3


@dataclass
class StepQualityMetrics:
    """Quality metrics for a single workflow step."""

    step_id: str
    step_number: int
    action_title: str
    completeness_score: float  # 0.0 - 1.0
    evidence_score: float  # 0.0 - 1.0
    timestamp_accuracy: float  # 0.0 - 1.0
    has_uncertainty: bool
    action_type: str = "uncertain"
    uncertainty_reasons: list[str] = field(default_factory=list)
    missing_evidence_count: int = 0
    contradictory_evidence_count: int = 0
    start_timestamp: float = 0.0
    signature: str = ""
    quality_warnings: list[str] = field(default_factory=list)


@dataclass
class WorkflowQualityResult:
    """Complete quality evaluation result for a workflow."""

    workflow_id: str
    overall_rating: QualityRating
    overall_score: float  # 0.0 - 1.0
    dimension_scores: dict[EvaluationDimension, float]
    step_metrics: list[StepQualityMetrics]
    total_steps: int
    complete_steps: int
    issues: list[str] = field(default_factory=list)
    recommendations: list[str] = field(default_factory=list)

    @property
    def completeness_rate(self) -> float:
        """Proportion of steps that are complete (not missing critical evidence)."""
        if not self.step_metrics:
            return 0.0
        complete = sum(1 for m in self.step_metrics if m.completeness_score >= 0.7)
        return complete / len(self.step_metrics)

    @property
    def evidence_coverage_rate(self) -> float:
        """Proportion of steps with corroborated audio-visual evidence."""
        if not self.step_metrics:
            return 0.0
        corroborated = sum(1 for m in self.step_metrics if m.evidence_score >= 0.7)
        return corroborated / len(self.step_metrics)


class WorkflowQualityEvaluator:
    """Evaluates the quality of a reconstructed workflow against ground truth
    or reference data."""

    def __init__(
        self,
        *,
        # Ground truth / reference data
        reference_steps: list[dict] | None = None,
        reference_timestamps: dict[str, float] | None = None,
        reference_evidence: dict[str, list[str]] | None = None,
        expected_language: str | None = None,
        valid_frame_indices: set[int] | None = None,
    ) -> None:
        self.reference_steps = reference_steps or []
        self.reference_timestamps = reference_timestamps or {}
        self.reference_evidence = reference_evidence or {}
        self.expected_language = expected_language
        self.valid_frame_indices = valid_frame_indices

    def evaluate(
        self,
        workflow_steps: list[dict],
    ) -> WorkflowQualityResult:
        """Evaluate workflow quality.

        Args:
            workflow_steps: List of workflow step dicts (as stored in the DB).

        Returns:
            WorkflowQualityResult with dimension scores and recommendations.
        """
        total_steps = len(workflow_steps)
        if total_steps == 0:
            return self._empty_result("No workflow steps to evaluate")

        # Evaluate each step
        step_metrics: list[StepQualityMetrics] = []
        all_issues: list[str] = []
        all_recommendations: list[str] = []

        for step_data in workflow_steps:
            metrics = self._evaluate_step(step_data)
            step_metrics.append(metrics)
            all_issues.extend(metrics.uncertainty_reasons)
            all_issues.extend(metrics.quality_warnings)
            all_recommendations.extend(self._generate_recommendations(metrics))

        # Compute dimension scores
        dimension_scores = self._compute_dimension_scores(step_metrics, total_steps)

        # Compute overall score (weighted average)
        weights = {
            EvaluationDimension.STEP_COMPLETENESS: 0.25,
            EvaluationDimension.EVIDENCE_COVERAGE: 0.25,
            EvaluationDimension.TIMESTAMP_ACCURACY: 0.15,
            EvaluationDimension.DUPLICATE_DETECTION: 0.10,
            EvaluationDimension.UNSUPPORTED_INSTRUCTION: 0.15,
            EvaluationDimension.AUDIO_VISUAL_AGREEMENT: 0.10,
        }

        overall_score = sum(dimension_scores[dim] * weight for dim, weight in weights.items())
        dimension_scores[EvaluationDimension.OVERALL] = round(overall_score, 3)

        # Determine overall rating
        if overall_score >= 0.9:
            rating = QualityRating.EXCELLENT
        elif overall_score >= 0.7:
            rating = QualityRating.GOOD
        elif overall_score >= 0.5:
            rating = QualityRating.FAIR
        elif overall_score >= 0.3:
            rating = QualityRating.POOR
        else:
            rating = QualityRating.VERY_POOR

        # Filter out generic recommendations
        specific_recommendations = [
            r
            for r in all_recommendations
            if not any(kw in r.lower() for kw in ["generally", "overall", "improve"])
        ]

        return WorkflowQualityResult(
            workflow_id=(
                workflow_steps[0].get("step_id", "unknown") if workflow_steps else "unknown"
            ),
            overall_rating=rating,
            overall_score=round(overall_score, 3),
            dimension_scores={dim: round(score, 3) for dim, score in dimension_scores.items()},
            step_metrics=step_metrics,
            total_steps=total_steps,
            complete_steps=sum(1 for m in step_metrics if m.completeness_score >= 0.7),
            issues=list(set(all_issues)),
            recommendations=specific_recommendations[:10],  # Top 10
        )

    def _evaluate_step(self, step_data: dict) -> StepQualityMetrics:
        """Evaluate a single workflow step."""
        step_id = step_data.get("step_id", "unknown")
        step_number = step_data.get("step_number", 0)
        action_title = step_data.get("action_title", "Unknown step")
        confidence = step_data.get("confidence_assessment", 0.5)
        evidence_type = step_data.get("evidence_type", "uncertain")
        evidence_completeness = step_data.get("evidence_completeness", "minimal")
        action_type = step_data.get("action_type", "uncertain")
        uncertainty_explanation = step_data.get("uncertainty_explanation", "")
        missing_evidence = step_data.get("missing_evidence", [])
        contradictory_evidence = step_data.get("contradictory_evidence", [])
        start_timestamp = step_data.get("start_timestamp", 0.0)

        # --- Completeness score ---
        # Based on evidence type and completeness
        if evidence_type == "both" and evidence_completeness == "complete":
            completeness_score = min(confidence, 1.0)
        elif evidence_type in ("audio", "visual") and evidence_completeness in (
            "partial_audio",
            "partial_visual",
        ):
            completeness_score = confidence * 0.7
        elif evidence_type == "inferred":
            completeness_score = confidence * 0.5
        elif evidence_type == "uncertain":
            completeness_score = confidence * 0.3
        else:
            completeness_score = confidence * 0.4

        # --- Evidence score ---
        # Based on whether evidence is corroborated and complete
        if evidence_type == "both":
            evidence_score = 1.0 if evidence_completeness == "complete" else 0.6
        elif evidence_type in ("audio", "visual"):
            evidence_score = 0.7 if evidence_completeness != "minimal" else 0.3
        else:
            evidence_score = 0.3

        # --- Timestamp accuracy ---
        # Check if timestamps are reasonable and referenced to actual frames
        ref_timestamp = self.reference_timestamps.get(step_id)
        if ref_timestamp is not None and start_timestamp is not None:
            time_diff = abs(start_timestamp - ref_timestamp)
            if time_diff == 0:
                timestamp_accuracy = 1.0
            elif time_diff < 0.5:
                timestamp_accuracy = 0.9
            elif time_diff < 1.0:
                timestamp_accuracy = 0.7
            elif time_diff < 3.0:
                timestamp_accuracy = 0.5
            elif time_diff < 10.0:
                timestamp_accuracy = 0.3
            else:
                timestamp_accuracy = 0.1
        else:
            # No reference to compare against - moderate score based on presence
            timestamp_accuracy = 0.6 if start_timestamp and start_timestamp > 0 else 0.3

        # --- Uncertainty analysis ---
        has_uncertainty = bool(uncertainty_explanation) or evidence_type in (
            "uncertain",
            "inferred",
        )
        uncertainty_reasons: list[str] = []

        if has_uncertainty and uncertainty_explanation:
            uncertainty_reasons.append(uncertainty_explanation)
        if missing_evidence:
            uncertainty_reasons.append(f"{len(missing_evidence)} missing evidence item(s)")
        if contradictory_evidence:
            uncertainty_reasons.append(
                f"{len(contradictory_evidence)} contradictory evidence item(s)"
            )
        if action_type == "inferred":
            uncertainty_reasons.append("Action is inferred, not directly observed")
        if action_type == "uncertain":
            uncertainty_reasons.append("Step has uncertain evidence type")

        # --- Quality checks beyond structural confidence ---
        quality_warnings: list[str] = []
        title_norm = str(action_title).strip().lower()
        if not title_norm or title_norm in _GENERIC_TITLES:
            completeness_score *= 0.5
            quality_warnings.append(
                f"Step {step_number}: generic or empty action title '{action_title}'"
            )

        if "detailed_instructions" in step_data:
            instructions = str(step_data.get("detailed_instructions") or "").strip()
            if len(instructions) < 8 or instructions.lower() in {
                "audio instruction: ''",
                "visual observation: ''",
            }:
                completeness_score *= 0.6
                quality_warnings.append(f"Step {step_number}: empty or non-actionable description")

        if "expected_result" in step_data:
            exp = str(step_data.get("expected_result") or "").strip().lower()
            if not exp or exp in _GENERIC_EXPECTED_RESULTS:
                quality_warnings.append(f"Step {step_number}: generic or missing expected outcome")

        if "screenshot_evidence" in step_data:
            shots = step_data.get("screenshot_evidence") or []
            if evidence_type in ("visual", "both") and not shots:
                evidence_score = min(evidence_score, 0.4)
                quality_warnings.append(
                    f"Step {step_number}: visual/corroborated claim lacks screenshot_evidence"
                )
            for ref in shots:
                match = _FRAME_REF_RE.match(str(ref).strip())
                if not match:
                    quality_warnings.append(f"Step {step_number}: invalid frame reference '{ref}'")
                elif (
                    self.valid_frame_indices is not None
                    and int(match.group(1)) not in self.valid_frame_indices
                ):
                    quality_warnings.append(
                        f"Step {step_number}: frame reference '{ref}' "
                        "missing from extracted keyframes"
                    )

        if self.expected_language and self.expected_language.lower().startswith("en"):
            text_sample = " ".join(
                str(step_data.get(field) or "")
                for field in (
                    "action_title",
                    "detailed_instructions",
                    "interface_location",
                    "user_action",
                    "expected_result",
                )
            )
            alpha = _ALPHA_CHAR_RE.findall(text_sample)
            non_latin = _NON_LATIN_ALPHA_RE.findall(text_sample)
            if alpha and (len(non_latin) / len(alpha)) > 0.05:
                quality_warnings.append(
                    f"Step {step_number}: unexpected non-Latin script mixed into English step text"
                )

        # Combine instructions and evidence to separate repeated actions from true duplicates
        signature = "|".join(
            [
                " ".join(str(step_data.get("detailed_instructions") or "").lower().split()),
                " ".join(
                    str(t).lower().strip() for t in (step_data.get("transcript_evidence") or [])
                ),
            ]
        ).strip("|")

        # --- Missing evidence count ---
        missing_count = len(missing_evidence) if missing_evidence else 0

        # --- Contradictory evidence count ---
        contradictory_count = len(contradictory_evidence) if contradictory_evidence else 0

        return StepQualityMetrics(
            step_id=step_id,
            step_number=step_number,
            action_title=action_title,
            completeness_score=round(completeness_score, 3),
            evidence_score=round(evidence_score, 3),
            timestamp_accuracy=round(timestamp_accuracy, 3),
            has_uncertainty=has_uncertainty,
            action_type=action_type,
            uncertainty_reasons=uncertainty_reasons,
            missing_evidence_count=missing_count,
            contradictory_evidence_count=contradictory_count,
            start_timestamp=float(start_timestamp or 0.0),
            signature=signature,
            quality_warnings=quality_warnings,
        )

    def _compute_dimension_scores(
        self,
        step_metrics: list[StepQualityMetrics],
        total_steps: int,
    ) -> dict[EvaluationDimension, float]:
        """Compute dimension scores from step metrics."""
        if not step_metrics:
            return {dim: 0.0 for dim in EvaluationDimension}

        # Step Completeness: proportion of steps with completeness >= 0.7
        completeness_scores = [m.completeness_score for m in step_metrics]
        completeness_rate = sum(completeness_scores) / len(completeness_scores)

        # Evidence Coverage: proportion of steps with evidence_score >= 0.7
        evidence_scores = [m.evidence_score for m in step_metrics]
        evidence_rate = sum(evidence_scores) / len(evidence_scores)

        # Timestamp Accuracy: average timestamp accuracy
        timestamp_scores = [m.timestamp_accuracy for m in step_metrics]
        timestamp_accuracy = sum(timestamp_scores) / len(timestamp_scores)

        # Duplicate Detection: check for duplicate action titles or very close timestamps
        duplicate_count = self._count_duplicates(step_metrics)
        duplicate_rate = duplicate_count / total_steps
        duplicate_score = 1.0 - duplicate_rate  # Higher is better

        # Unsupported Instruction detection: steps with uncertain/inferred action + missing evidence
        unsupported_count = sum(
            1
            for m in step_metrics
            if m.action_type in ("inferred", "uncertain") and m.missing_evidence_count > 0
        )
        unsupported_rate = unsupported_count / total_steps
        unsupported_score = 1.0 - unsupported_rate

        # Audio-Visual Agreement: proportion of steps with corroborated evidence
        av_agreement_count = sum(
            1
            for m in step_metrics
            if m.evidence_score >= 0.7  # High evidence score implies corroboration
        )
        av_agreement_rate = av_agreement_count / total_steps

        return {
            EvaluationDimension.STEP_COMPLETENESS: round(completeness_rate, 3),
            EvaluationDimension.EVIDENCE_COVERAGE: round(evidence_rate, 3),
            EvaluationDimension.TIMESTAMP_ACCURACY: round(timestamp_accuracy, 3),
            EvaluationDimension.DUPLICATE_DETECTION: round(duplicate_score, 3),
            EvaluationDimension.UNSUPPORTED_INSTRUCTION: round(unsupported_score, 3),
            EvaluationDimension.AUDIO_VISUAL_AGREEMENT: round(av_agreement_rate, 3),
        }

    def _count_duplicates(self, step_metrics: list[StepQualityMetrics]) -> int:
        """Count true duplicate steps without penalizing legitimate repeated actions."""
        duplicate_count = 0
        seen_by_title: dict[str, list[StepQualityMetrics]] = {}
        seen_step_numbers: set[int] = set()

        for m in step_metrics:
            is_duplicate = False
            title_normalized = " ".join(m.action_title.lower().split())

            if m.step_number > 0 and m.step_number in seen_step_numbers:
                duplicate_count += 1
            else:
                seen_step_numbers.add(m.step_number)

            # Generic repeated titles are always flagged as duplicates
            if title_normalized in _GENERIC_TITLES and title_normalized in seen_by_title:
                is_duplicate = True
            elif title_normalized in seen_by_title:
                for prev in seen_by_title[title_normalized]:
                    close_time = abs(m.start_timestamp - prev.start_timestamp) < 3.0
                    same_signature = bool(
                        m.signature and prev.signature and m.signature == prev.signature
                    )
                    no_distinct_evidence = not m.signature and not prev.signature
                    if close_time or same_signature or no_distinct_evidence:
                        is_duplicate = True
                        break

            seen_by_title.setdefault(title_normalized, []).append(m)
            if is_duplicate:
                duplicate_count += 1

        return duplicate_count

    def _generate_recommendations(self, metrics: StepQualityMetrics) -> list[str]:
        """Generate recommendations for improving a single step."""
        recommendations: list[str] = []

        if metrics.has_uncertainty:
            if metrics.missing_evidence_count > 0:
                recommendations.append(
                    f"Add missing evidence: {', '.join(metrics.uncertainty_reasons[:2])}"
                )
            if metrics.contradictory_evidence_count > 0:
                recommendations.append("Resolve contradictory evidence before approval")
            if metrics.evidence_score < 0.5:
                recommendations.append(
                    "Seek additional supporting evidence from transcript or visual analysis"
                )

        if metrics.completeness_score < 0.5:
            recommendations.append(
                "Step is incomplete - review action title and detailed instructions"
            )

        if metrics.timestamp_accuracy < 0.5:
            recommendations.append(
                f"Review timestamp accuracy (current: {metrics.timestamp_accuracy:.2f})"
            )

        if metrics.evidence_score < 0.3:
            recommendations.append(
                "Low evidence coverage - consider re-extracting keyframes or transcript segments"
            )

        if not recommendations:
            recommendations.append("Step appears well-formed - no immediate changes needed")

        return recommendations

    def _empty_result(self, note: str) -> WorkflowQualityResult:
        """Return an empty result for edge cases."""
        return WorkflowQualityResult(
            workflow_id="unknown",
            overall_rating=QualityRating.VERY_POOR,
            overall_score=0.0,
            dimension_scores={dim: 0.0 for dim in EvaluationDimension},
            step_metrics=[],
            total_steps=0,
            complete_steps=0,
            issues=[note],
            recommendations=["No steps available for evaluation"],
        )
