"use client";

import { useParams } from "next/navigation";
import { useRef, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Download,
  FileText,
  Image as ImageIcon,
  Loader2,
  Workflow,
} from "lucide-react";
import Link from "next/link";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { AuthenticatedThumbnail } from "@/components/ui/authenticated-thumbnail";
import {
  useUploadWorkflow,
  useUpdateStep,
  useApproveStep,
  useBulkApproveSteps,
} from "@/hooks/use-uploads";
import { summarizeBulkApprovalPlan } from "@/lib/workflow-review";
import { useUploadResults } from "@/hooks/use-upload-results";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { useToast } from "@/components/ui/toast";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from "@/components/ui/dialog";
import {
  getConfidenceColor,
  getConfidenceLabel,
  getReviewStatusColor,
  getReviewStatusLabel,
  getStatusColor,
  getStatusLabel,
  getWorkflowStatusColor,
  getWorkflowStatusLabel,
  formatTimestamp,
  uploadApi,
  type WorkflowStepResponse,
  type WorkflowStepUpdate,
} from "@/lib/api";

type TabId = "summary" | "documentation" | "sop" | "faq" | "transcript";
type StepFilterId = "all" | "pending" | "edited" | "needs_review" | "approved" | "rejected";

function getEvidenceBadge(evidenceType?: string): { label: string; className: string } {
  switch (evidenceType) {
    case "both":
      return { label: "Corroborated", className: "border-teal-500/30 bg-teal-500/10 text-teal-300" };
    case "audio":
      return { label: "Audio only", className: "border-blue-500/30 bg-blue-500/10 text-blue-300" };
    case "visual":
      return { label: "Visual only", className: "border-emerald-500/30 bg-emerald-500/10 text-emerald-300" };
    case "inferred":
      return { label: "Inferred", className: "border-amber-500/30 bg-amber-500/10 text-amber-300" };
    default:
      return { label: "Uncertain", className: "border-orange-500/30 bg-orange-500/10 text-orange-300" };
  }
}

function parseFrameIndex(ref: string): number | null {
  const match = ref.trim().match(/^frame_(\d+)(?:\.png)?$/i) ?? ref.trim().match(/^(\d+)$/);
  const raw = match?.[1];
  if (!raw) return null;
  const parsed = Number.parseInt(raw, 10);
  return Number.isNaN(parsed) ? null : parsed;
}

function Prose({ content }: { content: string }) {
  return (
    <div className="prose prose-invert prose-sm max-w-none prose-headings:font-display prose-headings:tracking-tight prose-h1:text-2xl prose-h2:text-xl prose-h2:mt-8 prose-p:leading-relaxed prose-a:text-indigo prose-code:text-teal prose-strong:text-foreground">
      <ReactMarkdown remarkPlugins={[remarkGfm]}>{content}</ReactMarkdown>
    </div>
  );
}

export default function RecordingPage() {
  const params = useParams<{ uploadId: string }>();
  const uploadId = params.uploadId;

  const {
    data: workflowData,
    isLoading: isWorkflowLoading,
    isError: isWorkflowError,
    error: workflowError,
  } = useUploadWorkflow(uploadId);
  const { mutateAsync: updateStep, isPending: isUpdating } = useUpdateStep();
  const { mutate: approveStep, isPending: isApproving } = useApproveStep();
  const { mutateAsync: bulkApproveSteps, isPending: isBulkApproving } = useBulkApproveSteps();
  const { data: resultsData, isLoading: isResultsLoading } = useUploadResults(uploadId);
  const { toast } = useToast();

  const [stepFilter, setStepFilter] = useState<StepFilterId>("all");
  const [bulkReviewNotes, setBulkReviewNotes] = useState<string>("");
  const [isBulkDialogOpen, setIsBulkDialogOpen] = useState<boolean>(false);
  const [exportingKind, setExportingKind] = useState<"markdown" | "pdf" | null>(null);
  const [bulkFeedback, setBulkFeedback] = useState<{
    type: "success" | "error";
    title: string;
    detail: string;
  } | null>(null);
  const bulkSubmitLockRef = useRef<boolean>(false);
  const [activeTab, setActiveTab] = useState<TabId>("summary");
  const [previewFrameIndex, setPreviewFrameIndex] = useState<number | null>(null);

  const steps: WorkflowStepResponse[] = workflowData?.steps ?? [];
  const bulkPlan = summarizeBulkApprovalPlan(steps);
  const needsReviewStepIds = new Set(bulkPlan.requiresReviewSteps.map((s) => s.step_id));
  const filteredSteps = steps.filter((step) => {
    if (stepFilter === "all") return true;
    if (stepFilter === "pending") return step.review_status === "pending";
    if (stepFilter === "edited") return step.review_status === "edited";
    if (stepFilter === "needs_review") return needsReviewStepIds.has(step.step_id);
    if (stepFilter === "approved") return step.review_status === "approved";
    if (stepFilter === "rejected") return step.review_status === "rejected";
    return true;
  });
  const frameTimestampMap = new Map(
    (resultsData?.frames ?? []).map((frame) => [frame.frame_index, frame.timestamp_seconds])
  );

  const handleStepEdit = async (stepId: string, data: WorkflowStepUpdate) => {
    try {
      await updateStep({ uploadId, stepId, data });
      toast({
        title: "Step Updated",
        description: "Step changes saved and reflected in exports.",
        variant: "success",
      });
    } catch (err) {
      toast({
        title: "Update Failed",
        description: err instanceof Error ? err.message : "Could not update step",
        variant: "destructive",
      });
    }
  };

  const handleApproveStep = (stepId: string, approved: boolean, stepReviewNotes?: string) => {
    approveStep(
      {
        uploadId,
        stepId,
        approved,
        reviewNotes: stepReviewNotes?.trim() || undefined,
      },
      {
        onSuccess: () => {
          toast({
            title: approved ? "Step Approved" : "Step Rejected",
            description: `Step ${approved ? "approved" : "rejected"} successfully`,
            variant: "success",
          });
        },
        onError: (err) => {
          toast({
            title: "Review Failed",
            description: err instanceof Error ? err.message : "Could not update review status",
            variant: "destructive",
          });
        },
      }
    );
  };

  const handleConfirmBulkApprove = async () => {
    if (isBulkApproving || bulkSubmitLockRef.current || bulkPlan.eligibleCount === 0) {
      return;
    }
    bulkSubmitLockRef.current = true;
    setBulkFeedback(null);
    try {
      const summary = await bulkApproveSteps({
        uploadId,
        reviewNotes: bulkReviewNotes.trim() || undefined,
      });
      setBulkReviewNotes("");
      setIsBulkDialogOpen(false);
      const detail = summary.message;
      setBulkFeedback({
        type: "success",
        title: "Bulk Approval Complete",
        detail,
      });
      toast({
        title: "Bulk Approval Complete",
        description: detail,
      });
    } catch (err) {
      const detail =
        err instanceof Error ? err.message : "Could not bulk approve workflow steps";
      setIsBulkDialogOpen(false);
      setBulkFeedback({
        type: "error",
        title: "Bulk Approval Failed",
        detail,
      });
      toast({
        title: "Bulk Approval Failed",
        description: detail,
        variant: "destructive",
      });
    } finally {
      bulkSubmitLockRef.current = false;
    }
  };

  const TABS = [
    { id: "summary" as TabId, label: "Summary", content: resultsData?.summary || null },
    {
      id: "documentation" as TabId,
      label: "Documentation",
      content: resultsData?.documentation || null,
    },
    { id: "sop" as TabId, label: "SOP", content: resultsData?.sop || null },
    { id: "faq" as TabId, label: "FAQ", content: resultsData?.faq || null },
    { id: "transcript" as TabId, label: "Transcript", content: resultsData?.transcript || null },
  ];

  const availableTabs = TABS.filter((tab) => tab.content);
  const effectiveActiveTab = availableTabs.some((tab) => tab.id === activeTab)
    ? activeTab
    : availableTabs[0]?.id;
  const activeContent = TABS.find((tab) => tab.id === effectiveActiveTab)?.content ?? null;

  const handleExportMarkdown = async () => {
    if (exportingKind !== null) return;
    setExportingKind("markdown");
    try {
      const markdownBlob = await uploadApi.exportMarkdown(uploadId);
      const url = URL.createObjectURL(markdownBlob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${uploadId}.md`;
      a.click();
      URL.revokeObjectURL(url);
      toast({
        title: "Downloaded",
        description: "Markdown file downloaded successfully",
        variant: "success",
      });
    } catch (err) {
      toast({
        title: "Export Failed",
        description: err instanceof Error ? err.message : "Failed to download markdown",
        variant: "destructive",
      });
    } finally {
      setExportingKind(null);
    }
  };

  const handleExportPdf = async () => {
    if (exportingKind !== null) return;
    setExportingKind("pdf");
    try {
      const pdfBlob = await uploadApi.exportPdf(uploadId);
      const url = URL.createObjectURL(pdfBlob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${uploadId}.pdf`;
      a.click();
      URL.revokeObjectURL(url);
      toast({
        title: "Downloaded",
        description: "PDF file downloaded successfully",
        variant: "success",
      });
    } catch (err) {
      toast({
        title: "Export Failed",
        description: err instanceof Error ? err.message : "Failed to download PDF",
        variant: "destructive",
      });
    } finally {
      setExportingKind(null);
    }
  };

  return (
    <main className="relative min-h-screen overflow-hidden">
      <div className="grid-overlay bg-mesh-glow absolute inset-0 -z-10 [mask-image:radial-gradient(ellipse_60%_50%_at_50%_0%,black,transparent)]" />

      {/* Header */}
      <header className="container flex flex-wrap items-center justify-between gap-3 py-5 sm:py-6">
        <Link
          href="/dashboard"
          className="flex items-center gap-2 font-display text-lg font-semibold"
        >
          <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-gradient-to-br from-indigo to-teal text-background">
            <Workflow className="h-4.5 w-4.5" strokeWidth={2.5} />
          </span>
          FlowMind
        </Link>
        <nav aria-label="Primary navigation" className="flex flex-wrap items-center gap-3 sm:gap-5">
          <Link
            href={`/results/${uploadId}`}
            className="text-sm text-indigo-300 transition-colors hover:text-indigo-200 whitespace-nowrap"
          >
            Docs &amp; evidence
          </Link>
          <Link
            href="/dashboard"
            className="text-sm text-muted transition-colors hover:text-foreground whitespace-nowrap"
          >
            Dashboard
          </Link>
          <Link
            href="/upload"
            className="text-sm text-muted transition-colors hover:text-foreground whitespace-nowrap"
          >
            Upload another
          </Link>
        </nav>
      </header>

      {/* Status Banner */}
      {(workflowData || resultsData?.status) && (
        <div className="container pb-6 pt-6 border-y border-border/10 border-t border-indigo-500/20">
          <div className="flex items-center gap-3">
            {resultsData?.status && (
              <Badge className={getStatusColor(resultsData.status)}>
                {getStatusLabel(resultsData.status)}
              </Badge>
            )}
            {workflowData && (
              <>
                <span className="text-sm text-muted">Workflow:</span>
                <Badge className={getWorkflowStatusColor(workflowData.overall_review_status)}>
                  {getWorkflowStatusLabel(workflowData.overall_review_status)}
                </Badge>
              </>
            )}
          </div>
        </div>
      )}

      {/* Main Content */}
      <div className="container flex flex-col items-center pb-24 pt-12 text-center">
        {/* Pipeline Steps */}
        <nav aria-label="Pipeline progress" className="mb-12">
          <div className="flex items-center gap-2 sm:hidden">
            <span className="font-mono text-[11px] uppercase tracking-wider text-teal">
              Step 3 of 3
            </span>
            <span className="text-muted/30">·</span>
            <span className="font-mono text-[11px] uppercase tracking-wider text-muted/70">
              Results
            </span>
          </div>
          <div className="hidden items-center gap-2 sm:flex">
            {[
              { label: "Upload", active: false, built: true },
              { label: "Processing", active: false, built: true },
              { label: "Results", active: true, built: true },
            ].map((step, index) => (
              <div key={step.label} className="flex items-center gap-2">
                <span
                  className={`font-mono text-[11px] uppercase tracking-wider ${
                    step.active ? "text-teal" : step.built ? "text-muted/60" : "text-muted/30"
                  }`}
                >
                  {step.label}
                </span>
                {index < 2 && <span className="h-px w-6 bg-border/20" aria-hidden="true" />}
              </div>
            ))}
          </div>
        </nav>

        <span className="font-mono text-xs uppercase tracking-[0.2em] text-indigo/70">Step 3</span>

        <h1 className="mt-4 max-w-xl text-balance font-display text-3xl font-semibold tracking-tight md:text-4xl">
          {workflowData?.workflow_title || "Workflow"}
        </h1>

        {/* Content Area */}
        <div className="mt-8 w-full max-w-2xl text-left">
          {/* Loading & Error states */}
          {(isWorkflowLoading || isResultsLoading) && steps.length === 0 && (
            <div className="glass-panel flex flex-col items-center gap-3 rounded-2xl p-10 text-center mb-6">
              <Loader2 className="h-6 w-6 animate-spin text-indigo" />
              <p className="text-sm text-muted">Loading workflow steps…</p>
            </div>
          )}

          {isWorkflowError && !isWorkflowLoading && (
            <div className="flex flex-col items-center gap-3 rounded-2xl border border-red-500/25 bg-red-500/[0.05] p-8 text-center mb-6">
              <AlertTriangle className="h-6 w-6 text-red-400" />
              <p className="text-sm font-medium text-foreground">Couldn&apos;t load workflow</p>
              <p className="text-xs text-muted max-w-md">
                {workflowError instanceof Error
                  ? workflowError.message
                  : "This recording may still be processing, require sign-in, or not exist."}
              </p>
              <div className="flex flex-wrap items-center justify-center gap-3 mt-1">
                <Link href={`/processing/${uploadId}`} className="text-xs text-indigo-300 hover:underline">
                  Check processing status
                </Link>
                <Link href="/login" className="text-xs text-muted hover:text-foreground">
                  Sign in
                </Link>
              </div>
            </div>
          )}

          {!isWorkflowLoading && !isWorkflowError && steps.length === 0 && resultsData?.status === "completed" && (
            <div className="glass-panel flex flex-col items-center gap-3 rounded-2xl p-8 text-center mb-6">
              <FileText className="h-6 w-6 text-muted" />
              <p className="text-sm font-medium text-foreground">No structured steps generated</p>
              <p className="text-xs text-muted max-w-sm">
                This recording completed without reconstructable workflow steps. Review the generated documentation or transcript below.
              </p>
            </div>
          )}

          {/* Step Filter Pills */}
          {steps.length > 0 && (
            <div className="mb-4 flex flex-wrap gap-2" role="group" aria-label="Filter workflow steps">
              {(
                [
                  { id: "all", label: `All (${steps.length})` },
                  {
                    id: "pending",
                    label: `Pending (${steps.filter((s) => s.review_status === "pending").length})`,
                  },
                  ...(steps.some((s) => s.review_status === "edited")
                    ? [
                        {
                          id: "edited" as const,
                          label: `Edited (${steps.filter((s) => s.review_status === "edited").length})`,
                        },
                      ]
                    : []),
                  {
                    id: "needs_review",
                    label: `Needs review (${bulkPlan.requiresReviewCount})`,
                  },
                  {
                    id: "approved",
                    label: `Approved (${steps.filter((s) => s.review_status === "approved").length})`,
                  },
                  {
                    id: "rejected",
                    label: `Rejected (${steps.filter((s) => s.review_status === "rejected").length})`,
                  },
                ] as const
              ).map((pill) => (
                <button
                  key={pill.id}
                  type="button"
                  onClick={() => setStepFilter(pill.id)}
                  className={`rounded-full border px-3 py-1 font-mono text-[11px] transition-colors ${
                    stepFilter === pill.id
                      ? "border-indigo-400/60 bg-indigo-500/20 text-indigo-200"
                      : "border-white/10 bg-white/5 text-muted hover:text-foreground"
                  }`}
                >
                  {pill.label}
                </button>
              ))}
            </div>
          )}

          {/* Bulk Review Summary & Actions */}
          {steps.length > 0 && (
            <div className="glass-panel rounded-xl p-4 mb-6 border border-border/10">
              <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
                    <span>
                      <strong className="text-foreground">{bulkPlan.totalCount}</strong> total
                    </span>
                    <span>·</span>
                    <span>
                      <strong className="text-emerald-400">{bulkPlan.alreadyApprovedCount}</strong>{" "}
                      approved
                    </span>
                    <span>·</span>
                    <span>
                      <strong className="text-indigo-400">{bulkPlan.eligibleCount}</strong> eligible
                    </span>
                    <span>·</span>
                    <span>
                      <strong className="text-amber-400">{bulkPlan.requiresReviewCount}</strong>{" "}
                      {bulkPlan.requiresReviewCount === 1 ? "requires review" : "require review"}
                    </span>
                  </div>
                  {bulkPlan.eligibleCount === 0 && bulkPlan.requiresReviewCount > 0 && (
                    <p className="text-xs text-amber-300">
                      Remaining unapproved steps are uncertain or flagged and require individual review.
                    </p>
                  )}
                </div>
                <Button
                  variant="clay"
                  size="sm"
                  onClick={() => {
                    setBulkFeedback(null);
                    setIsBulkDialogOpen(true);
                  }}
                  disabled={bulkPlan.eligibleCount === 0 || isBulkApproving}
                >
                  {isBulkApproving ? (
                    <>
                      <Loader2 className="h-3.5 w-3.5 animate-spin" /> Approving...
                    </>
                  ) : (
                    "Approve all"
                  )}
                </Button>
              </div>

              {bulkFeedback && (
                <div
                  role={bulkFeedback.type === "error" ? "alert" : "status"}
                  className={`mt-3 flex items-start gap-2 rounded-lg border px-3 py-2 text-xs ${
                    bulkFeedback.type === "error"
                      ? "border-red-500/30 bg-red-500/10 text-red-300"
                      : "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                  }`}
                >
                  {bulkFeedback.type === "error" ? (
                    <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  ) : (
                    <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  )}
                  <div>
                    <p className="font-medium">{bulkFeedback.title}</p>
                    <p className="mt-0.5 opacity-90">{bulkFeedback.detail}</p>
                  </div>
                </div>
              )}
            </div>
          )}

          {/* Step-by-Step View */}
          {steps.length > 0 && filteredSteps.length === 0 && (
            <div className="glass-panel rounded-xl p-6 mb-8 text-center text-sm text-muted">
              No steps match the selected filter.
            </div>
          )}
          {filteredSteps.length > 0 && (
            <div className="space-y-6 mb-8">
              {filteredSteps.map((step) => {
                const evidenceBadge = getEvidenceBadge(step.evidence_type);
                return (
                <div
                  key={step.step_id}
                  id={`step-${step.step_id}`}
                  className="glass-panel rounded-xl p-6 border border-border/10 scroll-mt-8"
                >
                  <div className="flex flex-col gap-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-xs font-mono uppercase tracking-wider text-indigo-400">
                        Step {step.step_number}
                      </span>
                      <span className="font-mono text-[11px] text-muted">
                        {formatTimestamp(step.start_timestamp)}
                        {step.end_timestamp !== null ? ` – ${formatTimestamp(step.end_timestamp)}` : ""}
                      </span>
                      <Badge className={`text-xs ${getConfidenceColor(step.confidence_level)}`}>
                        {getConfidenceLabel(step.confidence_level)}
                      </Badge>
                      <Badge className={`text-xs border ${evidenceBadge.className}`}>
                        {evidenceBadge.label}
                      </Badge>
                      {step.review_status === "pending" && (
                        <span className="inline-flex items-center gap-1 text-xs text-amber-400">
                          <AlertTriangle className="h-3 w-3" /> Pending
                        </span>
                      )}
                    </div>

                    <h3 className="font-semibold text-foreground">{step.action_title}</h3>

                    {step.interface_location && (
                      <p className="text-sm text-muted">
                        <span className="text-xs uppercase tracking-wider text-muted/70 mr-1.5">
                          Location:
                        </span>
                        {step.interface_location}
                      </p>
                    )}

                    {step.user_action && (
                      <p className="text-sm text-foreground/90">
                        <span className="text-xs uppercase tracking-wider text-muted/70 mr-1.5">
                          Action:
                        </span>
                        {step.user_action}
                      </p>
                    )}

                    {step.detailed_instructions && (
                      <p className="text-sm text-muted">{step.detailed_instructions}</p>
                    )}

                    {step.expected_result && (
                      <div className="flex gap-2">
                        <span className="text-xs text-muted">Expected:</span>
                        <span className="font-medium text-sm">{step.expected_result}</span>
                      </div>
                    )}

                    {step.uncertainty_explanation && (
                      <div className="flex items-start gap-2 rounded-lg border border-amber-500/20 bg-amber-500/5 px-3 py-2 text-xs text-amber-300">
                        <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                        <span>{step.uncertainty_explanation}</span>
                      </div>
                    )}

                    {step.contradictory_evidence && step.contradictory_evidence.length > 0 && (
                      <div className="rounded-lg border border-red-500/25 bg-red-500/10 px-3 py-2 text-xs text-red-200 space-y-1">
                        <p className="font-medium">Conflicting evidence:</p>
                        {step.contradictory_evidence.map((item, idx) => (
                          <p key={`${step.step_id}-contra-${idx}`}>• {item}</p>
                        ))}
                      </div>
                    )}

                    {step.missing_evidence && step.missing_evidence.length > 0 && (
                      <div className="rounded-lg border border-white/10 bg-white/[0.03] px-3 py-2 text-xs text-muted space-y-1">
                        <p className="font-medium text-foreground/80">Missing evidence:</p>
                        {step.missing_evidence.map((item, idx) => (
                          <p key={`${step.step_id}-miss-${idx}`}>• {item}</p>
                        ))}
                      </div>
                    )}

                    {step.review_notes && (
                      <div className="rounded-lg border border-indigo-500/20 bg-indigo-500/5 px-3 py-2 text-xs text-indigo-200">
                        <span className="font-medium">Review notes:</span> {step.review_notes}
                      </div>
                    )}

                    {/* Transcript Evidence */}
                    {step.transcript_evidence.length > 0 && (
                      <div className="mt-3 p-3 bg-white/5 rounded-lg">
                        <p className="text-xs text-muted mb-1.5">Transcript Evidence:</p>
                        <ul className="space-y-1 text-sm font-mono text-muted">
                          {step.transcript_evidence.map((snippet, snippetIdx) => (
                            <li key={`${step.step_id}-tr-${snippetIdx}`} className="leading-relaxed">
                              {snippet}
                            </li>
                          ))}
                        </ul>
                      </div>
                    )}

                    {/* Screenshot Evidence */}
                    {step.screenshot_evidence.length > 0 && (
                      <div className="mt-3 p-3 bg-white/5 rounded-lg">
                        <p className="text-xs text-muted mb-2">Screenshot Evidence:</p>
                        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
                          {step.screenshot_evidence.map((ref, shotIdx) => {
                            const frameIndex = parseFrameIndex(ref);
                            if (frameIndex === null) {
                              return (
                                <div
                                  key={`${step.step_id}-shot-${shotIdx}`}
                                  className="flex aspect-video flex-col items-center justify-center rounded-lg border border-border/15 bg-black/20 p-2 text-center text-xs text-muted"
                                >
                                  <ImageIcon className="mb-1 h-4 w-4 text-muted/60" />
                                  <span className="font-mono">{ref}</span>
                                </div>
                              );
                            }
                            const frameTs = frameTimestampMap.get(frameIndex);
                            return (
                              <button
                                key={`${step.step_id}-frame-${frameIndex}`}
                                type="button"
                                onClick={() => setPreviewFrameIndex(frameIndex)}
                                className="group relative aspect-video overflow-hidden rounded-lg border border-border/20 bg-black/30 text-left transition-colors hover:border-indigo-400/50"
                              >
                                <AuthenticatedThumbnail
                                  src={uploadApi.getFrameUrl(uploadId, frameIndex)}
                                  alt={`Step ${step.step_number} screenshot frame ${frameIndex}`}
                                  className="h-full w-full object-cover transition-transform group-hover:scale-105"
                                  fallback={
                                    <div className="flex h-full w-full flex-col items-center justify-center bg-black/30 text-xs text-muted">
                                      <ImageIcon className="mb-1 h-5 w-5 text-muted/50" />
                                      <span className="font-mono">Frame {frameIndex}</span>
                                    </div>
                                  }
                                />
                                <div className="absolute inset-x-0 bottom-0 flex items-center justify-between bg-black/70 px-2 py-1 text-[10px] font-mono text-white">
                                  <span>Frame {frameIndex}</span>
                                  {frameTs !== undefined && <span>{formatTimestamp(frameTs)}</span>}
                                </div>
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    )}

                    {/* Action Controls */}
                    <div className="mt-4 pt-3 border-t border-border/10">
                      <ReviewStepControls
                        step={step}
                        onEdit={handleStepEdit}
                        onApprove={handleApproveStep}
                        isBusy={isUpdating || isApproving || isBulkApproving}
                      />
                    </div>
                  </div>
                </div>
                );
              })}
            </div>
          )}

          {/* Document Tabs */}
          {resultsData?.status === "completed" && availableTabs.length > 0 && (
            <div className="glass-panel rounded-2xl p-6 md:p-10 border-b border-border/10">
              <div className="flex flex-col gap-3 border-b border-border/10 px-4 py-3 sm:flex-row sm:items-center sm:justify-between">
                <div>
                  <span className="editorial-kicker text-indigo/70">Document</span>
                  <p className="mt-0.5 truncate text-sm font-medium text-foreground">
                    {resultsData.original_filename}
                  </p>
                </div>
                <div className="flex shrink-0 gap-2">
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={handleExportMarkdown}
                    disabled={exportingKind !== null}
                  >
                    {exportingKind === "markdown" ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Download className="h-3.5 w-3.5" />
                    )}{" "}
                    Markdown
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={handleExportPdf}
                    disabled={exportingKind !== null}
                  >
                    {exportingKind === "pdf" ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Download className="h-3.5 w-3.5" />
                    )}{" "}
                    PDF
                  </Button>
                </div>
              </div>

              {/* Tabs */}
              <div className="flex flex-wrap gap-x-4 gap-y-0 border-b border-border/10 px-4 sm:flex-nowrap sm:gap-5 sm:overflow-x-auto [-ms-overflow-style:none] [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
                {TABS.map((tab) => (
                  <button
                    key={tab.id}
                    onClick={() => setActiveTab(tab.id)}
                    aria-current={effectiveActiveTab === tab.id ? "true" : undefined}
                    className={`relative shrink-0 whitespace-nowrap py-3 font-mono text-[11px] uppercase tracking-wider transition-colors ${
                      effectiveActiveTab === tab.id
                        ? "text-foreground"
                        : "text-muted hover:text-foreground"
                    }`}
                  >
                    {tab.label}
                    {effectiveActiveTab === tab.id && (
                      <span className="absolute inset-x-0 -bottom-px h-[2px] rounded-full bg-gradient-to-r from-indigo to-teal" />
                    )}
                  </button>
                ))}
              </div>

              {/* Tab Content */}
              <div className="p-4 pt-6">
                {activeContent ? (
                  <div className="editorial-surface p-6 md:p-10">
                    <div className="mb-6 flex items-center justify-between border-b border-border/10 pb-4">
                      <span className="editorial-kicker text-muted">
                        {availableTabs.find((t) => t.id === effectiveActiveTab)?.label}
                      </span>
                    </div>
                    <Prose content={activeContent} />
                  </div>
                ) : (
                  <p className="p-6 text-sm text-muted">
                    This section wasn&apos;t generated for this recording.
                  </p>
                )}
              </div>
            </div>
          )}

          {/* Step-by-Step Navigation */}
          {steps.length > 0 && (
            <div className="mt-8 pt-8 border-t border-border/10">
              <h3 className="text-sm font-medium text-muted uppercase tracking-wider mb-4">
                Workflow Steps
              </h3>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                {steps.map((step) => (
                  <a
                    key={step.step_id}
                    href={`#step-${step.step_id}`}
                    onClick={() => setStepFilter("all")}
                    className="rounded-xl border border-white/10 bg-white/[0.02] p-3 text-xs text-muted transition-colors hover:border-indigo-400/40 hover:bg-white/[0.05]"
                  >
                    <div className="flex items-center gap-2 mb-1">
                      <span className="font-mono text-[10px] uppercase tracking-wider text-indigo-300">
                        Step {step.step_number}
                      </span>
                      <Badge className={`text-xs ${getConfidenceColor(step.confidence_level)}`}>
                        {getConfidenceLabel(step.confidence_level)}
                      </Badge>
                    </div>
                    <p className="line-clamp-2 text-foreground/85">{step.action_title}</p>
                  </a>
                ))}
              </div>
            </div>
          )}
          {/* Bulk Approval Confirmation Dialog */}
          <Dialog
            open={isBulkDialogOpen}
            onOpenChange={(open) => {
              if (!isBulkApproving) setIsBulkDialogOpen(open);
            }}
          >
            <DialogContent>
              <DialogHeader>
                <DialogTitle>Confirm bulk step approval</DialogTitle>
                <DialogDescription>
                  Review which workflow steps are eligible for automatic approval.
                </DialogDescription>
              </DialogHeader>

              <div className="space-y-3 text-sm">
                <p className="text-foreground">
                  <strong>{bulkPlan.eligibleCount}</strong> eligible step
                  {bulkPlan.eligibleCount === 1 ? "" : "s"} will be approved.
                </p>
                <p className="text-amber-300">
                  <strong>{bulkPlan.requiresReviewCount}</strong> step
                  {bulkPlan.requiresReviewCount === 1 ? " requires" : "s require"} review and will be
                  skipped.
                </p>
                {bulkPlan.requiresReviewSteps.length > 0 && (
                  <ul className="max-h-32 overflow-y-auto rounded-lg border border-amber-500/20 bg-amber-500/5 px-3 py-2 text-xs text-amber-200 space-y-1">
                    {bulkPlan.requiresReviewSteps.map((s) => (
                      <li key={s.step_id}>
                        Step {s.step_number}: {s.action_title}
                      </li>
                    ))}
                  </ul>
                )}
                {bulkPlan.alreadyApprovedCount > 0 && (
                  <p className="text-xs text-muted">
                    {bulkPlan.alreadyApprovedCount} step
                    {bulkPlan.alreadyApprovedCount === 1 ? "" : "s"} already approved.
                  </p>
                )}
                <div>
                  <label className="block text-xs text-muted mb-1">
                    Bulk Review Notes (optional)
                  </label>
                  <input
                    value={bulkReviewNotes}
                    onChange={(e) => setBulkReviewNotes(e.target.value)}
                    disabled={isBulkApproving}
                    className="w-full rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-sm text-foreground"
                    placeholder="Notes applied to approved steps"
                  />
                </div>
              </div>

              <DialogFooter>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => setIsBulkDialogOpen(false)}
                  disabled={isBulkApproving}
                >
                  Cancel
                </Button>
                <Button
                  variant="clay"
                  size="sm"
                  onClick={handleConfirmBulkApprove}
                  disabled={isBulkApproving || bulkPlan.eligibleCount === 0}
                >
                  {isBulkApproving ? "Approving..." : "Confirm approve all"}
                </Button>
              </DialogFooter>
            </DialogContent>
          </Dialog>

          {/* Screenshot Preview Modal */}
          <Dialog
            open={previewFrameIndex !== null}
            onOpenChange={(open) => {
              if (!open) setPreviewFrameIndex(null);
            }}
          >
            <DialogContent className="max-w-3xl">
              <DialogHeader>
                <DialogTitle>
                  {previewFrameIndex !== null ? `Keyframe ${previewFrameIndex}` : "Screenshot"}
                </DialogTitle>
                <DialogDescription>
                  {previewFrameIndex !== null && frameTimestampMap.has(previewFrameIndex)
                    ? `Captured at ${formatTimestamp(frameTimestampMap.get(previewFrameIndex)!)}`
                    : "Extracted recording keyframe"}
                </DialogDescription>
              </DialogHeader>
              {previewFrameIndex !== null && (
                <div className="overflow-hidden rounded-lg border border-border/20 bg-black/40">
                  <AuthenticatedThumbnail
                    src={uploadApi.getFrameUrl(uploadId, previewFrameIndex)}
                    alt={`Keyframe ${previewFrameIndex}`}
                    className="max-h-[70vh] w-full object-contain"
                    fallback={
                      <div className="flex h-64 items-center justify-center text-sm text-muted">
                        Screenshot unavailable
                      </div>
                    }
                  />
                </div>
              )}
            </DialogContent>
          </Dialog>
        </div>
      </div>
    </main>
  );
}

/* Review Step Controls Component */
function ReviewStepControls({
  step,
  onEdit,
  onApprove,
  isBusy,
}: {
  step: WorkflowStepResponse;
  onEdit: (stepId: string, data: WorkflowStepUpdate) => Promise<void>;
  onApprove: (stepId: string, approved: boolean, stepReviewNotes?: string) => void;
  isBusy: boolean;
}) {
  const [isEditing, setIsEditing] = useState(false);
  const [actionTitle, setActionTitle] = useState(step.action_title);
  const [detailedInstructions, setDetailedInstructions] = useState(step.detailed_instructions ?? "");
  const [expectedResult, setExpectedResult] = useState(step.expected_result ?? "");
  const [interfaceLocation, setInterfaceLocation] = useState(step.interface_location ?? "");
  const [userAction, setUserAction] = useState(step.user_action ?? "");
  const [stepReviewNotes, setStepReviewNotes] = useState(step.review_notes ?? "");

  const openEditor = () => {
    setActionTitle(step.action_title);
    setDetailedInstructions(step.detailed_instructions ?? "");
    setExpectedResult(step.expected_result ?? "");
    setInterfaceLocation(step.interface_location ?? "");
    setUserAction(step.user_action ?? "");
    setStepReviewNotes(step.review_notes ?? "");
    setIsEditing(true);
  };

  const handleSave = async () => {
    await onEdit(step.step_id, {
      action_title: actionTitle.trim() || undefined,
      detailed_instructions: detailedInstructions.trim() || null,
      expected_result: expectedResult.trim() || null,
      interface_location: interfaceLocation.trim() || null,
      user_action: userAction.trim() || null,
      review_notes: stepReviewNotes.trim() || null,
    });
    setIsEditing(false);
  };

  return (
    <div className="mt-4 pt-3 border-t border-border/10">
      {/* Review Status */}
      <div className="mb-3 flex items-center gap-2">
        <span className="text-xs text-muted">Review Status:</span>
        <Badge className={`text-xs ${getReviewStatusColor(step.review_status)}`}>
          {getReviewStatusLabel(step.review_status)}
        </Badge>
      </div>

      {/* Action Buttons */}
      <div className="flex flex-wrap gap-2">
        <Button
          variant="outline"
          size="sm"
          onClick={openEditor}
          disabled={isBusy}
          className="flex-1"
        >
          {step.review_status === "approved" ? "Edit (re-opens review)" : "Edit"}
        </Button>

        {step.review_status !== "approved" ? (
          <>
            <Button
              variant="outline"
              size="sm"
              onClick={() => onApprove(step.step_id, true, stepReviewNotes)}
              disabled={isBusy}
              className="flex-1"
            >
              Approve
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => onApprove(step.step_id, false, stepReviewNotes)}
              disabled={isBusy}
              className="flex-1"
            >
              Reject
            </Button>
          </>
        ) : (
          <Button variant="outline" size="sm" disabled className="opacity-60 cursor-not-allowed">
            Approved
          </Button>
        )}
      </div>

      {/* Edit Dialog */}
      <Dialog open={isEditing} onOpenChange={setIsEditing}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Edit Step: {step.action_title}</DialogTitle>
            <DialogDescription>Edit the step details below.</DialogDescription>
          </DialogHeader>

          <div className="space-y-4">
            <div>
              <label className="block text-sm text-muted mb-1">Action Title</label>
              <input
                value={actionTitle}
                onChange={(e) => setActionTitle(e.target.value)}
                className="w-full rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-sm text-foreground"
                placeholder="e.g. Open the File menu"
              />
            </div>

            <div>
              <label className="block text-sm text-muted mb-1">Detailed Instructions</label>
              <textarea
                value={detailedInstructions}
                onChange={(e) => setDetailedInstructions(e.target.value)}
                className="w-full rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-sm text-foreground"
                rows={3}
                placeholder="Enter detailed, actionable instructions"
              />
            </div>

            <div>
              <label className="block text-sm text-muted mb-1">Expected Result</label>
              <input
                value={expectedResult}
                onChange={(e) => setExpectedResult(e.target.value)}
                className="w-full rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-sm text-foreground"
                placeholder="e.g. The file is opened successfully"
              />
            </div>

            <div>
              <label className="block text-sm text-muted mb-1">Interface Location</label>
              <input
                value={interfaceLocation}
                onChange={(e) => setInterfaceLocation(e.target.value)}
                className="w-full rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-sm text-foreground"
                placeholder="e.g. File > Open menu"
              />
            </div>

            <div>
              <label className="block text-sm text-muted mb-1">User Action</label>
              <input
                value={userAction}
                onChange={(e) => setUserAction(e.target.value)}
                className="w-full rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-sm text-foreground"
                placeholder="e.g. Click the Open button"
              />
            </div>

            <div>
              <label className="block text-sm text-muted mb-1">Review Notes (optional)</label>
              <input
                value={stepReviewNotes}
                onChange={(e) => setStepReviewNotes(e.target.value)}
                className="w-full rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-sm text-foreground"
                placeholder="Notes for approval/rejection"
              />
            </div>
          </div>

          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setIsEditing(false)}>
              Cancel
            </Button>
            <Button variant="clay" size="sm" onClick={handleSave} disabled={isBusy}>
              Save
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
