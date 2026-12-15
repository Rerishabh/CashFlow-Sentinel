import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "../src/App";
import { CategoryFindingsPage } from "../src/pages/CategoryFindingsPage";
import type { DetectionResult, SeverityLevel } from "../src/types/intelligence";

function makeFinding(
  id: string,
  ruleCode: string,
  amountPaise: number,
  severity: SeverityLevel = "medium",
): DetectionResult {
  return {
    detection_id: id,
    rule_code: ruleCode,
    case_reference: "CASE-DEMO-001",
    invoice_reference: "INV-DEMO-001",
    severity,
    title: `Finding ${id}`,
    description: `Description for ${id}`,
    detected_amount_paise: amountPaise,
    currency: "INR",
    evidence_references: ["EV-1"],
    confidence: "0.95",
    recommended_action: "duplicate_payment_review",
    detected_at: "2026-12-15T10:00:00Z",
  };
}

function mockAuthenticatedFetch(requestedUrls: string[]) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = typeof input === "string" ? input : input.toString();
    requestedUrls.push(url);

    if (url.includes("/api/v1/auth/me")) {
      return new Response(
        JSON.stringify({
          user_id: "USR-ADMIN-1",
          full_name: "Ops Admin",
          email: "admin@apex.example.in",
          role: "OPS_ADMIN",
          is_active: true,
          created_at: "2026-12-13T10:00:00Z",
          updated_at: "2026-12-13T10:00:00Z",
          permissions: ["manage:users", "read:financials", "read:intelligence", "run:intelligence"],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }

    if (url.includes("/api/v1/intelligence/results")) {
      const parsed = new URL(url, "http://localhost");
      const ruleCode = parsed.searchParams.get("rule_code") ?? "";
      const items =
        ruleCode === "RULE_1_DUPLICATE_PAYMENT"
          ? [makeFinding("DET-DUP-001", "RULE_1_DUPLICATE_PAYMENT", 125000, "critical")]
          : ruleCode === "RULE_2_OVERPAYMENT"
            ? [makeFinding("DET-OVR-001", "RULE_2_OVERPAYMENT", 45000, "high")]
            : ruleCode === "RULE_6_CREDIT_NOTE_OPPORTUNITY"
              ? [makeFinding("DET-CN-001", "RULE_6_CREDIT_NOTE_OPPORTUNITY", 36000, "medium")]
              : [];

      return new Response(
        JSON.stringify({
          items,
          total: items.length,
          page: 1,
          page_size: 100,
          total_pages: 1,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }

    if (url.includes("/api/v1/intelligence/summary")) {
      return new Response(
        JSON.stringify({
          total_findings: 3,
          total_detected_amount_paise: 206000,
          currency: "INR",
          by_severity: { critical: 1, high: 1, medium: 1 },
          by_rule: {},
          latest_scan: null,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }

    return new Response(
      JSON.stringify({
        status: "healthy",
        service: "CashFlow Sentinel",
        company: "Apex Logistics Pvt. Ltd.",
        version: "0.1.0",
        environment: "development",
        database: "connected",
        timestamp: "2026-12-15T10:00:00Z",
      }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    );
  });
}

describe("Sidebar Category Views", () => {
  afterEach(() => {
    window.localStorage.clear();
    vi.restoreAllMocks();
  });

  it("renders Duplicate Payments, Overpayments, Credit Notes, and Invoice Disputes without Stage 2+ or Stage 6+ placeholders", async () => {
    window.localStorage.setItem("cashflow_sentinel_access_token", "valid-test-token");
    const requestedUrls: string[] = [];
    mockAuthenticatedFetch(requestedUrls);

    render(<App />);

    await waitFor(() => {
      expect(screen.getByText("Duplicate Payments")).toBeInTheDocument();
    });
    expect(screen.queryByText("Stage 6+")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Duplicate Payments/i }));
    await waitFor(() => {
      expect(screen.getByText("DET-DUP-001")).toBeInTheDocument();
    });
    expect(screen.queryByText("Module Scheduled for Stage 2+")).not.toBeInTheDocument();
    expect(
      requestedUrls.some((u) => u.includes("rule_code=RULE_1_DUPLICATE_PAYMENT")),
    ).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: /Overpayments/i }));
    await waitFor(() => {
      expect(screen.getByText("DET-OVR-001")).toBeInTheDocument();
    });
    expect(screen.queryByText("Module Scheduled for Stage 2+")).not.toBeInTheDocument();
    expect(requestedUrls.some((u) => u.includes("rule_code=RULE_2_OVERPAYMENT"))).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: /Credit Notes/i }));
    await waitFor(() => {
      expect(screen.getByText("DET-CN-001")).toBeInTheDocument();
    });
    expect(screen.queryByText("Module Scheduled for Stage 2+")).not.toBeInTheDocument();
    expect(
      requestedUrls.some((u) => u.includes("rule_code=RULE_6_CREDIT_NOTE_OPPORTUNITY")),
    ).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: /Invoice Disputes/i }));
    await waitFor(() => {
      expect(screen.getByText("No standalone detection rule configured")).toBeInTheDocument();
    });
    expect(screen.queryByText("Module Scheduled for Stage 2+")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Go to Intelligence Engine/i }));
    await waitFor(() => {
      expect(screen.getByText("Run Analysis")).toBeInTheDocument();
    });
  }, 15000);

  it("aggregates exposure, severity counts, and INR formatting across multiple pages (>100 findings) with active-only params", async () => {
    const requestedUrls: string[] = [];
    const page1Items = Array.from({ length: 100 }, (_, i) =>
      makeFinding(
        `DET-P1-${i}`,
        "RULE_1_DUPLICATE_PAYMENT",
        100_00,
        i < 10 ? "critical" : "high",
      ),
    );
    const page2Items = [
      makeFinding("DET-P2-0", "RULE_1_DUPLICATE_PAYMENT", 50_50, "medium"),
      makeFinding("DET-P2-1", "RULE_1_DUPLICATE_PAYMENT", 25_25, "low"),
    ];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      requestedUrls.push(url);
      const parsed = new URL(url, "http://localhost");
      const page = parsed.searchParams.get("page");
      expect(parsed.searchParams.get("page_size")).toBe("100");
      expect(parsed.searchParams.get("rule_code")).toBe("RULE_1_DUPLICATE_PAYMENT");
      expect(parsed.searchParams.get("include_resolved")).toBeNull();

      const items = page === "1" ? page1Items : page2Items;
      return new Response(
        JSON.stringify({
          items,
          total: 102,
          page: Number(page),
          page_size: 100,
          total_pages: 2,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    });

    render(
      <CategoryFindingsPage
        categoryId="duplicate-payments"
        onOpenIntelligence={vi.fn()}
      />,
    );

    // 100 * INR 100.00 + INR 50.50 + INR 25.25 = INR 10,075.75
    await waitFor(() => {
      expect(screen.getByText("\u20B910,075.75")).toBeInTheDocument();
    });
    expect(screen.getByText("102")).toBeInTheDocument();
    expect(screen.getByText("Critical: 10")).toBeInTheDocument();
    expect(screen.getByText("High: 90")).toBeInTheDocument();
    expect(screen.getByText("Medium: 1")).toBeInTheDocument();
    expect(screen.getByText("Low: 1")).toBeInTheDocument();
    expect(requestedUrls).toHaveLength(2);
    expect(requestedUrls[0]).toContain("page=1");
    expect(requestedUrls[1]).toContain("page=2");
  });

  it("renders clean empty state when a configured rule returns 0 findings", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          items: [],
          total: 0,
          page: 1,
          page_size: 100,
          total_pages: 0,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );

    render(
      <CategoryFindingsPage categoryId="overpayments" onOpenIntelligence={vi.fn()} />,
    );

    await waitFor(() => {
      expect(screen.getByText("No active overpayment findings")).toBeInTheDocument();
    });
    expect(screen.getByText("\u20B90.00")).toBeInTheDocument();
  });

  it("displays error state on initial API failure", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "Server error" }), {
        status: 500,
        headers: { "Content-Type": "application/json" },
      }),
    );

    render(
      <CategoryFindingsPage categoryId="duplicate-payments" onOpenIntelligence={vi.fn()} />,
    );

    await waitFor(() => {
      expect(screen.getByText("API request failed with HTTP 500")).toBeInTheDocument();
    });
    expect(screen.getByText("\u20B90.00")).toBeInTheDocument();
  });

  it("clears partial page-1 totals and displays error when page 2 fails", async () => {
    let callCount = 0;
    vi.spyOn(globalThis, "fetch").mockImplementation(async () => {
      callCount += 1;
      if (callCount === 1) {
        return new Response(
          JSON.stringify({
            items: [makeFinding("DET-P1-ONLY", "RULE_2_OVERPAYMENT", 99900, "critical")],
            total: 101,
            page: 1,
            page_size: 100,
            total_pages: 2,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response(JSON.stringify({ detail: "Page 2 timeout" }), {
        status: 504,
        headers: { "Content-Type": "application/json" },
      });
    });

    render(
      <CategoryFindingsPage categoryId="overpayments" onOpenIntelligence={vi.fn()} />,
    );

    await waitFor(() => {
      expect(screen.getByText("API request failed with HTTP 504")).toBeInTheDocument();
    });
    expect(screen.queryByText("DET-P1-ONLY")).not.toBeInTheDocument();
    expect(screen.getByText("\u20B90.00")).toBeInTheDocument();
  });

  it("rejects invalid pagination metadata rather than showing partial data", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          items: [],
          total: 5,
          page: 1,
          page_size: 100,
          total_pages: 1,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );

    render(
      <CategoryFindingsPage categoryId="credit-notes" onOpenIntelligence={vi.fn()} />,
    );

    await waitFor(() => {
      expect(
        screen.getByText("Invalid pagination metadata: total > 0 with empty page items."),
      ).toBeInTheDocument();
    });
  });

  it("prevents aborted or superseded requests from overwriting state during rapid category switching", async () => {
    let resolveDup!: (res: Response) => void;
    const dupPromise = new Promise<Response>((resolve) => {
      resolveDup = resolve;
    });

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("RULE_1_DUPLICATE_PAYMENT")) {
        return dupPromise;
      }
      return new Response(
        JSON.stringify({
          items: [makeFinding("DET-OVR-FAST", "RULE_2_OVERPAYMENT", 50000, "high")],
          total: 1,
          page: 1,
          page_size: 100,
          total_pages: 1,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    });

    const { rerender } = render(
      <CategoryFindingsPage categoryId="duplicate-payments" onOpenIntelligence={vi.fn()} />,
    );

    rerender(
      <CategoryFindingsPage categoryId="overpayments" onOpenIntelligence={vi.fn()} />,
    );

    await waitFor(() => {
      expect(screen.getByText("DET-OVR-FAST")).toBeInTheDocument();
    });

    // Resolve stale duplicate-payments request after switching to overpayments
    resolveDup(
      new Response(
        JSON.stringify({
          items: [makeFinding("DET-DUP-STALE", "RULE_1_DUPLICATE_PAYMENT", 999900, "critical")],
          total: 1,
          page: 1,
          page_size: 100,
          total_pages: 1,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );

    await waitFor(() => {
      expect(screen.getByText("DET-OVR-FAST")).toBeInTheDocument();
    });
    expect(screen.queryByText("DET-DUP-STALE")).not.toBeInTheDocument();
    expect(screen.getAllByText("\u20B9500.00")).toHaveLength(2);
  });

  it("shows error state and clears totals on incorrect returned page number", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          items: [makeFinding("DET-BAD-PG", "RULE_1_DUPLICATE_PAYMENT", 50000, "high")],
          total: 1,
          page: 2,
          page_size: 100,
          total_pages: 1,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );

    render(
      <CategoryFindingsPage categoryId="duplicate-payments" onOpenIntelligence={vi.fn()} />,
    );

    await waitFor(() => {
      expect(
        screen.getByText("Invalid pagination metadata: expected page 1, got 2."),
      ).toBeInTheDocument();
    });
    expect(screen.queryByText("DET-BAD-PG")).not.toBeInTheDocument();
    expect(screen.getByText("\u20B90.00")).toBeInTheDocument();
  });

  it("shows error state and clears totals on incorrect returned page_size", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          items: [makeFinding("DET-BAD-PS", "RULE_2_OVERPAYMENT", 50000, "high")],
          total: 1,
          page: 1,
          page_size: 50,
          total_pages: 1,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );

    render(
      <CategoryFindingsPage categoryId="overpayments" onOpenIntelligence={vi.fn()} />,
    );

    await waitFor(() => {
      expect(
        screen.getByText("Invalid pagination metadata: expected page_size 100, got 50."),
      ).toBeInTheDocument();
    });
    expect(screen.queryByText("DET-BAD-PS")).not.toBeInTheDocument();
    expect(screen.getByText("\u20B90.00")).toBeInTheDocument();
  });

  it("shows error state and clears totals on inconsistent total_pages", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          items: [makeFinding("DET-BAD-TP", "RULE_6_CREDIT_NOTE_OPPORTUNITY", 50000, "medium")],
          total: 102,
          page: 1,
          page_size: 100,
          total_pages: 5,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );

    render(
      <CategoryFindingsPage categoryId="credit-notes" onOpenIntelligence={vi.fn()} />,
    );

    await waitFor(() => {
      expect(
        screen.getByText("Invalid pagination metadata: expected total_pages 2, got 5."),
      ).toBeInTheDocument();
    });
    expect(screen.queryByText("DET-BAD-TP")).not.toBeInTheDocument();
    expect(screen.getByText("\u20B90.00")).toBeInTheDocument();
  });

  it("deduplicates duplicate detection_id returned across page 1 and page 2", async () => {
    const page1Items = Array.from({ length: 100 }, (_, i) =>
      makeFinding(
        `DET-UNIQ-${i}`,
        "RULE_1_DUPLICATE_PAYMENT",
        100_00,
        "medium",
      ),
    );
    const page2Items = [
      makeFinding("DET-UNIQ-0", "RULE_1_DUPLICATE_PAYMENT", 100_00, "medium"),
      makeFinding("DET-UNIQ-100", "RULE_1_DUPLICATE_PAYMENT", 200_00, "critical"),
    ];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      const page = new URL(url, "http://localhost").searchParams.get("page");
      return new Response(
        JSON.stringify({
          items: page === "1" ? page1Items : page2Items,
          total: 101,
          page: Number(page),
          page_size: 100,
          total_pages: 2,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    });

    render(
      <CategoryFindingsPage categoryId="duplicate-payments" onOpenIntelligence={vi.fn()} />,
    );

    // 100 * INR 100.00 + INR 200.00 = INR 10,200.00 (DET-UNIQ-0 counted once)
    await waitFor(() => {
      expect(screen.getByText("\u20B910,200.00")).toBeInTheDocument();
    });
    expect(screen.getByText("Medium: 100")).toBeInTheDocument();
    expect(screen.getByText("Critical: 1")).toBeInTheDocument();
  });
});
