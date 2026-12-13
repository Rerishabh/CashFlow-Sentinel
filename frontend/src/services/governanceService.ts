import { getJson, postJson } from "./apiClient";
import type { PaginatedResponse } from "../types/financial";
import type { AuditEvent, FinanceApproval } from "../types/governance";

export function approveDecision(
  decisionId: string,
  payload: {
    expected_version?: number;
    expected_snapshot_digest?: string;
    reason?: string;
  },
): Promise<FinanceApproval> {
  return postJson<FinanceApproval>(
    `/api/v1/decisions/${encodeURIComponent(decisionId)}/approve`,
    payload,
  );
}

export function rejectDecision(
  decisionId: string,
  payload: {
    expected_version?: number;
    expected_snapshot_digest?: string;
    reason: string;
  },
): Promise<FinanceApproval> {
  return postJson<FinanceApproval>(
    `/api/v1/decisions/${encodeURIComponent(decisionId)}/reject`,
    payload,
  );
}

export function fetchApprovals(
  params?: {
    page?: number;
    page_size?: number;
    decision_id?: string;
    status?: string;
    outcome?: string;
  },
  signal?: AbortSignal,
): Promise<PaginatedResponse<FinanceApproval>> {
  return getJson<PaginatedResponse<FinanceApproval>>(
    "/api/v1/approvals",
    params ? { ...params } : undefined,
    signal,
  );
}

export function fetchAuditEvents(
  params?: {
    page?: number;
    page_size?: number;
    event_type?: string;
    entity_type?: string;
    entity_id?: string;
    outcome?: string;
  },
  signal?: AbortSignal,
): Promise<PaginatedResponse<AuditEvent>> {
  return getJson<PaginatedResponse<AuditEvent>>(
    "/api/v1/audit-events",
    params ? { ...params } : undefined,
    signal,
  );
}
