"use client";

import { useState } from "react";
import { FileVideo, Search, Filter, Workflow, CheckCircle2, Clock3, AlertTriangle } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { AuthNavAction } from "@/components/auth/AuthNavAction";
import { useUploads, useRetryUpload } from "@/hooks/use-uploads";
import { getUploadErrorMessage, useUploadVideo } from "@/hooks/use-upload-video";
import { AuthenticatedThumbnail } from "@/components/ui/authenticated-thumbnail";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Progress } from "@/components/ui/progress";
import { Input } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";
import { formatBytes } from "@/lib/utils";
import {
  formatDuration as fmtDur,
  getStatusColor,
  getStatusLabel,
  uploadApi,
  type UploadRead,
} from "@/lib/api";

export default function Dashboard() {
  const router = useRouter();
  const [limit] = useState(20);
  const [offset, setOffset] = useState(0);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [retryingId, setRetryingId] = useState<string | null>(null);

  const { data: uploadsData, isLoading, isError, error, refetch } = useUploads(limit, offset);
  const { uploadAsync, progress, isUploading, reset: resetUpload } = useUploadVideo();
  const retryUpload = useRetryUpload();
  const { toast } = useToast();

  const uploadProgress = progress?.percent ?? 0;

  const handleFileUpload = async (file: File) => {
    try {
      const created = await uploadAsync(file);
      toast({
        title: "Upload Complete",
        description: `${file.name} queued for processing.`,
        variant: "success",
      });
      resetUpload();
      refetch();
      router.push(`/processing/${created.upload_id}`);
    } catch (err) {
      resetUpload();
      toast({
        title: "Upload Failed",
        description: getUploadErrorMessage(err),
        variant: "destructive",
      });
    }
  };

  const handleFileSelect = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (file) handleFileUpload(file);
  };

  const handleRetry = async (uploadId: string) => {
    setRetryingId(uploadId);
    try {
      await retryUpload.mutateAsync(uploadId);
      toast({
        title: "Retry Queued",
        description: "Processing has restarted for this recording.",
        variant: "success",
      });
      refetch();
    } catch (err) {
      toast({
        title: "Retry Failed",
        description: err instanceof Error ? err.message : "Could not retry processing.",
        variant: "destructive",
      });
    } finally {
      setRetryingId(null);
    }
  };

  const total = uploadsData?.total ?? 0;
  const items = uploadsData?.items ?? [];
  const completedCount = items.filter((item) => item.status === "completed").length;
  const inProgressCount = items.filter(
    (item) =>
      item.status === "uploaded" || item.status === "queued" || item.status === "processing"
  ).length;
  const failedCount = items.filter((item) => item.status === "failed").length;

  const filteredItems = items.filter((item) => {
    const matchesSearch = item.original_filename.toLowerCase().includes(search.toLowerCase());
    const matchesStatus = statusFilter === "all" || item.status === statusFilter;
    return matchesSearch && matchesStatus;
  });

  const hasNextPage = offset + limit < total;

  return (
    <main className="relative min-h-screen overflow-x-hidden">
      <div className="grid-overlay bg-mesh-glow absolute inset-0 -z-10 [mask-image:radial-gradient(ellipse_60%_50%_at_50%_0%,black,transparent)]" />

      <header className="container flex flex-wrap items-center justify-between gap-3 py-5 sm:py-6">
        <Link href="/" className="flex items-center gap-2 font-display text-lg font-semibold">
          <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-gradient-to-br from-indigo to-teal text-background">
            <Workflow className="h-4.5 w-4.5" strokeWidth={2.5} />
          </span>
          FlowMind
        </Link>
        <nav aria-label="Primary navigation" className="flex flex-wrap items-center gap-3 sm:gap-5">
          <Link href="/dashboard" className="text-sm font-medium text-foreground">
            Dashboard
          </Link>
          <Link href="/upload" className="text-sm text-muted transition-colors hover:text-foreground">
            Upload
          </Link>
          <AuthNavAction />
        </nav>
      </header>

      <div className="container flex flex-col pb-16 pt-2">
        {/* Workspace Header */}
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 mb-6">
          <div>
            <span className="font-mono text-[11px] uppercase tracking-[0.2em] text-indigo/70">
              Workspace
            </span>
            <h1 className="mt-1 text-3xl font-display font-semibold tracking-tight text-foreground">
              Recordings
            </h1>
            <p className="text-sm text-muted mt-1">
              {total} recording{total !== 1 ? "s" : ""} ·{" "}
              <span className="font-medium text-foreground/90">{filteredItems.length} visible</span>
            </p>
          </div>
          <div className="flex items-center gap-3">
            <label className="relative">
              <input
                type="file"
                accept="video/mp4"
                onChange={handleFileSelect}
                className="sr-only"
                id="file-upload"
              />
              <Button
                className="clay-action"
                onClick={() => document.getElementById("file-upload")?.click()}
              >
                <FileVideo className="h-4 w-4 mr-2" />
                Upload Recording
              </Button>
            </label>
          </div>
        </div>

        {/* Summary Stats */}
        {!isError && !isLoading && (
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 mb-6">
            <div className="glass-panel rounded-xl p-4 flex items-center justify-between">
              <div>
                <p className="font-mono text-[10px] uppercase tracking-wider text-muted">Total</p>
                <p className="mt-1 text-2xl font-display font-semibold text-foreground">{total}</p>
              </div>
              <FileVideo className="h-5 w-5 text-indigo/70" />
            </div>
            <div className="glass-panel rounded-xl p-4 flex items-center justify-between">
              <div>
                <p className="font-mono text-[10px] uppercase tracking-wider text-muted">
                  Completed
                </p>
                <p className="mt-1 text-2xl font-display font-semibold text-emerald-400">
                  {completedCount}
                </p>
              </div>
              <CheckCircle2 className="h-5 w-5 text-emerald-400/70" />
            </div>
            <div className="glass-panel rounded-xl p-4 flex items-center justify-between">
              <div>
                <p className="font-mono text-[10px] uppercase tracking-wider text-muted">
                  In Progress
                </p>
                <p className="mt-1 text-2xl font-display font-semibold text-indigo-300">
                  {inProgressCount}
                </p>
              </div>
              <Clock3 className="h-5 w-5 text-indigo-300/70" />
            </div>
            <div className="glass-panel rounded-xl p-4 flex items-center justify-between">
              <div>
                <p className="font-mono text-[10px] uppercase tracking-wider text-muted">
                  Needs Attention
                </p>
                <p className="mt-1 text-2xl font-display font-semibold text-amber-400">
                  {failedCount}
                </p>
              </div>
              <AlertTriangle className="h-5 w-5 text-amber-400/70" />
            </div>
          </div>
        )}

      {/* Upload Progress */}
      {(isUploading || uploadProgress > 0) && (
        <div className="mb-6 p-4 glass-panel rounded-xl border border-indigo-500/30">
          <div className="flex items-center justify-between mb-2">
            <span className="text-sm font-medium text-foreground">Uploading...</span>
            <span className="text-sm text-muted">{Math.round(uploadProgress)}%</span>
          </div>
          <Progress value={uploadProgress} className="h-2" />
        </div>
      )}

      {/* Search & Filter */}
      <div className="flex flex-col sm:flex-row gap-3 mb-6">
        <div className="relative flex-1">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted" />
          <Input
            placeholder="Search recordings..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="pl-10"
          />
        </div>
        <div className="flex items-center gap-2">
          <Filter className="h-4 w-4 text-muted" />
          <select
            aria-label="Filter recordings by status"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="h-10 px-4 py-2 rounded-xl border border-white/10 bg-white/5 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-indigo-500/50 focus:border-indigo-500/50"
          >
            <option value="all">All Statuses</option>
            <option value="uploaded">Uploaded</option>
            <option value="queued">Queued</option>
            <option value="processing">Processing</option>
            <option value="completed">Completed</option>
            <option value="failed">Failed</option>
          </select>
        </div>
      </div>

      {/* Recordings Grid */}
      {isError ? (
        <div className="glass-panel rounded-2xl p-12 text-center">
          <h3 className="text-lg font-semibold text-foreground mb-2">
            Authentication required or API unavailable
          </h3>
          <p className="text-muted mb-6 text-sm">
            {error instanceof Error ? error.message : "Could not load recordings."}
          </p>
          <Button asChild>
            <Link href="/login">Sign in</Link>
          </Button>
        </div>
      ) : isLoading ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {[...Array(6)].map((_, i) => (
            <Card key={i} className="animate-pulse">
              <div className="h-32 bg-white/5 rounded-xl mb-4" />
              <div className="h-4 bg-white/5 rounded w-3/4 mb-2" />
              <div className="h-3 bg-white/5 rounded w-1/2" />
            </Card>
          ))}
        </div>
      ) : filteredItems.length === 0 ? (
        <div className="glass-panel rounded-2xl p-12 text-center">
          <FileVideo className="h-12 w-12 mx-auto text-muted mb-4" />
          <h3 className="text-lg font-semibold text-foreground mb-2">
            {search || statusFilter !== "all" ? "No recordings match" : "No recordings yet"}
          </h3>
          <p className="text-muted mb-6">
            {search || statusFilter !== "all"
              ? "Try adjusting your search or filters"
              : "Upload your first screen recording to get started"}
          </p>
          {!search && statusFilter === "all" && (
            <label className="relative">
              <input
                type="file"
                accept="video/mp4"
                onChange={handleFileSelect}
                className="sr-only"
                id="file-upload-empty"
              />
              <Button onClick={() => document.getElementById("file-upload-empty")?.click()}>
                <FileVideo className="h-4 w-4 mr-2" />
                Upload Recording
              </Button>
            </label>
          )}
        </div>
      ) : (
        <>
          <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-3 mb-6">
            {filteredItems.map((upload) => (
              <RecordingCard
                key={upload.upload_id}
                upload={upload}
                isRetrying={retryingId === upload.upload_id}
                onRetry={() => handleRetry(upload.upload_id)}
              />
            ))}
          </div>

          {(total > limit || offset > 0) && (
            <div className="flex items-center justify-center gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={() => setOffset(Math.max(0, offset - limit))}
                disabled={offset === 0}
              >
                Previous
              </Button>
              <span className="text-sm text-muted">
                Page {Math.floor(offset / limit) + 1} of {Math.ceil(total / limit)}
              </span>
              <Button
                variant="outline"
                size="sm"
                onClick={() => setOffset(offset + limit)}
                disabled={!hasNextPage}
              >
                Next
              </Button>
            </div>
          )}
        </>
      )}
      </div>
    </main>
  );
}

function RecordingCard({
  upload,
  isRetrying,
  onRetry,
}: {
  upload: UploadRead;
  isRetrying: boolean;
  onRetry: () => void;
}) {
  const statusColor = getStatusColor(upload.status);
  const statusLabel = getStatusLabel(upload.status);

  const formatDate = (dateStr: string) => {
    return new Date(dateStr).toLocaleDateString("en-US", {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  };

  const isProcessing =
    upload.status === "processing" || upload.status === "queued" || upload.status === "uploaded";
  const isCompleted = upload.status === "completed";
  const isFailed = upload.status === "failed";
  const primaryHref = isCompleted
    ? `/recordings/${upload.upload_id}`
    : `/processing/${upload.upload_id}`;

  return (
    <Card className="flex flex-col h-full group min-w-0 overflow-hidden">
      <div className="relative aspect-video overflow-hidden rounded-xl bg-white/5 mb-4">
        {upload.thumbnail_path && (
          <AuthenticatedThumbnail
            src={uploadApi.getThumbnailUrl(upload.upload_id)}
            alt={upload.original_filename}
            className="w-full h-full object-cover transition-opacity duration-300"
            fallback={
              <div className="w-full h-full flex items-center justify-center">
                <span className="text-4xl">📹</span>
              </div>
            }
          />
        )}
        {!upload.thumbnail_path && (
          <div className="w-full h-full flex items-center justify-center">
            <span className="text-4xl">📹</span>
          </div>
        )}
        {isProcessing && (
          <div className="absolute inset-0 bg-black/50 flex items-center justify-center">
            <div className="text-center">
              <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-indigo-400 mx-auto mb-2" />
              <p className="text-sm text-white/80">Processing...</p>
            </div>
          </div>
        )}
        {isFailed && (
          <div className="absolute inset-0 bg-black/50 flex items-center justify-center">
            <div className="text-center">
              <span className="text-2xl">⚠️</span>
              <p className="text-sm text-white/80 mt-1">Processing failed</p>
            </div>
          </div>
        )}
      </div>

      <div className="flex-1 flex flex-col min-w-0">
        <div className="flex items-start justify-between gap-2 mb-2 min-w-0">
          <h3 className="font-semibold text-foreground truncate flex-1 min-w-0">{upload.original_filename}</h3>
          <Badge className={`${statusColor} shrink-0`}>{statusLabel}</Badge>
        </div>

        <div className="flex items-center gap-4 text-xs text-muted mb-3">
          <span>{formatBytes(upload.file_size)}</span>
          {upload.duration && <span>{fmtDur(upload.duration)}</span>}
          {upload.width && upload.height && (
            <span>
              {upload.width}×{upload.height}
            </span>
          )}
        </div>

        <p className="text-sm text-muted mb-4 line-clamp-2">{formatDate(upload.created_at)}</p>

        <div className="mt-auto flex flex-wrap gap-2">
          <Button asChild variant="outline" size="sm" className="flex-1 text-center">
            <Link href={primaryHref}>
              {isCompleted ? "Review Workflow" : "View Status"}
            </Link>
          </Button>
          {isCompleted && (
            <Button asChild variant="ghost" size="sm">
              <Link href={`/results/${upload.upload_id}`}>Results</Link>
            </Button>
          )}
          {isFailed && (
            <Button variant="outline" size="sm" onClick={onRetry} disabled={isRetrying}>
              {isRetrying ? "Retrying…" : "Retry"}
            </Button>
          )}
        </div>
      </div>
    </Card>
  );
}
