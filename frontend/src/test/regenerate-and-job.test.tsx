import React from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import ProcessingPage from "@/app/processing/[uploadId]/page";
import ResultsPage from "@/app/results/[uploadId]/page";
import { ToastProvider } from "@/components/ui/toast";
import { uploadApi } from "@/lib/api";
import * as apiClient from "@/lib/api-client";

vi.mock("next/navigation", () => ({
  useParams: () => ({ uploadId: "upload-m2" }),
}));

vi.mock("next/link", () => ({
  default: ({ href, children, ...props }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

function wrap(ui: React.ReactElement) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <ToastProvider>{ui}</ToastProvider>
    </QueryClientProvider>
  );
}

describe("Regenerate Documentation and Processing Job UI", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("requires confirmation before regenerating docs and handles cancel, success, and failure", async () => {
    const user = userEvent.setup();
    vi.spyOn(apiClient, "apiFetch").mockResolvedValue({
      upload_id: "upload-m2",
      status: "completed",
      original_filename: "demo.mp4",
      thumbnail_path: null,
      transcript: "Open settings and save.",
      documentation: "# Original Docs",
      sop: "1. Original SOP",
      faq: "- Original FAQ",
      summary: "Original summary.",
      error: null,
      workflow_id: "wf-m2",
      overall_review_status: "partially_approved",
      workflow_steps: [
        {
          step_id: "step_001",
          step_number: 1,
          action_title: "Open Settings",
          detailed_instructions: "Click the gear icon.",
          interface_location: "Top bar",
          user_action: "Click gear icon",
          expected_result: "Settings opens",
          start_timestamp: 1,
          end_timestamp: 3,
          transcript_evidence: ["Open settings"],
          screenshot_evidence: ["frame_000001"],
          confidence_assessment: 0.92,
          confidence_level: "0.9",
          review_required: false,
          user_approved: true,
          review_status: "approved",
          review_notes: "Verified",
          evidence_type: "both",
          evidence_completeness: "complete",
          action_type: "corroborated",
          uncertainty_explanation: null,
          missing_evidence: [],
          contradictory_evidence: [],
        },
      ],
      transcription_segments: [],
      frames: [],
    });

    const regenSpy = vi
      .spyOn(uploadApi, "regenerateDocumentation")
      .mockRejectedValueOnce(new Error("Gemini temporarily unavailable"))
      .mockResolvedValueOnce({
        upload_id: "upload-m2",
        workflow_id: "wf-m2",
        documentation: "# Regenerated Docs",
        sop: "1. Regenerated SOP",
        faq: "- Regenerated FAQ",
        summary: "Regenerated summary.",
        regenerated_at: "2026-12-23T12:00:00Z",
        steps_used: 1,
        approved_steps_count: 1,
        uncertain_steps_count: 0,
      });

    wrap(<ResultsPage />);

    const regenBtn = await screen.findByRole("button", { name: /Regenerate Docs/i });
    await user.click(regenBtn);
    expect(screen.getByText(/Regenerate Documentation\?/i)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Cancel/i }));
    expect(regenSpy).not.toHaveBeenCalled();

    // First confirmed attempt fails — dialog stays open & error toast appears
    await user.click(regenBtn);
    await user.click(screen.getByRole("button", { name: /Confirm Regenerate/i }));
    await waitFor(() => expect(regenSpy).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/Regeneration Failed/i)).toBeInTheDocument();

    // Retry succeeds — dialog closes & success toast appears
    await user.click(screen.getByRole("button", { name: /Confirm Regenerate/i }));
    await waitFor(() => expect(regenSpy).toHaveBeenCalledTimes(2));
    expect(await screen.findByText(/Documentation Regenerated/i)).toBeInTheDocument();
  });

  it("displays live durable processing job stage and progress bar", async () => {
    vi.spyOn(apiClient, "apiFetch").mockImplementation(async (path: string) => {
      if (path.endsWith("/job")) {
        return {
          job_id: "job-1",
          upload_id: "upload-m2",
          status: "processing",
          current_stage: "transcription",
          progress_percent: 55,
          attempt_count: 1,
          max_attempts: 3,
          last_error: null,
          worker_id: "in-process",
          started_at: "2026-12-23T12:00:00Z",
          completed_at: null,
          created_at: "2026-12-23T12:00:00Z",
          updated_at: "2026-12-23T12:00:10Z",
        };
      }
      return {
        upload_id: "upload-m2",
        original_filename: "demo.mp4",
        stored_filename: "upload-m2.mp4",
        mime_type: "video/mp4",
        file_size: 2048,
        checksum: "abc",
        status: "processing",
        created_at: "2026-12-23T12:00:00Z",
        duration: 12,
        width: 1280,
        height: 720,
        fps: 30,
        codec: "h264",
        bitrate: 1000,
        container_format: "mp4",
        thumbnail_path: null,
        transcript: null,
        documentation_markdown: null,
        sop_markdown: null,
        faq_markdown: null,
        summary_markdown: null,
        processing_error: null,
      };
    });

    wrap(<ProcessingPage />);

    expect(await screen.findByText(/Transcribing audio/i)).toBeInTheDocument();
    expect(screen.getByText(/55% · attempt 1\/3/i)).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: /Processing progress/i })).toHaveAttribute(
      "aria-valuenow",
      "55"
    );
  });
});
