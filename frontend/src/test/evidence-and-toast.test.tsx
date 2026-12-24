import React from "react";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { EvidenceViewer } from "@/components/evidence-viewer";
import { ToastProvider, useToast } from "@/components/ui/toast";
import type { WorkflowStep } from "@/types/workflow";

function ToastTrigger() {
  const { toast } = useToast();
  return (
    <button
      type="button"
      onClick={() =>
        toast({
          title: "Export Failed",
          description: "Session expired",
          variant: "destructive",
        })
      }
    >
      Trigger toast
    </button>
  );
}

const sampleSteps: WorkflowStep[] = [
  {
    step_id: "s1",
    step_number: 1,
    action_title: "Open Billing settings",
    detailed_instructions: "Click Billing in the left sidebar.",
    interface_location: "Sidebar > Billing",
    user_action: "Click Billing",
    expected_result: "Billing page opens",
    start_timestamp: 0,
    end_timestamp: 4,
    transcript_evidence: ["Open billing settings"],
    screenshot_evidence: ["frame_0"],
    confidence_assessment: 0.92,
    confidence_level: "very_high",
    review_required: false,
    user_approved: null,
    review_status: "pending",
    review_notes: null,
    evidence_type: "both",
    evidence_completeness: "complete",
    action_type: "corroborated",
    uncertainty_explanation: null,
    missing_evidence: [],
    contradictory_evidence: [],
    created_at: "2026-12-20T00:00:00Z",
    updated_at: "2026-12-20T00:00:00Z",
    is_editable: true,
    is_approved: false,
    is_corroborated: true,
    has_uncertainty: false,
  },
  {
    step_id: "s2",
    step_number: 2,
    action_title: "Export monthly invoice",
    detailed_instructions: "Click Export PDF.",
    interface_location: "Billing > Invoices",
    user_action: "Click Export PDF",
    expected_result: "PDF downloads",
    start_timestamp: 5,
    end_timestamp: 9,
    transcript_evidence: ["Export the monthly invoice"],
    screenshot_evidence: ["frame_1"],
    confidence_assessment: 0.65,
    confidence_level: "moderate",
    review_required: true,
    user_approved: null,
    review_status: "pending",
    review_notes: null,
    evidence_type: "audio",
    evidence_completeness: "partial_audio",
    action_type: "explicit_audio",
    uncertainty_explanation: "No button highlight captured",
    missing_evidence: ["Missing visual confirmation"],
    contradictory_evidence: [],
    created_at: "2026-12-20T00:00:00Z",
    updated_at: "2026-12-20T00:00:00Z",
    is_editable: true,
    is_approved: false,
    is_corroborated: false,
    has_uncertainty: true,
  },
];

describe("ToastProvider and EvidenceViewer UX fixes", () => {
  it("renders visible alert toast notifications and supports manual dismiss", async () => {
    const user = userEvent.setup();
    render(
      <ToastProvider>
        <ToastTrigger />
      </ToastProvider>
    );

    await user.click(screen.getByRole("button", { name: "Trigger toast" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Export Failed");
    expect(alert).toHaveTextContent("Session expired");

    await user.click(screen.getByRole("button", { name: "Dismiss notification" }));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("filters workflow steps interactively and allows Next navigation from unselected state", async () => {
    const user = userEvent.setup();
    render(
      <EvidenceViewer
        workflowSteps={sampleSteps}
        transcriptSegments={[]}
        frames={[]}
        duration={10}
      />
    );

    expect(screen.getByText("Open Billing settings")).toBeInTheDocument();
    expect(screen.getByText("Export monthly invoice")).toBeInTheDocument();
    expect(screen.getByText("92%")).toBeInTheDocument();
    expect(screen.getByText("65%")).toBeInTheDocument();
    const evidenceTabs = screen.getByRole("navigation", { name: "Evidence tabs" });
    expect(within(evidenceTabs).getByRole("button", { name: /Transcript/i })).toBeInTheDocument();
    expect(within(evidenceTabs).getByRole("button", { name: /Frames/i })).toBeInTheDocument();
    expect(within(evidenceTabs).getByRole("button", { name: /Warnings/i })).toBeInTheDocument();
    expect(screen.getAllByText("2 steps")).toHaveLength(2);

    const filterInput = screen.getByLabelText("Filter workflow steps");
    await user.type(filterInput, "invoice");
    expect(screen.queryByText("Open Billing settings")).not.toBeInTheDocument();
    expect(screen.getByText("Export monthly invoice")).toBeInTheDocument();

    await user.clear(filterInput);
    expect(screen.getByText("Open Billing settings")).toBeInTheDocument();

    // Next button should be enabled even before selecting a step and select Step 1
    const nextButtons = screen.getAllByRole("button", { name: /Next/i });
    const footerNext = nextButtons[nextButtons.length - 1]!;
    expect(footerNext).toBeEnabled();
    await user.click(footerNext);

    const prevButtons = screen.getAllByRole("button", { name: /Previous/i });
    const footerPrev = prevButtons[prevButtons.length - 1]!;
    expect(screen.getByText("Step 1 / 2")).toBeInTheDocument();
    expect(footerPrev).toBeDisabled();
    expect(footerNext).toBeEnabled();
    await user.click(footerNext);
    expect(screen.getByText("Step 2 / 2")).toBeInTheDocument();
    expect(footerPrev).toBeEnabled();
    expect(footerNext).toBeDisabled();
  });

  it("shows uncertainty_explanation warnings in both step cards and the Warnings tab", async () => {
    const user = userEvent.setup();
    const corroboratedWithUncertainty: WorkflowStep[] = [
      {
        ...sampleSteps[0]!,
        step_id: "s-uncertain",
        confidence_assessment: 0.68,
        confidence_level: "moderate",
        evidence_completeness: "complete",
        action_type: "corroborated",
        uncertainty_explanation: "Visual frame interpretation flagged as uncertain (confidence: 0.68)",
        missing_evidence: [],
        contradictory_evidence: [],
        has_uncertainty: true,
      },
    ];

    render(
      <EvidenceViewer
        workflowSteps={corroboratedWithUncertainty}
        transcriptSegments={[]}
        frames={[]}
        duration={5}
      />
    );

    expect(screen.getByText("Has warnings")).toBeInTheDocument();
    const evidenceTabs = screen.getByRole("navigation", { name: "Evidence tabs" });
    const warningsTab = within(evidenceTabs).getByRole("button", { name: /Warnings/i });
    expect(warningsTab).toHaveTextContent("1");

    await user.click(warningsTab);
    expect(
      screen.getByText(/Visual frame interpretation flagged as uncertain \(confidence: 0\.68\)/i)
    ).toBeInTheDocument();
    expect(screen.queryByText(/No warnings/i)).not.toBeInTheDocument();
  });
});
