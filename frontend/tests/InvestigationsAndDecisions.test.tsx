import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DecisionsPage } from "../src/pages/DecisionsPage";
import { InvestigationsPage } from "../src/pages/InvestigationsPage";

describe("Stage 4 Pages", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("InvestigationsPage renders investigations, linked findings, and details", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch");

    fetchMock
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            total_investigations: 1,
            open_investigations: 1,
            pending_decisions: 1,
            by_status: { open: 1 },
            by_priority: { high: 1 },
            by_recommended_action: { payment_verification: 1 },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            items: [
              {
                investigation_id: "INVST-CUST-DEMO-001-INV-DEMO-002",
                case_reference: "CASE-DEMO-001",
                customer_reference: "CUST-DEMO-001",
                invoice_references: ["INV-DEMO-002"],
                detection_references: ["DET-DUP-FLAG-PAY-DEMO-003"],
                payment_references: ["PAY-DEMO-002", "PAY-DEMO-003"],
                dispute_references: ["DSP-DEMO-005"],
                evidence_references: ["EVD-DEMO-001"],
                investigation_status: "open",
                priority: "high",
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
        ),
      );

    render(<InvestigationsPage />);

    await waitFor(() => {
      expect(
        screen.getAllByText("INVST-CUST-DEMO-001-INV-DEMO-002").length,
      ).toBeGreaterThan(0);
    });
    expect(screen.getByText("DET-DUP-FLAG-PAY-DEMO-003")).toBeInTheDocument();
    expect(screen.getByText("EVD-DEMO-001")).toBeInTheDocument();
  });

  it("DecisionsPage renders pending recommendations and 5-part explanation", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          items: [
            {
              decision_id: "DEC-INVST-1-PAYMENT_VERIFICATION",
              investigation_id: "INVST-CUST-DEMO-001-INV-DEMO-002",
              recommended_action: "payment_verification",
              explanation: {
                what_detected: "Flagged duplicate payment PAY-DEMO-003",
                supporting_records: ["INV-DEMO-002", "PAY-DEMO-003"],
                why_recommended: "Multiple settlements detected.",
                missing_information: "All primary financial and verified evidence references are present.",
                finance_verification_checklist: ["Verify bank UTR before any refund."],
              },
              supporting_detection_ids: ["DET-DUP-FLAG-PAY-DEMO-003"],
              supporting_evidence: ["PAY-DEMO-003"],
              estimated_amount_paise: 8450000,
              currency: "INR",
              confidence: "high_flagged_payment_record",
              risk_level: "high",
              decision_status: "pending_finance_review",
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
      ),
    );

    render(<DecisionsPage />);

    await waitFor(() => {
      expect(screen.getByText("Flagged duplicate payment PAY-DEMO-003")).toBeInTheDocument();
    });
    expect(screen.getByText("Pending Finance Review")).toBeInTheDocument();
    expect(screen.getByText("Verify bank UTR before any refund.")).toBeInTheDocument();
  });
});
