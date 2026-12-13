import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "../src/App";

describe("CashFlow Sentinel Dashboard", () => {
  afterEach(() => {
    window.localStorage.clear();
    vi.restoreAllMocks();
  });

  it("renders login page when unauthenticated and shows system health", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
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
      ),
    );

    render(<App />);

    expect(screen.getByText("Sign in to CashFlow Sentinel")).toBeInTheDocument();
    expect(screen.getAllByText("Apex Logistics Pvt. Ltd.").length).toBeGreaterThan(0);

    await waitFor(() => {
      expect(screen.getByText("API & DB Healthy")).toBeInTheDocument();
    });
  });

  it("renders authenticated dashboard when valid session token exists", async () => {
    window.localStorage.setItem("cashflow_sentinel_access_token", "valid-test-token");

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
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
            permissions: ["manage:users", "read:financials"],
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
      expect(screen.getByText("Duplicate Payment Alerts")).toBeInTheDocument();
    });
    expect(screen.getByText("Recent Financial Operations Activity")).toBeInTheDocument();
    expect(screen.getByText("User Management")).toBeInTheDocument();
    expect(screen.getByText("Ops Admin")).toBeInTheDocument();
  });
});
