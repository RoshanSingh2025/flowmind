"use client";

import {
  AlertTriangle,
  CheckCircle2,
  Download,
  FileText,
  Loader2,
  RefreshCw,
  Workflow,
  Mic,
  AlertCircle,
} from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { CopyButton } from "@/components/ui/copy-button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useToast } from "@/components/ui/toast";
import { useRetryUpload } from "@/hooks/use-retry-upload";
import { useUploadResults } from "@/hooks/use-upload-results";
import { useRegenerateDocumentation } from "@/hooks/use-uploads";
import { getWorkflowStatusColor, getWorkflowStatusLabel, uploadApi } from "@/lib/api";
import { API_URL, ApiError } from "@/lib/api-client";
import { EvidenceViewer } from "@/components/evidence-viewer";
import type { WorkflowStep, TranscriptSegment, Frame } from "@/types/workflow";

const PIPELINE_STEPS = [
  { label: "Upload", active: false, built: true },
  { label: "Processing", active: false, built: true },
  { label: "Results", active: true, built: true },
  { label: "Dashboard", active: false, built: true },
];

type TabId = "summary" | "documentation" | "sop" | "faq" | "transcript" | "evidence";

function Prose({ content }: { content: string }) {
  return (
    <div className="prose prose-invert prose-sm max-w-none prose-headings:font-display prose-headings:tracking-tight prose-h1:text-2xl prose-h2:text-xl prose-h2:mt-8 prose-p:leading-relaxed prose-a:text-indigo prose-code:text-teal prose-strong:text-foreground">
      <ReactMarkdown remarkPlugins={[remarkGfm]}>{content}</ReactMarkdown>
    </div>
  );
}

export default function ResultsPage() {
  const params = useParams<{ uploadId: string }>();
  const uploadId = params.uploadId;
  const [activeTab, setActiveTab] = useState<TabId>("summary");
  const [exportingKind, setExportingKind] = useState<"markdown" | "pdf" | null>(null);
  const [regenDialogOpen, setRegenDialogOpen] = useState(false);
  const [currentTime, setCurrentTime] = useState<number>(0);

  const { data, isLoading, isError, error } = useUploadResults(uploadId);
  const { mutate: retryUpload, isPending: isRetrying } = useRetryUpload(uploadId);
  const { mutateAsync: regenerateDocs, isPending: isRegenerating } =
    useRegenerateDocumentation(uploadId);
  const { toast } = useToast();

  const workflowSteps: WorkflowStep[] = data?.workflow_steps || [];
  // Never fabricate timestamps or confidence scores when backend arrays are absent.
  const transcriptSegments: TranscriptSegment[] = data?.transcription_segments ?? [];
  const frames: Frame[] = (data?.frames ?? []).map((frame) => ({
    ...frame,
    file_path: `${API_URL}${frame.url}`,
  }));
  const maxStepEnd =
    workflowSteps.length > 0
      ? Math.max(...workflowSteps.map((s) => s.end_timestamp ?? s.start_timestamp))
      : 0;
  const maxSegEnd =
    transcriptSegments.length > 0 ? Math.max(...transcriptSegments.map((s) => s.end)) : 0;
  const maxFrameTs =
    frames.length > 0 ? Math.max(...frames.map((f) => f.timestamp_seconds)) : 0;
  const duration = Math.max(maxStepEnd, maxSegEnd, maxFrameTs);

  const TABS: { id: TabId; label: string; icon: React.ComponentType<{className?: string}>; content: string | null | undefined }[] = data
    ? [
        { id: "summary", label: "Summary", icon: FileText, content: data.summary },
        { id: "documentation", label: "Documentation", icon: FileText, content: data.documentation },
        { id: "sop", label: "SOP", icon: FileText, content: data.sop },
        { id: "faq", label: "FAQ", icon: FileText, content: data.faq },
        { id: "transcript", label: "Transcript", icon: Mic, content: data.transcript },
        { id: "evidence", label: "Evidence", icon: AlertCircle, content: "evidence" },
      ]
    : [];

  const availableTabs = TABS.filter((tab) => tab.content);
  const effectiveActiveTab = availableTabs.some((tab) => tab.id === activeTab)
    ? activeTab
    : availableTabs[0]?.id;
  const activeContent = TABS.find((tab) => tab.id === effectiveActiveTab)?.content;

  const handleExport = async (kind: "markdown" | "pdf") => {
    if (exportingKind !== null) return;
    setExportingKind(kind);
    try {
      const blob =
        kind === "markdown"
          ? await uploadApi.exportMarkdown(uploadId)
          : await uploadApi.exportPdf(uploadId);
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `${uploadId}.${kind === "markdown" ? "md" : "pdf"}`;
      link.click();
      URL.revokeObjectURL(url);
      toast({
        title: "Export Downloaded",
        description: `${kind === "markdown" ? "Markdown" : "PDF"} bundle saved.`,
        variant: "success",
      });
    } catch (err) {
      toast({
        title: "Export Failed",
        description:
          err instanceof Error ? err.message : `Failed to export ${kind.toUpperCase()} document.`,
        variant: "destructive",
      });
    } finally {
      setExportingKind(null);
    }
  };

  const handleRegenerateConfirm = async () => {
    if (isRegenerating) return;
    try {
      const response = await regenerateDocs(true);
      setRegenDialogOpen(false);
      toast({
        title: "Documentation Regenerated",
        description: `Updated from ${response.steps_used} workflow step${
          response.steps_used === 1 ? "" : "s"
        } (${response.approved_steps_count} approved, ${response.uncertain_steps_count} uncertain).`,
        variant: "success",
      });
    } catch (err) {
      toast({
        title: "Regeneration Failed",
        description:
          err instanceof Error
            ? err.message
            : "Could not regenerate documentation. Existing documents were preserved.",
        variant: "destructive",
      });
    }
  };

  return (
    <main className="relative min-h-screen overflow-hidden">
      <div className="grid-overlay bg-mesh-glow absolute inset-0 -z-10 [mask-image:radial-gradient(ellipse_60%_50%_at_50%_0%,black,transparent)]" />

      <header className="container flex flex-wrap items-center justify-between gap-3 py-5 sm:py-6">
        <Link href="/" className="flex items-center gap-2 font-display text-lg font-semibold">
          <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-gradient-to-br from-indigo to-teal text-background">
            <Workflow className="h-4.5 w-4.5" strokeWidth={2.5} />
          </span>
          FlowMind
        </Link>
        <nav aria-label="Primary navigation" className="flex flex-wrap items-center gap-3 sm:gap-5">
          <Link href="/dashboard" className="text-sm text-muted transition-colors hover:text-foreground whitespace-nowrap">
            Dashboard
          </Link>
          <Link href="/upload" className="text-sm text-muted transition-colors hover:text-foreground whitespace-nowrap">
            Upload another
          </Link>
        </nav>
      </header>

      <div className="container flex flex-col items-center pb-24 pt-12 text-center">
        <nav aria-label="Pipeline progress" className="mb-12">
          <div className="flex items-center gap-2 sm:hidden">
            <span className="font-mono text-[11px] uppercase tracking-wider text-teal">
              Step 3 of {PIPELINE_STEPS.length}
            </span>
            <span className="text-muted/30">·</span>
            <span className="font-mono text-[11px] uppercase tracking-wider text-muted/70">
              Results
            </span>
          </div>
          <div className="hidden items-center gap-2 sm:flex">
            {PIPELINE_STEPS.map((step, index) => (
              <div key={step.label} className="flex items-center gap-2">
                <span
                  className={`font-mono text-[11px] uppercase tracking-wider ${
                    step.active ? "text-teal" : step.built ? "text-muted/60" : "text-muted/30"
                  }`}
                >
                  {step.label}
                </span>
                {index < PIPELINE_STEPS.length - 1 && (
                  <span className="h-px w-6 bg-border/20" aria-hidden="true" />
                )}
              </div>
            ))}
          </div>
        </nav>

        <span className="font-mono text-xs uppercase tracking-[0.2em] text-indigo/70">
          Step 3
        </span>
        <h1 className="mt-4 max-w-xl text-balance font-display text-3xl font-semibold tracking-tight md:text-4xl">
          Results
        </h1>

        <div className="mt-12 w-full max-w-7xl text-left">
          {isLoading && (
            <div className="glass-panel flex flex-col items-center gap-4 rounded-2xl p-12 text-center">
              <Loader2 className="h-6 w-6 animate-spin text-indigo" />
              <p className="text-sm text-muted">Loading results…</p>
            </div>
          )}

          {isError && (
            <div className="flex flex-col items-center gap-4 rounded-2xl border border-red-500/25 bg-red-500/[0.05] p-12 text-center">
              <AlertTriangle className="h-6 w-6 text-red-400" />
              <div>
                <p className="text-sm font-medium text-foreground">Couldn&apos;t load results</p>
                <p className="mt-1 max-w-xs text-xs text-muted">
                  {error instanceof Error ? error.message : "It may not exist, or the id is invalid."}
                </p>
              </div>
              {error instanceof ApiError && error.status === 401 ? (
                <Link href="/login" className="text-sm text-indigo hover:underline">
                  Sign in to view results
                </Link>
              ) : (
                <Link href="/dashboard" className="text-sm text-indigo hover:underline">
                  Back to Dashboard
                </Link>
              )}
            </div>
          )}

          {data && data.status !== "completed" && data.status !== "failed" && (
            <div className="glass-panel flex flex-col items-center gap-4 rounded-2xl p-12 text-center">
              <Loader2 className="h-6 w-6 animate-spin text-indigo" />
              <div>
                <p className="text-sm font-medium text-foreground">Still processing</p>
                <p className="mt-1 max-w-sm text-xs text-muted">
                  This recording hasn&apos;t finished processing yet (status: {data.status}).
                  Check the Processing page for live status.
                </p>
              </div>
              <Link href={`/processing/${uploadId}`} className="text-sm text-indigo hover:underline">
                View processing status
              </Link>
            </div>
          )}

          {data && data.status === "failed" && (
            <div className="flex flex-col items-center gap-4 rounded-2xl border border-red-500/25 bg-red-500/[0.05] p-12 text-center">
              <AlertTriangle className="h-6 w-6 text-red-400" />
              <div>
                <p className="text-sm font-medium text-foreground">Processing failed</p>
                <p className="mt-1 max-w-sm text-xs text-muted">
                  {data.error ?? "The pipeline failed for an unknown reason."}
                </p>
              </div>
              <div className="flex items-center gap-3">
                <Button
                  variant="clay"
                  size="sm"
                  disabled={isRetrying}
                  onClick={() =>
                    retryUpload(undefined, {
                      onSuccess: () =>
                        toast({
                          title: "Retry Queued",
                          description: "Processing restarted for this recording.",
                          variant: "success",
                        }),
                      onError: (err) =>
                        toast({
                          title: "Retry Failed",
                          description: err.message,
                          variant: "destructive",
                        }),
                    })
                  }
                >
                  {isRetrying ? (
                    <>
                      <Loader2 className="h-3.5 w-3.5 animate-spin" /> Retrying…
                    </>
                  ) : (
                    "Retry processing"
                  )}
                </Button>
                <Link href="/upload" className="text-sm text-indigo hover:underline">
                  Try a new upload
                </Link>
              </div>
            </div>
          )}

          {data && data.status === "completed" && availableTabs.length === 0 && (
            <div className="glass-panel flex flex-col items-center gap-4 rounded-2xl p-12 text-center">
              <FileText className="h-6 w-6 text-muted" />
              <p className="text-sm text-muted">
                Processing completed, but no documents were generated.
              </p>
            </div>
          )}

          {data && data.status === "completed" && availableTabs.length > 0 && (
            <div className="glass-panel rounded-2xl p-2 min-h-[620px] lg:h-[calc(100vh-260px)] flex flex-col">
              <div className="flex flex-col gap-3 border-b border-border/10 px-4 py-3 sm:flex-row sm:items-center sm:justify-between">
                <div>
                  <span className="editorial-kicker text-indigo/70">Document</span>
                  <p className="mt-0.5 truncate text-sm font-medium text-foreground">
                    {data.original_filename}
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-1.5 sm:gap-2">
                  {data.overall_review_status && (
                    <Badge className={getWorkflowStatusColor(data.overall_review_status)}>
                      {getWorkflowStatusLabel(data.overall_review_status)}
                    </Badge>
                  )}
                  <Button asChild variant="clay" size="sm">
                    <Link href={`/recordings/${uploadId}`}>
                      <CheckCircle2 className="h-3.5 w-3.5" /> Review &amp; Approve
                    </Link>
                  </Button>
                  {data.workflow_id && (
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={isRegenerating}
                      onClick={() => setRegenDialogOpen(true)}
                    >
                      {isRegenerating ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <RefreshCw className="h-3.5 w-3.5" />
                      )}{" "}
                      Regenerate Docs
                    </Button>
                  )}
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={exportingKind !== null}
                    onClick={() => handleExport("markdown")}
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
                    disabled={exportingKind !== null}
                    onClick={() => handleExport("pdf")}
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
              <div
                className="flex flex-wrap gap-x-4 gap-y-0 border-b border-border/10 px-4 sm:flex-nowrap sm:gap-5 sm:overflow-x-auto [-ms-overflow-style:none] [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
              >
                {availableTabs.map((tab) => {
                  const Icon = tab.icon;
                  return (
                    <button
                      key={tab.id}
                      onClick={() => setActiveTab(tab.id)}
                      aria-current={effectiveActiveTab === tab.id ? "true" : undefined}
                      className={`relative shrink-0 whitespace-nowrap py-3 font-mono text-[11px] uppercase tracking-wider transition-colors flex items-center gap-1.5 ${
                        effectiveActiveTab === tab.id
                          ? "text-foreground"
                          : "text-muted hover:text-foreground"
                      }`}
                    >
                      <Icon className="h-3.5 w-3.5" />
                      {tab.label}
                      {effectiveActiveTab === tab.id && (
                        <span className="absolute inset-x-0 -bottom-px h-[2px] rounded-full bg-gradient-to-r from-indigo to-teal" />
                      )}
                    </button>
                  );
                })}
              </div>

              {/* Tab Content */}
              <div className="flex-1 overflow-hidden p-4">
                {effectiveActiveTab === "evidence" ? (
                  <div className="h-full">
                    <EvidenceViewer
                      workflowSteps={workflowSteps}
                      transcriptSegments={transcriptSegments}
                      frames={frames}
                      currentTime={currentTime}
                      onTimeChange={setCurrentTime}
                      duration={duration}
                    />
                  </div>
                ) : activeContent ? (
                  <div className="editorial-surface p-6 md:p-10 h-full overflow-y-auto">
                    <div className="mb-6 flex items-center justify-between border-b border-border/10 pb-4">
                      <span className="editorial-kicker text-muted">
                        {availableTabs.find((t) => t.id === effectiveActiveTab)?.label}
                      </span>
                      <CopyButton text={activeContent} />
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
        </div>
      </div>

      <Dialog
        open={regenDialogOpen}
        onOpenChange={(open) => {
          if (!isRegenerating) setRegenDialogOpen(open);
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Regenerate Documentation?</DialogTitle>
            <DialogDescription>
              This replaces the current Documentation, SOP, FAQ, and Summary sections with a fresh
              AI draft generated from your latest canonical workflow steps ({workflowSteps.length}{" "}
              step{workflowSteps.length === 1 ? "" : "s"}). Approved and edited steps, timestamps,
              evidence references, and uncertainty warnings are preserved. Existing documents remain
              untouched if generation fails.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button
              variant="outline"
              onClick={() => setRegenDialogOpen(false)}
              disabled={isRegenerating}
            >
              Cancel
            </Button>
            <Button
              variant="clay"
              onClick={handleRegenerateConfirm}
              disabled={isRegenerating}
            >
              {isRegenerating ? (
                <>
                  <Loader2 className="h-3.5 w-3.5 animate-spin" /> Regenerating…
                </>
              ) : (
                "Confirm Regenerate"
              )}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </main>
  );
}