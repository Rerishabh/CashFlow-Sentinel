import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "../src/App";

describe("Role-aware navigation & User Management protection", () => {
  afterEach(() => {
    window.localStorage.clear();
    vi.restoreAllMocks();
  });

  it("hides User Management from SUPPORT_AGENT role", async () => {
    window.localStorage.setItem("cashflow_sentinel_access_token", "support-token");

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/v1/auth/me")) {
        return new Response(
          JSON.stringify({
            user_id: "USR-SUP-1",
            full_name: "Support Agent",
            email: "support@apex.example.in",
            role: "SUPPORT_AGENT",
            is_active: true,
            created_at: "2026-12-13T10:00:00Z",
            updated_at: "2026-12-13T10:00:00Z",
            permissions: ["read:financials", "read:investigations", "read:decisions"],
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
          timestamp: "2026-12-13T13:30:00Z",
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    });

    render(<App />);

    await waitFor(() => {
      expect(screen.getByText("Support Agent")).toBeInTheDocument();
    });
    expect(screen.queryByText("User Management")).not.toBeInTheDocument();
  });
});
