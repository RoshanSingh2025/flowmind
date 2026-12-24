import { useQuery } from "@tanstack/react-query";

import { apiFetch } from "@/lib/api-client";
import type { ProcessingJobRead, UploadRead } from "@/types/upload";

const POLL_INTERVAL_MS = 4000;

/** Statuses that mean "nothing further will change" — polling stops here. */
const TERMINAL_STATUSES = new Set<UploadRead["status"]>(["completed", "failed"]);
const TERMINAL_JOB_STATUSES = new Set<ProcessingJobRead["status"]>([
  "completed",
  "failed",
  "cancelled",
]);

/**
 * Polls `GET /api/v1/uploads/{uploadId}` for the real, current status of an
 * upload. Stops automatically once the upload reaches "completed" or "failed".
 */
export function useUploadStatus(uploadId: string | undefined) {
  return useQuery<UploadRead>({
    queryKey: ["upload-status", uploadId],
    queryFn: () => apiFetch<UploadRead>(`/api/v1/uploads/${uploadId}`),
    enabled: Boolean(uploadId),
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      if (status && TERMINAL_STATUSES.has(status)) return false;
      return POLL_INTERVAL_MS;
    },
    retry: 1,
  });
}

/**
 * Polls `GET /api/v1/uploads/{uploadId}/job` for durable stage and progress
 * details. Does not retry on 404 so pre-migration uploads remain clean.
 */
export function useUploadJob(uploadId: string | undefined) {
  return useQuery<ProcessingJobRead>({
    queryKey: ["upload-job", uploadId],
    queryFn: () => apiFetch<ProcessingJobRead>(`/api/v1/uploads/${uploadId}/job`),
    enabled: Boolean(uploadId),
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      if (status && TERMINAL_JOB_STATUSES.has(status)) return false;
      if (query.state.error) return false;
      return POLL_INTERVAL_MS;
    },
    retry: 0,
  });
}