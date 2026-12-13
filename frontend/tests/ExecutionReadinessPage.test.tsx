import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ExecutionReadinessPage } from "../src/pages/ExecutionReadinessPage";

const mockUseAuth = vi.fn();
vi.mock("../src/context/AuthContext", () => ({
  useAuth: () => mockUseAuth(),
}));

const mockFetchIntents = vi.fn();
const mockFetchAttempts = vi.fn();
const mockDispatch = vi.fn();
const mockReconcile = vi.fn();
const mockMarkUncertain = vi.fn();

vi.mock("../src/services/executionService", () => ({
  fetchExecutionIntents: (...args: unknown[]) => mockFetchIntents(...args),
  fetchExecutionAttempts: (...args: unknown[]) => mockFetchAttempts(...args),
  prepareExecutionIntents: vi.fn(),
  dispatchSandboxExecution: (...args: unknown[]) => mockDispatch(...args),
  reconcileExecutionAttempt: (...args: unknown[]) => mockReconcile(...args),
  markExecutionAttemptUncertain: (...args: unknown[]) => mockMarkUncertain(...args),
}));

describe("ExecutionReadinessPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockFetchIntents.mockResolvedValue({
      items: [
        {
          intent_id: "INT-READY-1",
          decision_id: "DEC-1",
          investigation_id: "INVST-1",
          approval_reference: "APR-1",
          validation_id: "VAL-1",
          recommendation_version: 1,
          snapshot_digest: "abc123",
          action_type: "refund_review",
          amount_paise: 25000,
          currency: "INR",
          idempotency_key: "key-1",
          status: "READY_FOR_EXECUTION",
          blocking_reasons: [],
          preflight_checks: { finance_approved: true },
          prepared_at: "2026-12-13T00:00:00Z",
          updated_at: "2026-12-13T00:00:00Z",
          invalidated_at: null,
          invalidation_reason: null,
        },
      ],
      total: 1,
      page: 1,
      page_size: 50,
      total_pages: 1,
    });
    mockFetchAttempts.mockResolvedValue({
      items: [
        {
          attempt_id: "ATT-UNC-1",
          intent_id: "INT-READY-1",
          decision_id: "DEC-1",
          idempotency_key: "key-1",
          recommendation_version: 1,
          snapshot_digest: "abc123",
          intent_status_at_start: "READY_FOR_EXECUTION",
          action_type: "refund_review",
          amount_paise: 25000,
          currency: "INR",
          sandbox_mode: true,
          status: "UNCERTAIN",
          external_reference_id: "ZOHO-SBX-99",
          initiated_by_role: "FINANCE_APPROVER",
          outcome_notes: null,
          error_message: "Timeout",
          reconciliation_notes: null,
          created_at: "2026-12-13T00:00:00Z",
          updated_at: "2026-12-13T00:00:00Z",
          completed_at: null,
          recovery_records: [
            {
              recovery_id: "REC-1",
              attempt_id: "ATT-UNC-1",
              intent_id: "INT-READY-1",
              organization_id: "60000000123",
              external_reference_id: "ZOHO-SBX-99",
              adapter_outcome: "SUCCEEDED",
              recovery_status: "PENDING_RECONCILIATION",
              persistence_error: "DB error",
              reconciliation_notes: null,
              resolved_at: null,
              created_at: "2026-12-13T00:00:00Z",
            },
          ],
        },
      ],
      total: 1,
      page: 1,
      page_size: 50,
      total_pages: 1,
    });
  });

  it("hides dispatch and reconcile controls for SUPPORT_AGENT", async () => {
    mockUseAuth.mockReturnValue({
      hasPermission: (p: string) => p === "read:execution_intents",
    });

    render(<ExecutionReadinessPage />);
    await screen.findByText("ATT-UNC-1");
    expect(screen.getAllByText("INT-READY-1").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("Durable Recovery Pending")).toBeInTheDocument();
    expect(screen.getByText("ZOHO-SBX-99")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Dispatch Sandbox/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Reconcile$/i })).not.toBeInTheDocument();
  });

  it("requires confirmation for dispatch and submits reconciliation for FINANCE_APPROVER", async () => {
    mockUseAuth.mockReturnValue({
      hasPermission: () => true,
    });
    mockDispatch.mockResolvedValue({ attempt_id: "ATT-NEW-1", status: "SUCCEEDED" });
    mockReconcile.mockResolvedValue({ attempt_id: "ATT-UNC-1", status: "RECONCILED_SUCCEEDED" });

    render(<ExecutionReadinessPage />);

    await screen.findByText("ATT-UNC-1");
    fireEvent.click(screen.getByRole("button", { name: /Dispatch Sandbox/i }));
    expect(screen.getByRole("dialog", { name: /Confirm Sandbox Dispatch/i })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Confirm Sandbox Dispatch/i }));
    await waitFor(() =>
      expect(mockDispatch).toHaveBeenCalledWith({
        intent_id: "INT-READY-1",
        recommendation_version: 1,
        snapshot_digest: "abc123",
      }),
    );

    fireEvent.click(screen.getByRole("button", { name: /^Reconcile$/i }));
    fireEvent.change(screen.getByLabelText("Resolution Status"), {
      target: { value: "RECONCILED_SUCCEEDED" },
    });
    fireEvent.change(screen.getByLabelText("Reconciliation Notes"), {
      target: { value: "Verified in sandbox" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Submit Reconciliation/i }));
    await waitFor(() =>
      expect(mockReconcile).toHaveBeenCalledWith("ATT-UNC-1", {
        target_status: "RECONCILED_SUCCEEDED",
        reconciliation_notes: "Verified in sandbox",
        external_reference_id: "ZOHO-SBX-99",
      }),
    );
  });

  it("exposes Mark Uncertain confirmation for IN_PROGRESS only to authorized roles", async () => {
    mockFetchAttempts.mockResolvedValue({
      items: [
        {
          attempt_id: "ATT-INP-1",
          intent_id: "INT-READY-1",
          decision_id: "DEC-1",
          idempotency_key: "key-1",
          recommendation_version: 1,
          snapshot_digest: "abc123",
          intent_status_at_start: "READY_FOR_EXECUTION",
          action_type: "refund_review",
          amount_paise: 25000,
          currency: "INR",
          sandbox_mode: true,
          status: "IN_PROGRESS",
          external_reference_id: null,
          initiated_by_role: "FINANCE_APPROVER",
          outcome_notes: null,
          error_message: null,
          reconciliation_notes: null,
          created_at: "2026-12-13T00:00:00Z",
          updated_at: "2026-12-13T00:00:00Z",
          completed_at: null,
          recovery_records: [],
        },
      ],
      total: 1,
      page: 1,
      page_size: 50,
      total_pages: 1,
    });

    mockUseAuth.mockReturnValue({
      hasPermission: (p: string) => p === "read:execution_intents",
    });
    const { rerender } = render(<ExecutionReadinessPage />);
    await screen.findByText("ATT-INP-1");
    expect(screen.queryByRole("button", { name: /Mark Uncertain/i })).not.toBeInTheDocument();

    mockUseAuth.mockReturnValue({ hasPermission: () => true });
    mockMarkUncertain.mockResolvedValue({ attempt_id: "ATT-INP-1", status: "UNCERTAIN" });
    rerender(<ExecutionReadinessPage />);

    fireEvent.click(screen.getByRole("button", { name: /Mark Uncertain/i }));
    expect(
      screen.getByRole("dialog", { name: /Confirm Manual Stranded Recovery/i }),
    ).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Evidence Reference"), {
      target: { value: "EV-STRANDED-1" },
    });
    fireEvent.change(screen.getByLabelText("Recovery Notes"), {
      target: { value: "Stranded after dual persistence outage" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Confirm Mark Uncertain/i }));

    await waitFor(() =>
      expect(mockMarkUncertain).toHaveBeenCalledWith("ATT-INP-1", {
        recovery_notes: "Stranded after dual persistence outage",
        evidence_reference: "EV-STRANDED-1",
        external_reference_id: undefined,
      }),
    );
  });
});
