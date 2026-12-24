import React from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import RecordingPage from "@/app/recordings/[uploadId]/page";
import { workflowApi, type WorkflowResponse, type WorkflowStepResponse } from "@/lib/api";

vi.mock("next/navigation", () => ({
  useParams: () => ({ uploadId: "upload-123" }),
}));

vi.mock("next/link", () => ({
  default: ({ href, children, ...props }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

function makeStep(overrides: Partial<WorkflowStepResponse> & { step_id: string; step_number: number }): WorkflowStepResponse {
  return {
    action_title: `Step ${overrides.step_number}`,
    detailed_instructions: `Detailed instruction ${overrides.step_number}`,
    interface_location: "Main App",
    user_action: "Click button",
    expected_result: "Action completed visually",
    start_timestamp: overrides.step_number * 2,
    end_timestamp: overrides.step_number * 2 + 1,
    transcript_evidence: [`Transcript ${overrides.step_number}`],
    screenshot_evidence: [],
    confidence_assessment: 0.9,
    confidence_level: "0.9",
    review_required: false,
    user_approved: null,
    review_status: "pending",
    review_notes: null,
    evidence_type: "both",
    evidence_completeness: "complete",
    action_type: "corroborated",
    uncertainty_explanation: null,
    missing_evidence: [],
    contradictory_evidence: [],
    ...overrides,
  };
}

function makeWorkflow(steps: WorkflowStepResponse[], status: WorkflowResponse["overall_review_status"] = "pending_review"): WorkflowResponse {
  return {
    workflow_id: "wf-123",
    workflow_title: "Customer Onboarding Workflow",
    overview: "Workflow overview",
    application_context: "Web App",
    prerequisites: [],
    required_permissions: [],
    steps,
    estimated_completion: 1,
    overall_review_status: status,
    evidence_coverage: 0.8,
    created_at: "2026-12-05T10:00:00Z",
    updated_at: "2026-12-05T10:00:00Z",
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderRecordingPage() {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <RecordingPage />
    </QueryClientProvider>
  );
}

describe("Workflow bulk approval flow", () => {
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    window.localStorage.clear();
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  it("opens confirmation dialog with eligible and review-required counts and cancels cleanly", async () => {
    const user = userEvent.setup();
    const initialSteps = [
      makeStep({ step_id: "s1", step_number: 1, action_title: "Open workspace" }),
      makeStep({ step_id: "s2", step_number: 2, action_title: "Create project" }),
      makeStep({
        step_id: "s3",
        step_number: 3,
        action_title: "Uncertain verification",
        review_required: true,
        action_type: "uncertain",
        uncertainty_explanation: "No visual click detected",
        confidence_assessment: 0.55,
        confidence_level: "0.5",
      }),
    ];

    const calls: Array<{ url: string; method: string }> = [];
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      calls.push({ url, method });
      if (url.endsWith("/workflow")) {
        return jsonResponse(makeWorkflow(initialSteps));
      }
      if (url.endsWith("/results")) {
        return jsonResponse({ upload_id: "upload-123", status: "completed", original_filename: "demo.mp4" });
      }
      return jsonResponse({});
    }) as typeof fetch;

    renderRecordingPage();

    const approveAllBtn = await screen.findByRole("button", { name: "Approve all" });
    expect(approveAllBtn).toBeEnabled();

    await user.click(approveAllBtn);

    expect(screen.getByText("Confirm bulk step approval")).toBeInTheDocument();
    expect(
      screen.getByText((_, node) => node?.textContent === "2 eligible steps will be approved.")
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        (_, node) => node?.textContent === "1 step requires review and will be skipped."
      )
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => {
      expect(screen.queryByText("Confirm bulk step approval")).not.toBeInTheDocument();
    });

    expect(calls.some((c) => c.url.includes("approve-all"))).toBe(false);
  });

  it("shows loading state, prevents duplicate submissions, and refreshes workflow once on success", async () => {
    const user = userEvent.setup();
    const initialSteps = [
      makeStep({ step_id: "s1", step_number: 1, action_title: "Open workspace" }),
      makeStep({ step_id: "s2", step_number: 2, action_title: "Click Save" }),
      makeStep({
        step_id: "s3",
        step_number: 3,
        action_title: "Verify uncertain alert",
        review_required: true,
        action_type: "uncertain",
        uncertainty_explanation: "Missing screenshot match",
      }),
    ];
    const refreshedSteps = [
      makeStep({
        step_id: "s1",
        step_number: 1,
        action_title: "Open workspace",
        review_status: "approved",
        user_approved: true,
      }),
      makeStep({
        step_id: "s2",
        step_number: 2,
        action_title: "Click Save",
        review_status: "approved",
        user_approved: true,
      }),
      initialSteps[2]!,
    ];

    let workflowGetCount = 0;
    let bulkPutCount = 0;
    let singleApprovePutCount = 0;
    let resolveBulkRequest: ((resp: Response) => void) | undefined;

    globalThis.fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();

      if (method === "GET" && url.endsWith("/workflow")) {
        workflowGetCount += 1;
        return Promise.resolve(
          jsonResponse(
            workflowGetCount === 1 ? makeWorkflow(initialSteps) : makeWorkflow(refreshedSteps)
          )
        );
      }
      if (method === "GET" && url.endsWith("/results")) {
        return Promise.resolve(
          jsonResponse({ upload_id: "upload-123", status: "completed", original_filename: "demo.mp4" })
        );
      }
      if (method === "PUT" && url.endsWith("/workflow/approve-all")) {
        bulkPutCount += 1;
        return new Promise<Response>((resolve) => {
          resolveBulkRequest = resolve;
        });
      }
      if (method === "PUT" && url.endsWith("/approve")) {
        singleApprovePutCount += 1;
      }
      return Promise.resolve(jsonResponse({}));
    }) as typeof fetch;

    renderRecordingPage();

    const approveAllBtn = await screen.findByRole("button", { name: "Approve all" });
    await user.click(approveAllBtn);

    const confirmBtn = screen.getByRole("button", { name: "Confirm approve all" });
    await user.click(confirmBtn);

    // Loading state locks both the trigger & confirm buttons and prevents second PUT
    const loadingBtns = await screen.findAllByRole("button", { name: "Approving..." });
    expect(loadingBtns).toHaveLength(2);
    for (const btn of loadingBtns) {
      expect(btn).toBeDisabled();
      await user.click(btn);
    }
    expect(screen.getByRole("button", { name: "Cancel" })).toBeDisabled();
    expect(bulkPutCount).toBe(1);
    expect(singleApprovePutCount).toBe(0);

    // Complete bulk PUT request -> triggers exactly 1 workflow GET refresh
    resolveBulkRequest!(
      jsonResponse({
        workflow_id: "wf-123",
        overall_review_status: "pending_review",
        total_steps: 3,
        approved_count: 2,
        skipped_count: 1,
        requires_review_count: 1,
        already_approved_count: 0,
        approved_step_ids: ["s1", "s2"],
        approved_steps: [],
        skipped_steps: [
          {
            step_id: "s3",
            step_number: 3,
            action_title: "Verify uncertain alert",
            status: "pending",
            reason_code: "review_required",
            reason: "Step is explicitly flagged as requiring manual review",
          },
        ],
        message: "Approved 2 eligible step(s); 1 step(s) require manual review.",
      })
    );

    const banner = await screen.findByRole("status");
    expect(banner).toHaveTextContent(
      "Approved 2 eligible step(s); 1 step(s) require manual review."
    );

    await waitFor(() => {
      expect(workflowGetCount).toBe(2); // Initial load GET + 1 post-bulk refresh GET
      expect(screen.getByRole("button", { name: "Approve all" })).toBeDisabled();
    });

    // Individual step approval remains available for the skipped uncertain step
    expect(screen.getAllByRole("button", { name: "Approve" })).toHaveLength(1);
  });

  it("displays clear failure feedback and recovers when bulk approval fails", async () => {
    const user = userEvent.setup();
    const initialSteps = [makeStep({ step_id: "s1", step_number: 1, action_title: "Click Save" })];

    let workflowGetCount = 0;
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (method === "GET" && url.endsWith("/workflow")) {
        workflowGetCount += 1;
        return jsonResponse(makeWorkflow(initialSteps));
      }
      if (method === "GET" && url.endsWith("/results")) {
        return jsonResponse({ upload_id: "upload-123", status: "completed", original_filename: "demo.mp4" });
      }
      if (method === "PUT" && url.endsWith("/workflow/approve-all")) {
        return jsonResponse(
          { error: { code: "internal_error", message: "Database temporarily unavailable" } },
          500
        );
      }
      return jsonResponse({});
    }) as typeof fetch;

    renderRecordingPage();

    await user.click(await screen.findByRole("button", { name: "Approve all" }));
    await user.click(screen.getByRole("button", { name: "Confirm approve all" }));

    const alertBanner = await screen.findByRole("alert");
    expect(alertBanner).toHaveTextContent("Bulk Approval Failed");
    expect(alertBanner).toHaveTextContent("Database temporarily unavailable");

    // Failed submission did not trigger spurious GET refreshes and leaves Approve all retryable
    expect(workflowGetCount).toBe(1);
    expect(screen.getByRole("button", { name: "Approve all" })).toBeEnabled();
  });

  it("refreshes expired auth tokens via /auth/refresh and retries bulk approval once", async () => {
    window.localStorage.setItem("flowmind_access_token", "expired-token");
    window.localStorage.setItem("flowmind_refresh_token", "valid-refresh-token");

    const authHeadersSeen: Array<string | null> = [];
    let bulkCalls = 0;
    let refreshCalls = 0;

    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const headers = new Headers(init?.headers);
      if (url.endsWith("/api/v1/auth/refresh")) {
        refreshCalls += 1;
        return jsonResponse({
          access_token: "fresh-access-token",
          refresh_token: "fresh-refresh-token",
          token_type: "bearer",
          expires_in: 3600,
          user: {
            id: "u1",
            email: "u@example.com",
            username: "tester",
            role: "user",
            is_active: true,
            created_at: "2026-12-05T00:00:00Z",
          },
        });
      }
      if (url.endsWith("/workflow/approve-all")) {
        bulkCalls += 1;
        authHeadersSeen.push(headers.get("Authorization"));
        if (bulkCalls === 1) {
          return jsonResponse({ detail: "Token expired" }, 401);
        }
        return jsonResponse({
          workflow_id: "wf-123",
          overall_review_status: "fully_approved",
          total_steps: 2,
          approved_count: 2,
          skipped_count: 0,
          requires_review_count: 0,
          already_approved_count: 0,
          approved_step_ids: ["s1", "s2"],
          approved_steps: [],
          skipped_steps: [],
          message: "Approved 2 step(s). Workflow is now fully approved.",
        });
      }
      return jsonResponse({});
    }) as typeof fetch;

    const result = await workflowApi.approveAll("upload-123", { review_notes: "Auto retry check" });

    expect(refreshCalls).toBe(1);
    expect(bulkCalls).toBe(2);
    expect(authHeadersSeen).toEqual(["Bearer expired-token", "Bearer fresh-access-token"]);
    expect(result.overall_review_status).toBe("fully_approved");
    expect(window.localStorage.getItem("flowmind_access_token")).toBe("fresh-access-token");
  });

  it("retains individual step approval endpoint call for single steps", async () => {
    const user = userEvent.setup();
    const initialSteps = [
      makeStep({
        step_id: "manual-1",
        step_number: 1,
        action_title: "Review flagged click",
        review_required: true,
      }),
    ];

    let singleApproveCalled = 0;
    let approveAllCalled = 0;
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (method === "GET" && url.endsWith("/workflow")) {
        return jsonResponse(makeWorkflow(initialSteps));
      }
      if (method === "GET" && url.endsWith("/results")) {
        return jsonResponse({ upload_id: "upload-123", status: "completed", original_filename: "demo.mp4" });
      }
      if (method === "PUT" && url.endsWith("/workflow/manual-1/approve")) {
        singleApproveCalled += 1;
        return jsonResponse({
          ...initialSteps[0],
          review_status: "approved",
          user_approved: true,
        });
      }
      if (method === "PUT" && url.endsWith("/workflow/approve-all")) {
        approveAllCalled += 1;
      }
      return jsonResponse({});
    }) as typeof fetch;

    renderRecordingPage();

    const singleApproveBtn = await screen.findByRole("button", { name: "Approve" });
    await user.click(singleApproveBtn);

    await waitFor(() => {
      expect(singleApproveCalled).toBe(1);
    });
    expect(approveAllCalled).toBe(0);
  });
});
