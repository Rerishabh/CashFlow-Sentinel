import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../src/context/AuthContext";
import { ZiaInsightsPage } from "../src/pages/ZiaInsightsPage";

describe("ZiaInsightsPage", () => {
  afterEach(() => {
    window.localStorage.clear();
    vi.restoreAllMocks();
  });

  it("renders advisory insights and generates a grounded explanation", async () => {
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
            permissions: ["read:zia_insights", "generate:zia_insights"],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.includes("/api/v1/zia/decisions/") && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            insight_id: "ZIA-NEW-1",
            target_type: "decision_recommendation",
            target_id: "DEC-1",
            investigation_id: "INVST-1",
            decision_id: "DEC-1",
            recommendation_version: 1,
            snapshot_digest: "a".repeat(64),
            validation_id: "VAL-1",
            validation_outcome: "VALID",
            provider_name: "deterministic_grounded_local",
            narrative: "Decision DEC-1 recommends refund_review. [Advisory only]",
            validated_claims: [
              {
                statement: "Decision DEC-1 recommends refund_review.",
                verified: true,
                referenced_ids: ["DEC-1"],
                referenced_amounts_paise: [8450000],
              },
            ],
            rejected_claims_count: 0,
            referenced_ids: ["DEC-1"],
            referenced_amounts_paise: [8450000],
            grounding_status: "GROUNDED",
            advisory_only: true,
            is_current: true,
            is_stale: false,
            generated_at: "2026-12-13T15:20:00Z",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.includes("/api/v1/zia/insights")) {
        return new Response(
          JSON.stringify({
            items: [
              {
                insight_id: "ZIA-1",
                target_type: "decision_recommendation",
                target_id: "DEC-1",
                investigation_id: "INVST-1",
                decision_id: "DEC-1",
                recommendation_version: 1,
                snapshot_digest: "a".repeat(64),
                validation_id: "VAL-1",
                validation_outcome: "VALID",
                provider_name: "deterministic_grounded_local",
                narrative: "Grounded advisory narrative for DEC-1.",
                validated_claims: [
                  {
                    statement: "Claim 1 for DEC-1.",
                    verified: true,
                    referenced_ids: ["DEC-1"],
                    referenced_amounts_paise: [8450000],
                  },
                ],
                rejected_claims_count: 0,
                referenced_ids: ["DEC-1"],
                referenced_amounts_paise: [8450000],
                grounding_status: "GROUNDED",
                advisory_only: true,
                is_current: true,
                is_stale: false,
                generated_at: "2026-12-13T15:20:00Z",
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
      if (url.includes("/api/v1/decisions")) {
        return new Response(
          JSON.stringify({
            items: [
              {
                decision_id: "DEC-1",
                investigation_id: "INVST-1",
                recommended_action: "refund_review",
                explanation: {
                  what_detected: "Overpayment",
                  supporting_records: [],
                  why_recommended: "Excess",
                  missing_information: "None",
                  finance_verification_checklist: [],
                },
                supporting_detection_ids: [],
                supporting_evidence: [],
                estimated_amount_paise: 8450000,
                currency: "INR",
                confidence: "high",
                risk_level: "high",
                decision_status: "approved",
                recommendation_version: 1,
                snapshot_digest: "a".repeat(64),
                created_at: "2026-12-13T14:00:00Z",
                updated_at: "2026-12-13T14:00:00Z",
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
      if (url.includes("/api/v1/investigations")) {
        return new Response(
          JSON.stringify({ items: [], total: 0, page: 1, page_size: 50, total_pages: 0 }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("{}", { status: 200 });
    });

    render(
      <AuthProvider>
        <ZiaInsightsPage />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(screen.getByText("Grounded advisory narrative for DEC-1.")).toBeInTheDocument();
    });
    expect(screen.getByText("Advisory Only")).toBeInTheDocument();
    expect(screen.getByText("GROUNDED")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Generate Zia Explanation/i }));
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining("/api/v1/zia/decisions/DEC-1/explain"),
        expect.objectContaining({ method: "POST" }),
      );
    });
  });
});
