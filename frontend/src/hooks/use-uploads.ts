"use client";

import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { uploadApi, workflowApi } from "@/lib/api";
import type { WorkflowResponse, WorkflowStepUpdate } from "@/lib/api";

// ============================================================================
// Query Keys
// ============================================================================

export const uploadKeys = {
  all: ["uploads"] as const,
  lists: () => [...uploadKeys.all, "list"] as const,
  list: (limit: number, offset: number) => [...uploadKeys.lists(), { limit, offset }] as const,
  details: () => [...uploadKeys.all, "detail"] as const,
  detail: (id: string) => [...uploadKeys.details(), id] as const,
  results: (id: string) => [...uploadKeys.details(), id, "results"] as const,
  workflow: (id: string) => [...uploadKeys.details(), id, "workflow"] as const,
};

// ============================================================================
// Upload Queries
// ============================================================================

export function useUploads(limit = 20, offset = 0) {
  return useQuery({
    queryKey: uploadKeys.list(limit, offset),
    queryFn: () => uploadApi.list(limit, offset),
    staleTime: 15 * 1000,
    refetchInterval: (query) => {
      const items = query.state.data?.items ?? [];
      const hasActive = items.some(
        (item) =>
          item.status === "uploaded" || item.status === "queued" || item.status === "processing"
      );
      return hasActive ? 4000 : false;
    },
  });
}

export function useUpload(uploadId: string) {
  return useQuery({
    queryKey: uploadKeys.detail(uploadId),
    queryFn: () => uploadApi.get(uploadId),
    enabled: !!uploadId,
    staleTime: 30 * 1000,
  });
}

export function useUploadResults(uploadId: string) {
  return useQuery({
    queryKey: uploadKeys.results(uploadId),
    queryFn: () => uploadApi.getResults(uploadId),
    enabled: !!uploadId,
    staleTime: 30 * 1000,
  });
}

export function useUploadWorkflow(uploadId?: string) {
  return useQuery({
    queryKey: uploadKeys.workflow(uploadId ?? ""),
    queryFn: () => workflowApi.get(uploadId!),
    enabled: !!uploadId,
    staleTime: 30 * 1000,
  });
}

// ============================================================================
// Upload Mutations
// ============================================================================

export function useCreateUpload() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (file: File) => uploadApi.create(file),
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: uploadKeys.lists() });
      queryClient.invalidateQueries({ queryKey: uploadKeys.detail(data.upload_id) });
    },
  });
}

export function useRetryUpload() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (uploadId: string) => uploadApi.retry(uploadId),
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: uploadKeys.detail(data.upload_id) });
      queryClient.invalidateQueries({ queryKey: uploadKeys.lists() });
    },
  });
}

// ============================================================================
// Workflow Mutations
// ============================================================================

export function useUpdateStep() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: ({
      uploadId,
      stepId,
      data,
    }: {
      uploadId: string;
      stepId: string;
      data: WorkflowStepUpdate;
    }) => workflowApi.updateStep(uploadId, stepId, data),
    onMutate: async ({ uploadId, stepId, data }) => {
      // Cancel outgoing refetches
      await queryClient.cancelQueries({ queryKey: uploadKeys.workflow(uploadId) });

      // Snapshot previous value
      const previousWorkflow = queryClient.getQueryData<WorkflowResponse>(uploadKeys.workflow(uploadId));

      // Optimistically update
      queryClient.setQueryData<WorkflowResponse>(uploadKeys.workflow(uploadId), (old) => {
        if (!old) return old;
        return {
          ...old,
          steps: old.steps.map((step) =>
            step.step_id === stepId ? { ...step, ...data } : step
          ),
        };
      });

      return { previousWorkflow };
    },
    onError: (err, { uploadId }, context) => {
      if (context?.previousWorkflow) {
        queryClient.setQueryData(uploadKeys.workflow(uploadId), context.previousWorkflow);
      }
    },
    onSettled: (data, error, { uploadId }) => {
      queryClient.invalidateQueries({ queryKey: uploadKeys.workflow(uploadId) });
      queryClient.invalidateQueries({ queryKey: ["upload-results", uploadId] });
    },
  });
}

export function useApproveStep() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: ({
      uploadId,
      stepId,
      approved,
      reviewNotes,
    }: {
      uploadId: string;
      stepId: string;
      approved: boolean;
      reviewNotes?: string;
    }) => workflowApi.approveStep(uploadId, stepId, approved, reviewNotes),
    onMutate: async ({ uploadId, stepId, approved, reviewNotes }) => {
      await queryClient.cancelQueries({ queryKey: uploadKeys.workflow(uploadId) });

      const previousWorkflow = queryClient.getQueryData<WorkflowResponse>(uploadKeys.workflow(uploadId));

      queryClient.setQueryData<WorkflowResponse>(uploadKeys.workflow(uploadId), (old) => {
        if (!old) return old;
        return {
          ...old,
          steps: old.steps.map((step) =>
            step.step_id === stepId
              ? {
                  ...step,
                  review_status: approved ? ("approved" as const) : ("rejected" as const),
                  user_approved: approved,
                  review_notes: reviewNotes ?? step.review_notes,
                  updated_at: new Date().toISOString(),
                }
              : step
          ),
        };
      });

      return { previousWorkflow };
    },
    onError: (err, { uploadId }, context) => {
      if (context?.previousWorkflow) {
        queryClient.setQueryData(uploadKeys.workflow(uploadId), context.previousWorkflow);
      }
    },
    onSettled: (data, error, { uploadId }) => {
      queryClient.invalidateQueries({ queryKey: uploadKeys.workflow(uploadId) });
      queryClient.invalidateQueries({ queryKey: ["upload-results", uploadId] });
    },
  });
}

export function useBulkApproveSteps() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: ({
      uploadId,
      reviewNotes,
    }: {
      uploadId: string;
      reviewNotes?: string;
    }) => workflowApi.approveAll(uploadId, reviewNotes ? { review_notes: reviewNotes } : {}),
    onMutate: async ({ uploadId }) => {
      await queryClient.cancelQueries({ queryKey: uploadKeys.workflow(uploadId) });
    },
    onSuccess: async (_data, { uploadId }) => {
      await queryClient.invalidateQueries({
        queryKey: uploadKeys.workflow(uploadId),
        exact: true,
      });
      await queryClient.invalidateQueries({
        queryKey: ["upload-results", uploadId],
        exact: true,
      });
    },
  });
}

export function useRegenerateDocumentation(uploadId: string) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (confirmOverwrite: boolean = true) =>
      uploadApi.regenerateDocumentation(uploadId, { confirm_overwrite: confirmOverwrite }),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["upload-results", uploadId] }),
        queryClient.invalidateQueries({ queryKey: uploadKeys.results(uploadId) }),
        queryClient.invalidateQueries({ queryKey: uploadKeys.detail(uploadId) }),
      ]);
    },
  });
}

// ============================================================================
// Export Utilities
// ============================================================================

export function useExportMarkdown(uploadId: string) {
  return useMutation({
    mutationFn: () => uploadApi.exportMarkdown(uploadId),
  });
}

export function useExportPdf(uploadId: string) {
  return useMutation({
    mutationFn: () => uploadApi.exportPdf(uploadId),
  });
}