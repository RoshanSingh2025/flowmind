"""Export utilities: render a completed upload's generated documents and
canonical reviewed workflow steps as a professional Markdown bundle or PDF.
Self-contained (no FastAPI/SQLAlchemy imports), consistent with `app.utils`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

_UNICODE_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    ("\u2014", " - "),  # em dash
    ("\u2013", "-"),  # en dash
    ("\u2012", "-"),  # figure dash
    ("\u2018", "'"),  # left single quote
    ("\u2019", "'"),  # right single quote
    ("\u201c", '"'),  # left double quote
    ("\u201d", '"'),  # right double quote
    ("\u2026", "..."),  # ellipsis
    ("\u2022", "-"),  # bullet
    ("\u2192", "->"),  # right arrow
    ("\u2190", "<-"),  # left arrow
    ("\u2713", "[OK]"),  # check mark
    ("\u2714", "[OK]"),
    ("\u2717", "[X]"),  # ballot x
    ("\u2718", "[X]"),
    ("\u00d7", "x"),  # multiplication sign
    ("\u00a0", " "),  # nbsp
    ("\u200b", ""),  # zero-width space
)


@dataclass(frozen=True, slots=True)
class ExportableStep:
    step_number: int
    action_title: str
    detailed_instructions: str | None = None
    interface_location: str | None = None
    user_action: str | None = None
    expected_result: str | None = None
    start_timestamp: float = 0.0
    end_timestamp: float | None = None
    review_status: str = "pending"
    user_approved: bool | None = None
    review_notes: str | None = None
    confidence_assessment: float = 0.5
    evidence_type: str | None = None
    action_type: str | None = None
    transcript_evidence: tuple[str, ...] = ()
    screenshot_evidence: tuple[str, ...] = ()
    uncertainty_explanation: str | None = None
    missing_evidence: tuple[str, ...] = ()
    contradictory_evidence: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ExportableResults:
    original_filename: str
    summary: str | None
    documentation: str | None
    sop: str | None
    faq: str | None
    transcript: str | None
    user_id: str | None = None
    workflow_title: str | None = None
    application_context: str | None = None
    overview: str | None = None
    overall_review_status: str | None = None
    evidence_coverage: float | None = None
    workflow_steps: tuple[ExportableStep, ...] = ()
    frame_paths: dict[str, Path] = field(default_factory=dict)


def _format_step_status(step: ExportableStep) -> str:
    if step.user_approved is True or step.review_status == "approved":
        return "approved"
    if step.user_approved is False or step.review_status == "rejected":
        return "rejected"
    return step.review_status


def _format_timestamp(seconds: float) -> str:
    total = max(0.0, float(seconds))
    mins = int(total // 60)
    secs = total - mins * 60
    return f"{mins:02d}:{secs:04.1f}"


def _format_confidence_label(score: float) -> str:
    if score >= 0.9:
        return "Very High"
    if score >= 0.7:
        return "High"
    if score >= 0.5:
        return "Moderate"
    if score >= 0.3:
        return "Low"
    return "Very Low"


def _normalize_pdf_text(text: str) -> str:
    """Normalize common Unicode punctuation/symbols before Latin-1 encoding."""
    normalized = text
    for source, target in _UNICODE_REPLACEMENTS:
        normalized = normalized.replace(source, target)
    return normalized.encode("latin-1", errors="replace").decode("latin-1")


def build_markdown_bundle(results: ExportableResults) -> str:
    """Combine generated sections and canonical reviewed workflow steps into Markdown."""
    sections = [f"# {results.original_filename}\n"]

    meta_lines: list[str] = []
    if results.workflow_title:
        meta_lines.append(f"**Workflow:** {results.workflow_title}")
    if results.application_context:
        meta_lines.append(f"**Application:** {results.application_context}")
    if results.overall_review_status:
        meta_lines.append(f"**Workflow Review Status:** `{results.overall_review_status}`")
    if results.evidence_coverage is not None:
        meta_lines.append(
            f"**Evidence Corroboration Coverage:** {round(results.evidence_coverage * 100)}%"
        )
    if meta_lines:
        sections.append("\n".join(meta_lines) + "\n")

    if results.overview:
        sections.append(f"> {results.overview}\n")

    if results.summary:
        sections.append(f"## Summary\n\n{results.summary}\n")
    if results.documentation:
        sections.append(f"## Documentation\n\n{results.documentation}\n")
    if results.sop:
        sections.append(f"## Standard Operating Procedure\n\n{results.sop}\n")

    if results.workflow_steps:
        step_lines = [
            "## Reviewed Workflow Steps\n",
            "*Canonical step-by-step record reflecting the latest user edits and approvals.*\n",
        ]
        for step in results.workflow_steps:
            status_label = _format_step_status(step)
            conf_label = _format_confidence_label(step.confidence_assessment)
            time_range = _format_timestamp(step.start_timestamp)
            if step.end_timestamp is not None and step.end_timestamp > step.start_timestamp:
                time_range = f"{time_range} - {_format_timestamp(step.end_timestamp)}"

            step_lines.append(f"### Step {step.step_number}: {step.action_title} [{status_label}]")
            if step.detailed_instructions:
                step_lines.append(f"\n{step.detailed_instructions}\n")

            step_lines.append(f"- **Timestamp:** `{time_range}`")
            meta_basis = [f"Confidence: {conf_label} ({step.confidence_assessment:.2f})"]
            if step.action_type:
                meta_basis.append(f"Classification: `{step.action_type}`")
            if step.evidence_type:
                meta_basis.append(f"Evidence Source: `{step.evidence_type}`")
            step_lines.append("- " + " | ".join(meta_basis))

            if step.interface_location:
                step_lines.append(f"- **Location:** {step.interface_location}")
            if step.user_action:
                step_lines.append(f"- **Action:** {step.user_action}")
            if step.expected_result:
                step_lines.append(f"- **Expected Result:** {step.expected_result}")
            if step.screenshot_evidence:
                step_lines.append(
                    "- **Screenshot Evidence:** "
                    + ", ".join(f"`{ref}`" for ref in step.screenshot_evidence)
                )
            if step.transcript_evidence:
                snippet = "; ".join(f'"{t}"' for t in step.transcript_evidence[:3])
                step_lines.append(f"- **Transcript Evidence:** {snippet}")
            if step.uncertainty_explanation:
                step_lines.append(f"- **Uncertainty Note:** {step.uncertainty_explanation}")
            if step.missing_evidence:
                step_lines.append(f"- **Missing Evidence:** {'; '.join(step.missing_evidence)}")
            if step.contradictory_evidence:
                step_lines.append(
                    f"- **Conflicting Evidence:** {'; '.join(step.contradictory_evidence)}"
                )
            if step.review_notes:
                step_lines.append(f"- **Review Notes:** {step.review_notes}")
            step_lines.append("")
        sections.append("\n".join(step_lines))

    if results.faq:
        sections.append(f"## FAQ\n\n{results.faq}\n")
    if results.transcript:
        sections.append(f"## Full Transcript\n\n{results.transcript}\n")

    return "\n".join(sections)


def build_pdf_bundle(results: ExportableResults) -> bytes:
    """Render structured, evidence-backed documentation as a PDF using fpdf2."""
    from fpdf import FPDF

    class _FlowMindPDF(FPDF):
        def footer(self) -> None:
            self.set_y(-12)
            self.set_font("Helvetica", "I", 8)
            self.set_text_color(120, 120, 120)
            self.cell(0, 8, f"FlowMind Documentation  |  Page {self.page_no()}/{{nb}}", align="C")
            self.set_text_color(0, 0, 0)

    def _safe(text: str) -> str:
        return _normalize_pdf_text(text)

    pdf = _FlowMindPDF()
    pdf.alias_nb_pages()
    pdf.set_compression(False)
    pdf.set_auto_page_break(auto=True, margin=18)
    pdf.add_page()

    # Header block
    pdf.set_font("Helvetica", "B", 16)
    pdf.multi_cell(0, 9, _safe(results.original_filename), new_x="LMARGIN", new_y="NEXT")

    meta_parts: list[str] = []
    if results.workflow_title:
        meta_parts.append(f"Workflow: {results.workflow_title}")
    if results.application_context:
        meta_parts.append(f"Application: {results.application_context}")
    if results.overall_review_status:
        meta_parts.append(f"Workflow Review Status: {results.overall_review_status}")
    if results.evidence_coverage is not None:
        meta_parts.append(f"Evidence Coverage: {round(results.evidence_coverage * 100)}%")

    if meta_parts:
        pdf.set_font("Helvetica", "I", 9.5)
        pdf.set_text_color(80, 80, 95)
        pdf.multi_cell(0, 5.5, _safe("  |  ".join(meta_parts)), new_x="LMARGIN", new_y="NEXT")
        pdf.set_text_color(0, 0, 0)

    pdf.ln(2)
    pdf.set_draw_color(200, 205, 220)
    pdf.line(pdf.l_margin, pdf.get_y(), pdf.w - pdf.r_margin, pdf.get_y())
    pdf.ln(5)

    def _clean_inline_md(text: str) -> str:
        """Strip simple inline Markdown emphasis/code markers for PDF text cells."""
        import re

        cleaned = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
        cleaned = re.sub(r"__([^_]+)__", r"\1", cleaned)
        cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
        return cleaned

    def _section_heading(title: str) -> None:
        pdf.set_x(pdf.l_margin)
        pdf.set_font("Helvetica", "B", 13)
        pdf.set_text_color(30, 40, 75)
        pdf.multi_cell(0, 7.5, _safe(title), new_x="LMARGIN", new_y="NEXT")
        pdf.set_text_color(0, 0, 0)
        pdf.ln(1)

    def _section(title: str, body: str | None) -> None:
        if not body:
            return
        _section_heading(title)
        for raw_line in body.splitlines():
            line = raw_line.strip()
            if not line:
                pdf.ln(2)
                continue
            pdf.set_x(pdf.l_margin)
            if line.startswith("### "):
                pdf.set_font("Helvetica", "B", 10.5)
                pdf.multi_cell(
                    0, 5.5, _safe(_clean_inline_md(line[4:])), new_x="LMARGIN", new_y="NEXT"
                )
            elif line.startswith("## "):
                pdf.set_font("Helvetica", "B", 11.5)
                pdf.multi_cell(
                    0, 6, _safe(_clean_inline_md(line[3:])), new_x="LMARGIN", new_y="NEXT"
                )
            elif line.startswith("# "):
                pdf.set_font("Helvetica", "B", 12.5)
                pdf.multi_cell(
                    0, 6.5, _safe(_clean_inline_md(line[2:])), new_x="LMARGIN", new_y="NEXT"
                )
            elif line.startswith(("- ", "* ")):
                pdf.set_font("Helvetica", "", 10)
                pdf.multi_cell(
                    0,
                    5.2,
                    _safe("  - " + _clean_inline_md(line[2:])),
                    new_x="LMARGIN",
                    new_y="NEXT",
                )
            else:
                pdf.set_font("Helvetica", "", 10.2)
                pdf.multi_cell(0, 5.3, _safe(_clean_inline_md(line)), new_x="LMARGIN", new_y="NEXT")
        pdf.ln(3)

    _section("Summary", results.summary)
    _section("Documentation", results.documentation)
    _section("Standard Operating Procedure", results.sop)

    if results.workflow_steps:
        _section_heading("Reviewed Workflow Steps")
        pdf.set_font("Helvetica", "I", 9)
        pdf.set_text_color(90, 90, 100)
        pdf.multi_cell(
            0,
            5,
            _safe("Canonical step-by-step record reflecting the latest user edits and approvals."),
            new_x="LMARGIN",
            new_y="NEXT",
        )
        pdf.set_text_color(0, 0, 0)
        pdf.ln(2)

        for step in results.workflow_steps:
            status_label = _format_step_status(step)
            conf_label = _format_confidence_label(step.confidence_assessment)
            time_range = _format_timestamp(step.start_timestamp)
            if step.end_timestamp is not None and step.end_timestamp > step.start_timestamp:
                time_range = f"{time_range} - {_format_timestamp(step.end_timestamp)}"

            pdf.set_x(pdf.l_margin)
            pdf.set_font("Helvetica", "B", 10.5)
            pdf.multi_cell(
                0,
                6,
                _safe(f"Step {step.step_number}: {step.action_title} [{status_label}]"),
                new_x="LMARGIN",
                new_y="NEXT",
            )

            meta_line = (
                f"Time: {time_range}  |  "
                f"Confidence: {conf_label} ({step.confidence_assessment:.2f})"
            )
            if step.action_type:
                meta_line += f"  |  Type: {step.action_type}"
            if step.evidence_type:
                meta_line += f"  |  Evidence: {step.evidence_type}"
            pdf.set_font("Helvetica", "I", 8.5)
            pdf.set_text_color(90, 90, 105)
            pdf.multi_cell(0, 4.5, _safe(meta_line), new_x="LMARGIN", new_y="NEXT")
            pdf.set_text_color(0, 0, 0)

            pdf.set_font("Helvetica", "", 9.5)
            if step.detailed_instructions:
                pdf.multi_cell(
                    0, 5, _safe(step.detailed_instructions), new_x="LMARGIN", new_y="NEXT"
                )
            if step.interface_location:
                pdf.multi_cell(
                    0,
                    5,
                    _safe(f"Location: {step.interface_location}"),
                    new_x="LMARGIN",
                    new_y="NEXT",
                )
            if step.user_action:
                pdf.multi_cell(
                    0, 5, _safe(f"Action: {step.user_action}"), new_x="LMARGIN", new_y="NEXT"
                )
            if step.expected_result:
                pdf.multi_cell(
                    0,
                    5,
                    _safe(f"Expected Result: {step.expected_result}"),
                    new_x="LMARGIN",
                    new_y="NEXT",
                )
            if step.screenshot_evidence:
                pdf.multi_cell(
                    0,
                    4.8,
                    _safe(f"Screenshots: {', '.join(step.screenshot_evidence)}"),
                    new_x="LMARGIN",
                    new_y="NEXT",
                )
            if step.transcript_evidence:
                pdf.multi_cell(
                    0,
                    4.8,
                    _safe("Transcript Evidence: " + "; ".join(step.transcript_evidence[:3])),
                    new_x="LMARGIN",
                    new_y="NEXT",
                )
            if step.uncertainty_explanation:
                pdf.set_text_color(155, 90, 0)
                pdf.multi_cell(
                    0,
                    4.8,
                    _safe(f"Uncertainty Note: {step.uncertainty_explanation}"),
                    new_x="LMARGIN",
                    new_y="NEXT",
                )
                pdf.set_text_color(0, 0, 0)
            if step.contradictory_evidence:
                pdf.set_text_color(165, 35, 35)
                pdf.multi_cell(
                    0,
                    4.8,
                    _safe(f"Conflicting Evidence: {'; '.join(step.contradictory_evidence)}"),
                    new_x="LMARGIN",
                    new_y="NEXT",
                )
                pdf.set_text_color(0, 0, 0)
            if step.missing_evidence:
                pdf.multi_cell(
                    0,
                    4.8,
                    _safe(f"Missing Evidence: {'; '.join(step.missing_evidence)}"),
                    new_x="LMARGIN",
                    new_y="NEXT",
                )
            if step.review_notes:
                pdf.multi_cell(
                    0,
                    4.8,
                    _safe(f"Review Notes: {step.review_notes}"),
                    new_x="LMARGIN",
                    new_y="NEXT",
                )
            # Embed the first available keyframe screenshot safely when present on disk.
            embedded_ref = next(
                (ref for ref in step.screenshot_evidence if ref in results.frame_paths),
                None,
            )
            if embedded_ref is not None:
                img_path = results.frame_paths[embedded_ref]
                if img_path.is_file():
                    try:
                        from PIL import Image

                        with Image.open(img_path) as im:
                            iw, ih = im.size
                        max_w = 128.0
                        max_h = 68.0
                        scale = min(max_w / max(1, iw), max_h / max(1, ih))
                        draw_w = iw * scale
                        draw_h = ih * scale
                        if pdf.get_y() + draw_h + 10 > pdf.h - pdf.b_margin:
                            pdf.add_page()
                        pdf.ln(1.5)
                        img_x = pdf.l_margin
                        img_y = pdf.get_y()
                        pdf.image(str(img_path), x=img_x, y=img_y, w=draw_w, h=draw_h)
                        pdf.set_draw_color(200, 205, 220)
                        pdf.rect(img_x, img_y, draw_w, draw_h)
                        pdf.set_y(img_y + draw_h + 1)
                        pdf.set_font("Helvetica", "I", 7.8)
                        pdf.set_text_color(100, 105, 120)
                        pdf.cell(
                            0,
                            4,
                            _safe(f"Evidence frame: {embedded_ref} ({time_range})"),
                            new_x="LMARGIN",
                            new_y="NEXT",
                        )
                        pdf.set_text_color(0, 0, 0)
                    except Exception:  # noqa: BLE001 - fall back to text ref gracefully
                        pass
            pdf.ln(3)

    _section("FAQ", results.faq)
    _section("Full Transcript", results.transcript)

    return bytes(pdf.output())
