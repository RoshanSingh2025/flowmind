import type { WorkflowStepResponse } from "@/lib/api";

export type BulkSkipReasonCode =
  | "already_approved"
  | "rejected"
  | "review_required"
  | "uncertain"
  | "low_confidence";

export interface StepEligibilityResult {
  eligible: boolean;
  reasonCode: BulkSkipReasonCode | null;
  reason: string | null;
}

export interface BulkApprovalPlan {
  eligibleSteps: WorkflowStepResponse[];
  requiresReviewSteps: WorkflowStepResponse[];
  alreadyApprovedSteps: WorkflowStepResponse[];
  totalCount: number;
  eligibleCount: number;
  requiresReviewCount: number;
  alreadyApprovedCount: number;
}

/**
 * Evaluate whether a step is eligible for bulk approval under the same
 * business rules enforced by the backend `PUT /workflow/approve-all` endpoint.
 */
export function evaluateStepBulkApprovalEligibility(
  step: WorkflowStepResponse
): StepEligibilityResult {
  if (step.review_status === "approved") {
    return {
      eligible: false,
      reasonCode: "already_approved",
      reason: "Step is already approved",
    };
  }
  if (step.review_status === "rejected") {
    return {
      eligible: false,
      reasonCode: "rejected",
      reason: "Rejected steps require explicit individual review",
    };
  }
  if (step.review_required) {
    return {
      eligible: false,
      reasonCode: "review_required",
      reason: "Step is explicitly flagged as requiring manual review",
    };
  }
  if (
    step.action_type === "uncertain" ||
    step.action_type === "inferred" ||
    step.evidence_type === "uncertain" ||
    step.evidence_type === "inferred" ||
    step.evidence_completeness === "conflicting" ||
    Boolean(step.uncertainty_explanation) ||
    Boolean(step.contradictory_evidence && step.contradictory_evidence.length > 0)
  ) {
    return {
      eligible: false,
      reasonCode: "uncertain",
      reason: "Step has uncertain or conflicting evidence and requires manual review",
    };
  }
  if (step.confidence_assessment < 0.5) {
    return {
      eligible: false,
      reasonCode: "low_confidence",
      reason: "Step confidence is below the automatic approval threshold",
    };
  }
  return { eligible: true, reasonCode: null, reason: null };
}

export function summarizeBulkApprovalPlan(steps: WorkflowStepResponse[]): BulkApprovalPlan {
  const eligibleSteps: WorkflowStepResponse[] = [];
  const requiresReviewSteps: WorkflowStepResponse[] = [];
  const alreadyApprovedSteps: WorkflowStepResponse[] = [];

  for (const step of steps) {
    const result = evaluateStepBulkApprovalEligibility(step);
    if (result.eligible) {
      eligibleSteps.push(step);
    } else if (result.reasonCode === "already_approved") {
      alreadyApprovedSteps.push(step);
    } else {
      requiresReviewSteps.push(step);
    }
  }

  return {
    eligibleSteps,
    requiresReviewSteps,
    alreadyApprovedSteps,
    totalCount: steps.length,
    eligibleCount: eligibleSteps.length,
    requiresReviewCount: requiresReviewSteps.length,
    alreadyApprovedCount: alreadyApprovedSteps.length,
  };
}
