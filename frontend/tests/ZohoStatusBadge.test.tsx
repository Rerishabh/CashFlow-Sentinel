import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ZohoStatusBadge } from "../src/components/ZohoStatusBadge";
import { AuthProvider } from "../src/context/AuthContext";

describe("ZohoStatusBadge", () => {
  afterEach(() => {
    window.localStorage.clear();
    vi.restoreAllMocks();
  });

  it("displays Zoho Disabled status from backend diagnostics endpoint", async () => {
    window.localStorage.setItem("cashflow_sentinel_access_token", "tok");

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/v1/auth/me")) {
        return new Response(
          JSON.stringify({
            user_id: "USR-SUP",
            full_name: "Support",
            email: "sup@apex.example.in",
            role: "SUPPORT_AGENT",
            is_active: true,
            created_at: "2026-12-13T10:00:00Z",
            updated_at: "2026-12-13T10:00:00Z",
            permissions: ["read:zoho_status"],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.includes("/api/v1/integrations/zoho/status")) {
        return new Response(
          JSON.stringify({
            integration_enabled: false,
            region: null,
            accounts_url: null,
            books_api_base_url: null,
            credentials_configured: false,
            missing_fields: ["ZOHO_REGION"],
            connection_state: "disabled",
            message: "Zoho integration is disabled.",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("{}", { status: 200 });
    });

    render(
      <AuthProvider>
        <ZohoStatusBadge />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(screen.getByText("Zoho Disabled")).toBeInTheDocument();
    });
  });
});
