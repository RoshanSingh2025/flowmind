import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, API_URL, apiBlob, apiFetch } from "@/lib/api-client";
import {
  getConfidenceLabel,
  uploadApi,
  workflowApi,
} from "@/lib/api";
import { clearAuthSession, setAuthSession } from "@/lib/auth";

function mockSession(accessToken: string, refreshToken: string) {
  setAuthSession({
    access_token: accessToken,
    refresh_token: refreshToken,
    token_type: "bearer",
    expires_in: 1800,
    user: {
      id: "user-1",
      email: "user@example.com",
      username: "user1",
      role: "user",
      is_active: true,
      created_at: "2026-12-01T00:00:00Z",
    },
  });
}

describe("Consolidated API client", () => {
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    window.localStorage.clear();
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
    clearAuthSession();
    vi.restoreAllMocks();
  });

  it("parses the backend error envelope into ApiError", async () => {
    globalThis.fetch = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          error: {
            code: "unsupported_file_type",
            message: "Only MP4 files are supported.",
            request_id: "req-123",
            details: { ext: ".mov" },
          },
        }),
        { status: 422, headers: { "Content-Type": "application/json" } }
      )
    );

    await expect(apiFetch("/api/v1/uploads")).rejects.toMatchObject({
      name: "ApiError",
      status: 422,
      code: "unsupported_file_type",
      message: "Only MP4 files are supported.",
      requestId: "req-123",
      details: { ext: ".mov" },
    });
  });

  it("refreshes the access token once and retries apiFetch on 401", async () => {
    mockSession("expired-token", "valid-refresh");
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ error: { code: "unauthorized", message: "Expired", request_id: null } }), {
          status: 401,
        })
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            access_token: "new-access-token",
            refresh_token: "new-refresh-token",
            token_type: "bearer",
            expires_in: 1800,
            user: {
              id: "user-1",
              email: "user@example.com",
              username: "user1",
              role: "user",
              is_active: true,
              created_at: "2026-12-01T00:00:00Z",
            },
          }),
          { status: 200 }
        )
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ workflow_id: "wf-1" }), { status: 200 })
      );
    globalThis.fetch = fetchMock;

    const result = await workflowApi.get("upload-1");
    expect(result).toEqual({ workflow_id: "wf-1" });
    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(fetchMock.mock.calls[1]?.[0]).toBe(`${API_URL}/api/v1/auth/refresh`);
    expect(fetchMock.mock.calls[2]?.[0]).toBe(`${API_URL}/api/v1/uploads/upload-1/workflow`);
    const retryHeaders = fetchMock.mock.calls[2]?.[1]?.headers as Record<string, string>;
    expect(retryHeaders.Authorization).toBe("Bearer new-access-token");
  });

  it("returns undefined for 204 responses", async () => {
    globalThis.fetch = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));
    await expect(apiFetch("/api/v1/noop")).resolves.toBeUndefined();
  });

  it("propagates structured ApiError on export blob failures and refreshes on 401", async () => {
    mockSession("expired-token", "refresh-1");
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response(null, { status: 401 }))
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            access_token: "fresh-token",
            refresh_token: "refresh-2",
            token_type: "bearer",
            expires_in: 1800,
            user: {
              id: "user-1",
              email: "user@example.com",
              username: "user1",
              role: "user",
              is_active: true,
              created_at: "2026-12-01T00:00:00Z",
            },
          }),
          { status: 200 }
        )
      )
      .mockResolvedValueOnce(new Response("# Exported Doc", { status: 200, headers: { "Content-Type": "text/markdown" } }));
    globalThis.fetch = fetchMock;

    const blob = await uploadApi.exportMarkdown("upload-9");
    expect(blob.size).toBeGreaterThan(0);
    expect(blob.type).toContain("text/markdown");
    expect(await blob.text()).toBe("# Exported Doc");

    globalThis.fetch = vi.fn().mockImplementation(() =>
      Promise.resolve(
        new Response(
          JSON.stringify({
            error: {
              code: "not_found",
              message: "Upload upload-9 was not found",
              request_id: "r-9",
            },
          }),
          { status: 404 }
        )
      )
    );
    await expect(apiBlob("/api/v1/uploads/upload-9/export/pdf")).rejects.toBeInstanceOf(ApiError);
    await expect(uploadApi.exportPdf("upload-9")).rejects.toThrow("Upload upload-9 was not found");
  });

  it("routes regenerateDocumentation and confidence labels consistently", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          upload_id: "u1",
          workflow_id: "w1",
          documentation: "# Doc",
          sop: "# SOP",
          faq: "# FAQ",
          summary: "# Summary",
          regenerated_at: "2026-12-23T00:00:00Z",
          steps_used: 3,
          approved_steps_count: 2,
          uncertain_steps_count: 1,
        }),
        { status: 200 }
      )
    );
    globalThis.fetch = fetchMock;

    const res = await uploadApi.regenerateDocumentation("u1", { confirm_overwrite: true });
    expect(res.steps_used).toBe(3);
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_URL}/api/v1/uploads/u1/documentation/regenerate`,
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ confirm_overwrite: true }),
      })
    );

    expect(getConfidenceLabel("0.9")).toBe("Very High");
    expect(getConfidenceLabel("VERY_HIGH")).toBe("Very High");
    expect(getConfidenceLabel("moderate")).toBe("Moderate");
  });
});
