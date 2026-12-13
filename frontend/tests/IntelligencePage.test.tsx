import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { IntelligencePage } from "../src/pages/IntelligencePage";

describe("IntelligencePage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders summary, results, evidence references, and triggers Run Analysis", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch");

    const initialSummary = {
      total_findings: 1,
      total_detected_amount_paise: 8450000,
      currency: "INR",
      by_severity: { high: 1 },
      by_rule: { RULE_1_DUPLICATE_PAYMENT: 1 },
      latest_scan: {
        id: 1,
        scan_reference: "SCAN-TEST001",
        rules_executed: ["RULE_1_DUPLICATE_PAYMENT"],
        as_of_date: "2026-12-13",
        total_findings: 1,
        new_findings_count: 1,
        updated_findings_count: 0,
        status: "completed",
        executed_at: "2026-12-13T13:50:00Z",
      },
    };

    const initialResults = {
      items: [
        {
          detection_id: "DET-DUP-FLAG-PAY-DEMO-003",
          rule_code: "RULE_1_DUPLICATE_PAYMENT",
          case_reference: "CASE-DEMO-001",
          invoice_reference: "INV-DEMO-002",
          severity: "high",
          title: "Flagged duplicate payment PAY-DEMO-003",
          description: "Payment PAY-DEMO-003 is flagged as duplicate.",
          detected_amount_paise: 8450000,
          currency: "INR",
          evidence_references: ["PAY-DEMO-003"],
          confidence: "high_flagged_payment_record",
          recommended_action: "Recommend Finance verification. Never auto-reverse.",
          detected_at: "2026-12-13T13:50:00Z",
        },
      ],
      total: 1,
      page: 1,
      page_size: 100,
      total_pages: 1,
    };

    fetchMock
      .mockResolvedValueOnce(
        new Response(JSON.stringify(initialSummary), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify(initialResults), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ scan_run: initialSummary.latest_scan, results: initialResults.items }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify(initialSummary), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify(initialResults), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );

    render(<IntelligencePage />);

    await waitFor(() => {
      expect(screen.getByText("Flagged duplicate payment PAY-DEMO-003")).toBeInTheDocument();
    });

    expect(screen.getByText("PAY-DEMO-003")).toBeInTheDocument();
    expect(
      screen.getByText("Recommend Finance verification. Never auto-reverse."),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Run Analysis/i }));

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining("/api/v1/intelligence/scan"),
        expect.objectContaining({ method: "POST" }),
      );
    });
  });
});
