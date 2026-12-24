/**
 * FlowMind Domain API Helpers
 *
 * Thin, typed wrappers around the consolidated HTTP transport in
 * `@/lib/api-client` and canonical domain types in `@/types/*`.
 */

import { API_PREFIX, API_URL, apiBlob, apiFetch, apiUpload } from "./api-client";
import {
  clearAuthSession,
  setAuthSession,
  type AuthUser,
  type TokenResponse,
} from "./auth";
import type {
  ResultsResponse,
  UploadCreateResponse,
  UploadListResponse,
  UploadRead,
  UploadStatus,
} from "@/types/upload";
import type {
  BulkApproveRequest,
  BulkApproveResponse,
  BulkApproveStepSummary,
  ConfidenceLevel,
  RegenerateDocumentationRequest,
  RegenerateDocumentationResponse,
  ReviewStatus,
  StepApproveRequest,
  WorkflowResponse,
  WorkflowStatus,
  WorkflowStepResponse,
  WorkflowStepUpdate,
} from "@/types/workflow";

// Re-export canonical types for backward compatibility with existing callers.
export type {
  BulkApproveRequest,
  BulkApproveResponse,
  BulkApproveStepSummary,
  ConfidenceLevel,
  RegenerateDocumentationRequest,
  RegenerateDocumentationResponse,
  ResultsResponse,
  ReviewStatus,
  StepApproveRequest,
  UploadCreateResponse,
  UploadListResponse,
  UploadRead,
  UploadStatus,
  WorkflowResponse,
  WorkflowStatus,
  WorkflowStepResponse,
  WorkflowStepUpdate,
};

function apiPath(endpoint: string): string {
  return `${API_PREFIX}${endpoint}`;
}

function buildFormData(file: File): FormData {
  const formData = new FormData();
  formData.append("file", file);
  return formData;
}

// ============================================================================
// Auth API
// ============================================================================

export const authApi = {
  register: async (email: string, username: string, password: string): Promise<TokenResponse> => {
    const session = await apiFetch<TokenResponse>(apiPath("/auth/register"), {
      method: "POST",
      body: JSON.stringify({ email, username, password }),
    });
    setAuthSession(session);
    return session;
  },

  login: async (usernameOrEmail: string, password: string): Promise<TokenResponse> => {
    const session = await apiFetch<TokenResponse>(apiPath("/auth/login"), {
      method: "POST",
      body: JSON.stringify({ username_or_email: usernameOrEmail, password }),
    });
    setAuthSession(session);
    return session;
  },

  logout: async (): Promise<void> => {
    try {
      await apiFetch(apiPath("/auth/logout"), { method: "POST" });
    } finally {
      clearAuthSession();
    }
  },

  me: async (): Promise<AuthUser> => {
    return apiFetch<AuthUser>(apiPath("/auth/me"));
  },
};

// ============================================================================
// Upload API
// ============================================================================

export const uploadApi = {
  create: async (file: File): Promise<UploadCreateResponse> => {
    return apiUpload<UploadCreateResponse>(apiPath("/uploads"), buildFormData(file));
  },

  list: async (limit = 20, offset = 0): Promise<UploadListResponse> => {
    return apiFetch<UploadListResponse>(apiPath(`/uploads?limit=${limit}&offset=${offset}`));
  },

  get: async (uploadId: string): Promise<UploadRead> => {
    return apiFetch<UploadRead>(apiPath(`/uploads/${uploadId}`));
  },

  retry: async (uploadId: string): Promise<UploadRead> => {
    return apiFetch<UploadRead>(apiPath(`/uploads/${uploadId}/retry`), { method: "POST" });
  },

  getResults: async (uploadId: string): Promise<ResultsResponse> => {
    return apiFetch<ResultsResponse>(apiPath(`/uploads/${uploadId}/results`));
  },

  regenerateDocumentation: async (
    uploadId: string,
    request?: RegenerateDocumentationRequest
  ): Promise<RegenerateDocumentationResponse> => {
    return apiFetch<RegenerateDocumentationResponse>(
      apiPath(`/uploads/${uploadId}/documentation/regenerate`),
      {
        method: "POST",
        body: JSON.stringify(request ?? { confirm_overwrite: true }),
      }
    );
  },

  getThumbnailUrl: (uploadId: string): string => {
    return `${API_URL}${API_PREFIX}/uploads/${uploadId}/thumbnail`;
  },

  getFrameUrl: (uploadId: string, frameIndex: number): string => {
    return `${API_URL}${API_PREFIX}/uploads/${uploadId}/frames/${frameIndex}`;
  },

  exportMarkdown: async (uploadId: string): Promise<Blob> => {
    return apiBlob(apiPath(`/uploads/${uploadId}/export/markdown`));
  },

  exportPdf: async (uploadId: string): Promise<Blob> => {
    return apiBlob(apiPath(`/uploads/${uploadId}/export/pdf`));
  },
};

// ============================================================================
// Workflow API
// ============================================================================

export const workflowApi = {
  get: async (uploadId: string): Promise<WorkflowResponse> => {
    return apiFetch<WorkflowResponse>(apiPath(`/uploads/${uploadId}/workflow`));
  },

  updateStep: async (
    uploadId: string,
    stepId: string,
    data: WorkflowStepUpdate
  ): Promise<WorkflowStepResponse> => {
    return apiFetch<WorkflowStepResponse>(apiPath(`/uploads/${uploadId}/workflow/${stepId}`), {
      method: "PUT",
      body: JSON.stringify(data),
    });
  },

  approveStep: async (
    uploadId: string,
    stepId: string,
    approved: boolean,
    reviewNotes?: string
  ): Promise<WorkflowStepResponse> => {
    return apiFetch<WorkflowStepResponse>(
      apiPath(`/uploads/${uploadId}/workflow/${stepId}/approve`),
      {
        method: "PUT",
        body: JSON.stringify({ approved, review_notes: reviewNotes }),
      }
    );
  },

  approveAll: async (
    uploadId: string,
    request?: BulkApproveRequest
  ): Promise<BulkApproveResponse> => {
    return apiFetch<BulkApproveResponse>(apiPath(`/uploads/${uploadId}/workflow/approve-all`), {
      method: "PUT",
      body: JSON.stringify(request ?? {}),
    });
  },
};

// ============================================================================
// Utility Functions
// ============================================================================

export function formatTimestamp(seconds: number): string {
  const mins = Math.floor(seconds / 60);
  const secs = Math.floor(seconds % 60);
  const ms = Math.floor((seconds % 1) * 1000);
  return `${mins}:${secs.toString().padStart(2, "0")}.${ms.toString().padStart(3, "0")}`;
}

export function formatDuration(seconds: number): string {
  const hours = Math.floor(seconds / 3600);
  const mins = Math.floor((seconds % 3600) / 60);
  const secs = Math.floor(seconds % 60);

  if (hours > 0) {
    return `${hours}h ${mins}m ${secs}s`;
  }
  if (mins > 0) {
    return `${mins}m ${secs}s`;
  }
  return `${secs}s`;
}

export function getStatusColor(status: UploadStatus): string {
  const colors: Record<UploadStatus, string> = {
    uploaded: "text-amber-400 bg-amber-400/10 border-amber-400/30",
    queued: "text-blue-400 bg-blue-400/10 border-blue-400/30",
    processing: "text-indigo-400 bg-indigo-400/10 border-indigo-400/30",
    completed: "text-emerald-400 bg-emerald-400/10 border-emerald-400/30",
    failed: "text-red-400 bg-red-400/10 border-red-400/30",
  };
  return colors[status] || "text-muted";
}

export function getStatusLabel(status: UploadStatus): string {
  const labels: Record<UploadStatus, string> = {
    uploaded: "Uploaded",
    queued: "Queued",
    processing: "Processing",
    completed: "Completed",
    failed: "Failed",
  };
  return labels[status] || status;
}

export function getReviewStatusColor(status: ReviewStatus): string {
  const colors: Record<ReviewStatus, string> = {
    pending: "text-amber-400 bg-amber-400/10 border-amber-400/30",
    reviewing: "text-blue-400 bg-blue-400/10 border-blue-400/30",
    approved: "text-emerald-400 bg-emerald-400/10 border-emerald-400/30",
    rejected: "text-red-400 bg-red-400/10 border-red-400/30",
    edited: "text-indigo-400 bg-indigo-400/10 border-indigo-400/30",
  };
  return colors[status] || "text-muted";
}

export function getReviewStatusLabel(status: ReviewStatus): string {
  const labels: Record<ReviewStatus, string> = {
    pending: "Pending Review",
    reviewing: "In Review",
    approved: "Approved",
    rejected: "Rejected",
    edited: "Edited",
  };
  return labels[status] || status;
}

export function getWorkflowStatusColor(status: WorkflowStatus): string {
  const colors: Record<WorkflowStatus, string> = {
    draft: "text-muted bg-white/5 border-white/15",
    pending_review: "text-amber-400 bg-amber-400/10 border-amber-400/30",
    partially_approved: "text-indigo-400 bg-indigo-400/10 border-indigo-400/30",
    fully_approved: "text-emerald-400 bg-emerald-400/10 border-emerald-400/30",
    archived: "text-muted bg-white/5 border-white/10",
  };
  return colors[status] || "text-muted";
}

export function getWorkflowStatusLabel(status: WorkflowStatus): string {
  const labels: Record<WorkflowStatus, string> = {
    draft: "Draft",
    pending_review: "Pending Review",
    partially_approved: "Partially Approved",
    fully_approved: "Fully Approved",
    archived: "Archived",
  };
  return labels[status] || status;
}

export function getConfidenceColor(level: ConfidenceLevel | string): string {
  const colors: Record<string, string> = {
    "0.9": "text-emerald-400 border-emerald-400/30 bg-emerald-400/10",
    "0.7": "text-emerald-400 border-emerald-400/30 bg-emerald-400/10",
    "0.5": "text-amber-400 border-amber-400/30 bg-amber-400/10",
    "0.3": "text-amber-400 border-amber-400/30 bg-amber-400/10",
    "0.1": "text-red-400 border-red-400/30 bg-red-400/10",
    VERY_HIGH: "text-emerald-400 border-emerald-400/30 bg-emerald-400/10",
    HIGH: "text-emerald-400 border-emerald-400/30 bg-emerald-400/10",
    MODERATE: "text-amber-400 border-amber-400/30 bg-amber-400/10",
    LOW: "text-amber-400 border-amber-400/30 bg-amber-400/10",
    VERY_LOW: "text-red-400 border-red-400/30 bg-red-400/10",
    very_high: "text-emerald-400 border-emerald-400/30 bg-emerald-400/10",
    high: "text-emerald-400 border-emerald-400/30 bg-emerald-400/10",
    moderate: "text-amber-400 border-amber-400/30 bg-amber-400/10",
    low: "text-amber-400 border-amber-400/30 bg-amber-400/10",
    very_low: "text-red-400 border-red-400/30 bg-red-400/10",
  };
  return colors[level] || "text-muted";
}

export function getConfidenceLabel(level: ConfidenceLevel | string): string {
  const labels: Record<string, string> = {
    "0.9": "Very High",
    "0.7": "High",
    "0.5": "Moderate",
    "0.3": "Low",
    "0.1": "Very Low",
    VERY_HIGH: "Very High",
    HIGH: "High",
    MODERATE: "Moderate",
    LOW: "Low",
    VERY_LOW: "Very Low",
    very_high: "Very High",
    high: "High",
    moderate: "Moderate",
    low: "Low",
    very_low: "Very Low",
  };
  return labels[level] || level;
}
