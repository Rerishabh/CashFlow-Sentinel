import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../src/context/AuthContext";
import { ZohoBooksPage } from "../src/pages/ZohoBooksPage";

describe("ZohoBooksPage", () => {
  afterEach(() => {
    window.localStorage.clear();
    vi.restoreAllMocks();
  });

  it("renders distinct states, discrepancies, and triggers read-only reconciliation", async () => {
    window.localStorage.setItem("cashflow_sentinel_access_token", "tok");

    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/v1/auth/me")) {
        return new Response(
          JSON.stringify({
            user_id: "USR-ADM",
            full_name: "Admin",
            email: "adm@apex.example.in",
            role: "OPS_ADMIN",
            is_active: true,
            created_at: "2026-12-13T10:00:00Z",
            updated_at: "2026-12-13T10:00:00Z",
            permissions: ["read:zoho_books", "sync:zoho_books_readonly"],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.includes("/api/v1/integrations/zoho/status")) {
        return new Response(
          JSON.stringify({
            integration_enabled: true,
            region: "in",
            accounts_url: "https://accounts.zoho.in",
            books_api_base_url: "https://www.zohoapis.in/books/v3",
            credentials_configured: true,
            missing_fields: [],
            configuration_state: "configured",
            authentication_state: "not_checked",
            connection_state: "ready",
            message: "Ready",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (
        url.includes("/api/v1/integrations/zoho/books/reconciliation/run") &&
        init?.method === "POST"
      ) {
        return new Response(
          JSON.stringify({
            run_reference: "ZREC-2",
            fetch_status: "success",
            reconciliation_status: "completed",
            authentication_state: "authenticated",
            pages_fetched: 1,
            record_counts: { invoices: 1 },
            discrepancy_count: 1,
            error_summary: null,
            last_successful_run_reference: "ZREC-2",
            last_successful_at: "2026-12-13T15:30:00Z",
            executed_at: "2026-12-13T15:30:00Z",
            discrepancies: [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.includes("/api/v1/integrations/zoho/books/reconciliation")) {
        return new Response(
          JSON.stringify({
            run_reference: "ZREC-1",
            fetch_status: "success",
            reconciliation_status: "completed",
            authentication_state: "authenticated",
            pages_fetched: 1,
            record_counts: { invoices: 1 },
            discrepancy_count: 1,
            error_summary: null,
            last_successful_run_reference: "ZREC-1",
            last_successful_at: "2026-12-13T15:25:00Z",
            executed_at: "2026-12-13T15:25:00Z",
            discrepancies: [
              {
                record_type: "invoice",
                local_identifier: "INV-Z-1",
                zoho_identifier: "ZI1",
                category: "amount_mismatch",
                local_value: "500000 paise",
                zoho_value: "550000 paise",
                amount_difference_paise: 50000,
                explanation: "Amount mismatch on invoice INV-Z-1.",
                verification_status: "needs_review",
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("{}", { status: 200 });
    });

    render(
      <AuthProvider>
        <ZohoBooksPage />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(screen.getByText("Amount mismatch on invoice INV-Z-1.")).toBeInTheDocument();
    });
    expect(screen.getByText("configured")).toBeInTheDocument();
    expect(screen.getByText("authenticated")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Run Read-Only Reconciliation/i }));
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining("/api/v1/integrations/zoho/books/reconciliation/run"),
        expect.objectContaining({ method: "POST" }),
      );
    });
  });
});
