"use client";

import { AlertTriangle, CheckCircle2, Loader2, Workflow } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";

import { useUploadJob, useUploadStatus } from "@/hooks/use-upload-status";
import { useRetryUpload } from "@/hooks/use-retry-upload";
import { AuthenticatedThumbnail } from "@/components/ui/authenticated-thumbnail";
import { Button } from "@/components/ui/button";
import { API_URL, ApiError } from "@/lib/api-client";
import { formatBytes } from "@/lib/utils";

const PIPELINE_STEPS = [
  { label: "Upload", active: false, built: true },
  { label: "Processing", active: true, built: true },
  { label: "Results", active: false, built: true },
  { label: "Dashboard", active: false, built: true },
];

function formatDuration(seconds: number): string {
  const mins = Math.floor(seconds / 60);
  const secs = Math.round(seconds % 60);
  return `${mins}:${secs.toString().padStart(2, "0")}`;
}

function StatBox({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-xl border border-teal/15 bg-white/[0.03] p-4 text-left">
      <p className="font-mono text-[10px] uppercase tracking-wider text-teal/70">{label}</p>
      <p className="mt-1 text-sm text-foreground">{value}</p>
    </div>
  );
}

export default function ProcessingPage() {
  const params = useParams<{ uploadId: string }>();
  const uploadId = params.uploadId;

  const { data, isLoading, isError, error } = useUploadStatus(uploadId);
  const { data: job } = useUploadJob(uploadId);
  const { mutate: retryUpload, isPending: isRetrying, error: retryError } = useRetryUpload(uploadId);

  const stageLabels: Record<string, string> = {
    queued: "Queued for worker",
    claiming: "Starting worker",
    keyframes: "Extracting keyframes",
    visual_analysis: "Analyzing UI visually",
    transcription: "Transcribing audio",
    reasoning: "Correlating audio & visual evidence",
    workflow: "Reconstructing workflow steps",
    documentation: "Generating documentation",
    persistence: "Saving results",
    completed: "Completed",
  };
  const stageLabel = job ? (stageLabels[job.current_stage] ?? job.current_stage) : null;

  const hasMetadata = data && (data.duration || data.width || data.codec);

  return (
    <main className="relative min-h-screen overflow-hidden overflow-x-hidden">
      <div className="grid-overlay bg-mesh-glow absolute inset-0 -z-10 [mask-image:radial-gradient(ellipse_60%_50%_at_50%_0%,black,transparent)]" />

      <header className="container flex items-center justify-between py-6">
        <Link href="/" className="flex items-center gap-2 font-display text-lg font-semibold">
          <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-gradient-to-br from-indigo to-teal text-background">
            <Workflow className="h-4.5 w-4.5" strokeWidth={2.5} />
          </span>
          FlowMind
        </Link>
        <div className="flex items-center gap-6">
          <Link href="/dashboard" className="text-sm text-muted transition-colors hover:text-foreground">
            Dashboard
          </Link>
          <Link href="/upload" className="text-sm text-muted transition-colors hover:text-foreground">
            Upload another
          </Link>
        </div>
      </header>

      <div className="container flex flex-col items-center pb-24 pt-12 text-center">
        <nav aria-label="Pipeline progress" className="mb-12">
          <div className="flex items-center gap-2 sm:hidden">
            <span className="font-mono text-[11px] uppercase tracking-wider text-teal">
              Step 2 of {PIPELINE_STEPS.length}
            </span>
            <span className="text-muted/30">·</span>
            <span className="font-mono text-[11px] uppercase tracking-wider text-muted/70">
              Processing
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
          Step 2
        </span>
        <h1 className="mt-4 max-w-xl text-balance font-display text-3xl font-semibold tracking-tight md:text-4xl">
          Processing your recording
        </h1>

        <div className="mt-12 w-full max-w-xl">
          {isLoading && (
            <div className="glass-panel flex flex-col items-center gap-4 rounded-2xl p-8">
              <Loader2 className="h-6 w-6 animate-spin text-indigo" />
              <p className="text-sm text-muted">Looking up this upload…</p>
            </div>
          )}

          {isError && (
            <div className="flex flex-col items-center gap-4 rounded-2xl border border-red-500/25 bg-red-500/[0.05] p-8">
              <AlertTriangle className="h-6 w-6 text-red-400" />
              <div>
                <p className="text-sm font-medium text-foreground">
                  {error instanceof ApiError && error.status === 401
                    ? "Sign in required"
                    : "Couldn\u0027t find this upload"}
                </p>
                <p className="mt-1 max-w-xs text-xs text-muted">
                  {error instanceof Error ? error.message : "It may not exist, or the id is invalid."}
                </p>
              </div>
              {error instanceof ApiError && error.status === 401 ? (
                <Link href="/login" className="text-sm text-indigo hover:underline">
                  Sign in to view this recording
                </Link>
              ) : (
                <Link href="/upload" className="text-sm text-indigo hover:underline">
                  Start a new upload
                </Link>
              )}
            </div>
          )}

          {data && (
            <div className="hud-panel relative flex flex-col items-center gap-6 overflow-hidden p-8 text-center">
              {data.status === "processing" && (
                <div
                  aria-hidden="true"
                  className="hud-scanline pointer-events-none absolute inset-0 -z-10 animate-hud-scan opacity-[0.1]"
                />
              )}
              {data.thumbnail_path ? (
                <div className="relative h-32 w-full max-w-xs">
                  <AuthenticatedThumbnail
                    src={`${API_URL}/api/v1/uploads/${uploadId}/thumbnail`}
                    alt={data.original_filename}
                    className="h-full w-full rounded-xl border border-border/15 object-cover"
                  />
                  <div className="absolute -bottom-2 -right-2 flex h-8 w-8 items-center justify-center rounded-full border border-border/20 bg-background shadow-lg">
                    {data.status === "completed" ? (
                      <CheckCircle2 className="h-4 w-4 text-teal" />
                    ) : data.status === "failed" ? (
                      <AlertTriangle className="h-4 w-4 text-red-400" />
                    ) : (
                      <Loader2 className="h-4 w-4 animate-spin text-indigo" />
                    )}
                  </div>
                </div>
              ) : (
                <div className="flex h-14 w-14 items-center justify-center rounded-2xl border border-indigo/25 bg-indigo/[0.08]">
                  {data.status === "completed" ? (
                    <CheckCircle2 className="h-6 w-6 text-teal" />
                  ) : data.status === "failed" ? (
                    <AlertTriangle className="h-6 w-6 text-red-400" />
                  ) : (
                    <Loader2 className="h-6 w-6 animate-spin text-indigo" />
                  )}
                </div>
              )}

              <div>
                <p className="max-w-xs truncate text-sm font-medium text-foreground">
                  {data.original_filename}
                </p>
                <p className="mt-1 font-mono text-[11px] uppercase tracking-wider text-muted/60">
                  status: {data.status}
                </p>
              </div>

              {data.status === "uploaded" && (
                <p className="max-w-sm text-xs text-muted/70">
                  Stored and validated. Queued for processing — this will move to
                  &ldquo;processing&rdquo; shortly.
                </p>
              )}

              {data.status === "processing" && (
                <p className="max-w-sm text-xs text-muted/70">
                  Extracting audio, transcribing, and generating documentation now. This can take
                  a minute or two depending on recording length.
                </p>
              )}

              {job && (
                <div className="w-full rounded-xl border border-border/15 bg-white/[0.02] p-4 text-left">
                  <div className="flex items-center justify-between gap-2 text-xs">
                    <span className="font-mono uppercase tracking-wider text-teal/80">
                      {stageLabel}
                    </span>
                    <span className="font-mono text-muted">
                      {job.progress_percent}% · attempt {job.attempt_count}/{job.max_attempts}
                    </span>
                  </div>
                  <div
                    className="mt-2 h-2 w-full overflow-hidden rounded-full bg-white/10"
                    role="progressbar"
                    aria-valuenow={job.progress_percent}
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-label="Processing progress"
                  >
                    <div
                      className="h-full rounded-full bg-gradient-to-r from-indigo to-teal transition-all duration-300"
                      style={{ width: `${Math.max(0, Math.min(100, job.progress_percent))}%` }}
                    />
                  </div>
                  {job.status === "failed" && job.last_error && (
                    <p className="mt-2 text-xs text-red-400">Last job error: {job.last_error}</p>
                  )}
                  <ol className="mt-3 grid grid-cols-2 sm:grid-cols-4 gap-1.5 text-[10px] font-mono">
                    {[
                      { key: "keyframes", label: "Keyframes", minPct: 15 },
                      { key: "visual_analysis", label: "Visual AI", minPct: 35 },
                      { key: "transcription", label: "Whisper", minPct: 55 },
                      { key: "reasoning", label: "Reasoning", minPct: 70 },
                      { key: "workflow", label: "Workflow", minPct: 80 },
                      { key: "documentation", label: "Docs AI", minPct: 90 },
                      { key: "persistence", label: "Persist", minPct: 95 },
                      { key: "completed", label: "Done", minPct: 100 },
                    ].map((s) => {
                      const reached = job.progress_percent >= s.minPct;
                      const isCurrent = job.current_stage === s.key && job.status !== "completed";
                      return (
                        <li
                          key={s.key}
                          className={`rounded-md border px-2 py-1 text-center ${
                            reached
                              ? "border-teal/40 bg-teal/10 text-teal"
                              : isCurrent
                                ? "border-indigo/40 bg-indigo/15 text-indigo-300"
                                : "border-white/10 bg-white/[0.02] text-muted/60"
                          }`}
                        >
                          {s.label}
                        </li>
                      );
                    })}
                  </ol>
                </div>
              )}

              {data.status === "completed" && (
                <>
                  <p className="max-w-sm text-xs text-muted/70">
                    Workflow steps, evidence references, documentation, SOP, FAQ, and summary are
                    ready for review and export.
                  </p>
                  <div className="flex flex-wrap items-center justify-center gap-3">
                    <Link
                      href={`/recordings/${uploadId}`}
                      className="rounded-lg bg-gradient-to-r from-indigo to-teal px-4 py-2 text-sm font-medium text-background"
                    >
                      Review &amp; approve steps
                    </Link>
                    <Link
                      href={`/results/${uploadId}`}
                      className="rounded-lg border border-border/30 bg-white/5 px-4 py-2 text-sm font-medium text-foreground hover:bg-white/10"
                    >
                      View docs &amp; evidence
                    </Link>
                  </div>
                </>
              )}

              {data.status === "failed" && (
                <>
                  <p className="max-w-sm text-xs text-red-400">
                    {data.processing_error ?? "Processing failed for an unknown reason."}
                  </p>
                  <Button
                    variant="clay"
                    size="sm"
                    onClick={() => retryUpload()}
                    disabled={isRetrying}
                  >
                    {isRetrying ? (
                      <>
                        <Loader2 className="h-3.5 w-3.5 animate-spin" /> Retrying…
                      </>
                    ) : (
                      "Retry processing"
                    )}
                  </Button>
                  {retryError && (
                    <p className="text-xs text-red-400">
                      Couldn&apos;t retry: {retryError.message}
                    </p>
                  )}
                </>
              )}

              {hasMetadata && (
                <div className="grid w-full grid-cols-2 gap-3 sm:grid-cols-3">
                  {typeof data.duration === "number" && (
                    <StatBox label="Duration" value={formatDuration(data.duration)} />
                  )}
                  {typeof data.width === "number" && typeof data.height === "number" && (
                    <StatBox label="Resolution" value={`${data.width}×${data.height}`} />
                  )}
                  {typeof data.fps === "number" && (
                    <StatBox label="Frame rate" value={`${Math.round(data.fps)} fps`} />
                  )}
                  {data.codec && <StatBox label="Codec" value={data.codec} />}
                  <StatBox label="File size" value={formatBytes(data.file_size)} />
                  <StatBox label="Uploaded" value={new Date(data.created_at).toLocaleString()} />
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </main>
  );
}