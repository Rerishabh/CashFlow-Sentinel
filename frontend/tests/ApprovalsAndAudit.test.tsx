import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../src/context/AuthContext";
import { ApprovalsPage } from "../src/pages/ApprovalsPage";
import { AuditTrailPage } from "../src/pages/AuditTrailPage";

function mockAuthFetch(role: "FINANCE_APPROVER" | "SUPPORT_AGENT", extra?: { approveConflict?: boolean }) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = typeof input === "string" ? input : input.toString();

    if (url.includes("/api/v1/auth/me")) {
      return new Response(
        JSON.stringify({
          user_id: "USR-TEST",
          full_name: "Test User",
          email: "test@apex.example.in",
          role,
          is_active: true,
          created_at: "2026-12-13T10:00:00Z",
          updated_at: "2026-12-13T10:00:00Z",
          permissions:
            role === "FINANCE_APPROVER"
              ? ["read:decisions", "read:approvals", "read:audit_events", "approve:decisions", "reject:decisions"]
              : ["read:decisions", "read:approvals"],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }

    if (url.includes("/api/v1/decisions/") && url.endsWith("/approve") && init?.method === "POST") {
      if (extra?.approveConflict) {
        return new Response(
          JSON.stringify({
            error: {
              code: "duplicate_approval_blocked",
              message: "Decision already has an active approval.",
            },
          }),
          { status: 409, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response(
        JSON.stringify({
          approval_reference: "APR-TEST-001",
          decision_id: "DEC-1",
          investigation_id: "INVST-1",
          reviewer_role: "FINANCE_APPROVER",
          reviewer_email: "test@apex.example.in",
          outcome: "approved",
          reason: null,
          approved_amount_paise: 8450000,
          currency: "INR",
          recommendation_version: 1,
          snapshot_digest: "a".repeat(64),
          status: "active",
          is_valid: true,
          validity_reasons: [],
          is_stale: false,
          decision_status: "approved",
          created_at: "2026-12-13T15:00:00Z",
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }

    if (url.includes("/api/v1/decisions")) {
      return new Response(
        JSON.stringify({
          items: [
            {
              decision_id: "DEC-1",
              investigation_id: "INVST-1",
              recommended_action: "refund_review",
              explanation: {
                what_detected: "Overpayment detected",
                supporting_records: ["INV-1"],
                why_recommended: "Excess settled",
                missing_information: "None",
                finance_verification_checklist: ["Check bank UTR"],
              },
              supporting_detection_ids: ["DET-1"],
              supporting_evidence: ["EVD-1"],
              estimated_amount_paise: 8450000,
              currency: "INR",
              confidence: "high",
              risk_level: "high",
              decision_status: "pending_finance_review",
              recommendation_version: 1,
              snapshot_digest: "a".repeat(64),
              created_at: "2026-12-13T14:00:00Z",
              updated_at: "2026-12-13T14:00:00Z",
            },
          ],
          total: 1,
          page: 1,
          page_size: 100,
          total_pages: 1,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }

    if (url.includes("/api/v1/investigations")) {
      return new Response(
        JSON.stringify({
          items: [
            {
              investigation_id: "INVST-1",
              case_reference: "CASE-1",
              customer_reference: "CUST-1",
              invoice_references: ["INV-1"],
              detection_references: ["DET-1"],
              payment_references: ["PAY-1"],
              dispute_references: [],
              evidence_references: ["EVD-1"],
              investigation_status: "open",
              priority: "high",
              created_at: "2026-12-13T14:00:00Z",
              updated_at: "2026-12-13T14:00:00Z",
            },
          ],
          total: 1,
          page: 1,
          page_size: 100,
          total_pages: 1,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }

    if (url.includes("/api/v1/approvals")) {
      return new Response(
        JSON.stringify({ items: [], total: 0, page: 1, page_size: 100, total_pages: 0 }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }

    if (url.includes("/api/v1/audit-events")) {
      return new Response(
        JSON.stringify({
          items: [
            {
              event_id: "AUD-1",
              actor_role: "FINANCE_APPROVER",
              actor_email: "app@apex.example.in",
              event_type: "decision.approved",
              entity_type: "decision_recommendation",
              entity_id: "DEC-1",
              outcome: "allowed",
              details_json: {},
              summary: "Approved DEC-1 (v1)",
              created_at: "2026-12-13T15:00:00Z",
            },
          ],
          total: 1,
          page: 1,
          page_size: 20,
          total_pages: 1,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }

    return new Response("{}", { status: 200 });
  });
}

describe("Stage 5B.2 Approvals & Audit Trail UI", () => {
  afterEach(() => {
    window.localStorage.clear();
    vi.restoreAllMocks();
  });

  it("hides Approve/Reject controls for SUPPORT_AGENT", async () => {
    window.localStorage.setItem("cashflow_sentinel_access_token", "tok");
    mockAuthFetch("SUPPORT_AGENT");

    render(
      <AuthProvider>
        <ApprovalsPage />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(screen.getAllByText("DEC-1").length).toBeGreaterThan(0);
    });
    expect(screen.queryByRole("button", { name: /^Approve$/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Reject$/i })).not.toBeInTheDocument();
  });

  it("requires confirmation for Approve and validates rejection reason for FINANCE_APPROVER", async () => {
    window.localStorage.setItem("cashflow_sentinel_access_token", "tok");
    mockAuthFetch("FINANCE_APPROVER");

    render(
      <AuthProvider>
        <ApprovalsPage />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(screen.getByRole("button", { name: /^Reject$/i })).toBeInTheDocument();
    });

    // Reject without reason -> validation error
    fireEvent.click(screen.getByRole("button", { name: /^Reject$/i }));
    fireEvent.click(screen.getByRole("button", { name: /Confirm Rejection/i }));
    expect(screen.getByText(/non-empty rejection reason is required/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Cancel/i }));

    // Approve -> confirmation dialog -> Confirm Approval -> success message
    fireEvent.click(screen.getByRole("button", { name: /^Approve$/i }));
    expect(screen.getByText("Confirm Finance Approval")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Confirm Approval/i }));

    await waitFor(() => {
      expect(screen.getByText(/Approved DEC-1 \(v1\) — Ref: APR-TEST-001/)).toBeInTheDocument();
    });
  });

  it("displays conflict error when backend returns 409", async () => {
    window.localStorage.setItem("cashflow_sentinel_access_token", "tok");
    mockAuthFetch("FINANCE_APPROVER", { approveConflict: true });

    render(
      <AuthProvider>
        <ApprovalsPage />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(screen.getByRole("button", { name: /^Approve$/i })).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /^Approve$/i }));
    fireEvent.click(screen.getByRole("button", { name: /Confirm Approval/i }));

    await waitFor(() => {
      expect(screen.getByText("Decision already has an active approval.")).toBeInTheDocument();
    });
  });

  it("renders AuditTrailPage events and supports filtering", async () => {
    window.localStorage.setItem("cashflow_sentinel_access_token", "tok");
    const fetchMock = mockAuthFetch("FINANCE_APPROVER");

    render(
      <AuthProvider>
        <AuditTrailPage />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(screen.getByText("Approved DEC-1 (v1)")).toBeInTheDocument();
    });

    fireEvent.change(screen.getByLabelText("Filter by outcome"), {
      target: { value: "allowed" },
    });

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining("outcome=allowed"),
        expect.anything(),
      );
    });
  });
});
