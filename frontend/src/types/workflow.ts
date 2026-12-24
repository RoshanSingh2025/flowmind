/**
 * Workflow and step types mirroring the backend's canonical workflow schema.
 * These types represent the evidence-backed workflow representation.
 */

/** Review status for a workflow step. */
export type ReviewStatus =
  | "pending"        // AI-generated, not yet reviewed
  | "reviewing"      // User is currently reviewing
  | "approved"       // User has approved
  | "rejected"       // User has rejected this step
  | "edited";        // User has modified the step

/** Type of evidence supporting a workflow step. */
export type EvidenceType =
  | "audio"          // Only transcript/audio evidence
  | "visual"         // Only visual/screenshot evidence
  | "both"           // Both audio and visual evidence (corroborated)
  | "inferred"       // Inferred from context, not directly observed
  | "uncertain";     // Conflicting or insufficient evidence

/** How complete is the evidence for a step. */
export type EvidenceCompleteness =
  | "complete"       // Both audio and visual, clear agreement
  | "partial_audio"  // Has audio, missing visual
  | "partial_visual" // Has visual, missing audio
  | "minimal"        // Very limited evidence
  | "conflicting";   // Audio and visual disagree

/** Classification of how the action was determined. */
export type ActionType =
  | "explicit_audio"  // Speaker explicitly instructed this
  | "explicit_visual" // Clearly visible in frame analysis
  | "corroborated"    // Both audio and visual agree
  | "inferred"        // Reasonable inference from context
  | "uncertain";      // Conflicting or missing evidence

/** Overall workflow review status. */
export type WorkflowStatus =
  | "draft"                  // Being edited/constructed
  | "pending_review"         // Awaiting user review
  | "partially_approved"     // Some steps approved
  | "fully_approved"         // All steps approved
  | "archived";              // No longer active

/** Confidence level enum (wire format is numeric string; aliases kept for legacy fixtures). */
export type ConfidenceLevel =
  | "0.9"
  | "0.7"
  | "0.5"
  | "0.3"
  | "0.1"
  | "VERY_HIGH"
  | "HIGH"
  | "MODERATE"
  | "LOW"
  | "VERY_LOW"
  | "very_high"
  | "high"
  | "moderate"
  | "low"
  | "very_low";

/** Evidence reference for a workflow step. */
export interface EvidenceReference {
  evidence_type: "transcript" | "screenshot";
  evidence_id: string;
  timestamp?: number;      // Timestamp in seconds (for transcript evidence)
  frame_index?: number;    // Frame index (for screenshot evidence)
  confidence: number;
}

/** Individual workflow step returned by backend API endpoints. */
export interface WorkflowStepResponse {
  step_id: string;
  step_number: number;
  action_title: string;
  detailed_instructions: string | null;
  interface_location: string | null;
  user_action: string | null;
  expected_result: string | null;
  start_timestamp: number;
  end_timestamp: number | null;
  transcript_evidence: string[];
  screenshot_evidence: string[];
  confidence_assessment: number;
  confidence_level: ConfidenceLevel;
  review_required: boolean;
  user_approved: boolean | null;
  review_status: ReviewStatus;
  review_notes: string | null;

  // Phase 3: Evidence-backed fields
  evidence_type?: EvidenceType;
  evidence_completeness?: EvidenceCompleteness;
  action_type?: ActionType;
  uncertainty_explanation?: string | null;
  missing_evidence?: string[];
  contradictory_evidence?: string[];

  created_at?: string | null;
  updated_at?: string | null;

  // Optional computed helpers
  is_editable?: boolean;
  is_approved?: boolean;
  is_corroborated?: boolean;
  has_uncertainty?: boolean;
}

/** Individual workflow step with full evidence backing (alias of API shape for UI components). */
export interface WorkflowStep extends WorkflowStepResponse {
  evidence_type: EvidenceType;
  evidence_completeness: EvidenceCompleteness;
  action_type: ActionType;
}

/** Complete workflow returned by backend API endpoints. */
export interface WorkflowResponse {
  workflow_id: string;
  workflow_title: string;
  overview: string | null;
  application_context: string | null;
  prerequisites: string[];
  required_permissions: string[];
  steps: WorkflowStepResponse[];
  estimated_completion: number | null;
  overall_review_status: WorkflowStatus;
  evidence_coverage: number;
  created_at: string | null;
  updated_at: string | null;
}

/** Complete workflow with all steps. */
export interface Workflow extends WorkflowResponse {
  steps: WorkflowStep[];
  created_at: string;
  updated_at: string;
}

export interface WorkflowStepUpdate {
  action_title?: string;
  detailed_instructions?: string | null;
  interface_location?: string | null;
  user_action?: string | null;
  expected_result?: string | null;
  confidence_assessment?: number;
  review_required?: boolean;
  user_approved?: boolean | null;
  review_status?: ReviewStatus;
  review_notes?: string | null;
}

export interface StepApproveRequest {
  approved: boolean;
  review_notes?: string;
}

export interface BulkApproveRequest {
  review_notes?: string;
}

export interface BulkApproveStepSummary {
  step_id: string;
  step_number: number;
  action_title: string;
  status: ReviewStatus;
  reason_code?: string | null;
  reason?: string | null;
}

export interface BulkApproveResponse {
  workflow_id: string;
  overall_review_status: WorkflowStatus;
  total_steps: number;
  approved_count: number;
  skipped_count: number;
  requires_review_count: number;
  already_approved_count: number;
  approved_step_ids: string[];
  approved_steps: BulkApproveStepSummary[];
  skipped_steps: BulkApproveStepSummary[];
  message: string;
}

export interface RegenerateDocumentationRequest {
  confirm_overwrite?: boolean;
}

export interface RegenerateDocumentationResponse {
  upload_id: string;
  workflow_id: string;
  documentation: string;
  sop: string;
  faq: string;
  summary: string;
  regenerated_at: string;
  steps_used: number;
  approved_steps_count: number;
  uncertain_steps_count: number;
}

/** Workflow collection for listing. */
export interface WorkflowCollectionResponse {
  workflows: Workflow[];
  total: number;
  page: number;
  page_size: number;
  has_next: boolean;
}

/** Transcript segment with timestamp. */
export interface TranscriptSegment {
  text: string;
  start: number;
  end: number;
  confidence: number;
}

/** Frame/screenshot with metadata. */
export interface Frame {
  frame_index: number;
  timestamp_seconds: number;
  file_path: string;  // Relative path or URL
  sha256_hash: string;
  phash: string;
  width: number | null;
  height: number | null;
}

/** Evidence timeline event for synchronized view. */
export interface TimelineEvent {
  id: string;
  type: "transcript" | "frame" | "step";
  timestamp: number;
  end_timestamp?: number;
  data: TranscriptSegment | Frame | WorkflowStep;
  step_id?: string;  // Link to workflow step if applicable
}

/** Evidence indicator for UI display. */
export interface EvidenceIndicator {
  type: "audio" | "visual" | "both" | "inferred" | "uncertain" | "contradictory";
  label: string;
  color: string;
  tooltip: string;
}

/** Warning for unsupported/contradictory instructions. */
export interface EvidenceWarning {
  step_id: string;
  type:
    | "missing_visual"
    | "missing_audio"
    | "missing_evidence"
    | "contradictory"
    | "low_confidence"
    | "inferred"
    | "uncertainty";
  message: string;
  severity: "warning" | "error" | "info";
}

/** Props for evidence viewer component. */
export interface EvidenceViewerProps {
  workflow: Workflow;
  transcript: TranscriptSegment[];
  frames: Frame[];
  onStepSelect?: (step: WorkflowStep) => void;
  onTimestampClick?: (timestamp: number) => void;
}