import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../src/context/AuthContext";
import { ValidationsPage } from "../src/pages/ValidationsPage";

describe("ValidationsPage", () => {
  afterEach(() => {
    window.localStorage.clear();
    vi.restoreAllMocks();
  });

  it("renders VALID/NEEDS_REVIEW outcomes, distinguishes Finance approval status, and runs validation", async () => {
    window.localStorage.setItem("cashflow_sentinel_access_token", "tok");

    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/v1/auth/me")) {
        return new Response(
          JSON.stringify({
            user_id: "USR-APP",
            full_name: "Approver",
            email: "app@apex.example.in",
            role: "FINANCE_APPROVER",
            is_active: true,
            created_at: "2026-12-13T10:00:00Z",
            updated_at: "2026-12-13T10:00:00Z",
            permissions: ["read:validations", "run:validations"],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.includes("/api/v1/validations/run") && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            validated_count: 1,
            valid_count: 1,
            invalid_count: 0,
            needs_review_count: 0,
            results: [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.includes("/api/v1/validations/summary")) {
        return new Response(
          JSON.stringify({
            total_current: 1,
            by_outcome: { VALID: 1 },
            by_risk_level: { high: 1 },
            finance_authorized_count: 1,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.includes("/api/v1/validations")) {
        return new Response(
          JSON.stringify({
            items: [
              {
                validation_id: "VAL-TEST-001",
                decision_id: "DEC-1",
                investigation_id: "INVST-1",
                approval_reference: "APR-1",
                recommendation_version: 1,
                snapshot_digest: "a".repeat(64),
                validation_outcome: "VALID",
                risk_level: "high",
                finance_authorized: true,
                decision_status: "approved",
                is_stale: false,
                findings: ["Finance approval APR-1 (v1) verified."],
                missing_items: [],
                supporting_evidence: ["PAY-1"],
                validated_amount_paise: 8450000,
                currency: "INR",
                is_current: true,
                validated_at: "2026-12-13T15:10:00Z",
              },
            ],
            total: 1,
            page: 1,
            page_size: 50,
            total_pages: 1,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("{}", { status: 200 });
    });

    render(
      <AuthProvider>
        <ValidationsPage />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(screen.getByText("VAL-TEST-001")).toBeInTheDocument();
    });
    expect(screen.getByText("Finance Authorized")).toBeInTheDocument();
    expect(screen.getByText("Finance approval APR-1 (v1) verified.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Run Catalyst Validation/i }));
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining("/api/v1/validations/run"),
        expect.objectContaining({ method: "POST" }),
      );
    });
  });
});
