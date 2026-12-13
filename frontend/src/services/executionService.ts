import { getJson, postJson } from "./apiClient";
import type { PaginatedResponse } from "../types/financial";
import type {
  ExecutionAttempt,
  ExecutionIntent,
  ExecutionPrepareResponse,
} from "../types/execution";

export function prepareExecutionIntents(
  decisionIds?: string[],
  signal?: AbortSignal,
): Promise<ExecutionPrepareResponse> {
  return postJson<ExecutionPrepareResponse>(
    "/api/v1/execution-intents/prepare",
    decisionIds ? { decision_ids: decisionIds } : {},
    signal,
  );
}

export function fetchExecutionIntents(
  params?: {
    page?: number;
    page_size?: number;
    status?: string;
    decision_id?: string;
  },
  signal?: AbortSignal,
): Promise<PaginatedResponse<ExecutionIntent>> {
  return getJson<PaginatedResponse<ExecutionIntent>>(
    "/api/v1/execution-intents",
    params ? { ...params } : undefined,
    signal,
  );
}

export function fetchExecutionAttempts(
  params?: {
    page?: number;
    page_size?: number;
    status?: string;
    decision_id?: string;
    intent_id?: string;
  },
  signal?: AbortSignal,
): Promise<PaginatedResponse<ExecutionAttempt>> {
  return getJson<PaginatedResponse<ExecutionAttempt>>(
    "/api/v1/executions",
    params ? { ...params } : undefined,
    signal,
  );
}

export function dispatchSandboxExecution(
  payload: {
    intent_id: string;
    recommendation_version: number;
    snapshot_digest: string;
  },
  signal?: AbortSignal,
): Promise<ExecutionAttempt> {
  return postJson<ExecutionAttempt>("/api/v1/executions/dispatch", payload, signal);
}

export function reconcileExecutionAttempt(
  attemptId: string,
  payload: {
    target_status: "RECONCILED_SUCCEEDED" | "RECONCILED_FAILED";
    reconciliation_notes: string;
    external_reference_id?: string;
  },
  signal?: AbortSignal,
): Promise<ExecutionAttempt> {
  return postJson<ExecutionAttempt>(
    `/api/v1/executions/${encodeURIComponent(attemptId)}/reconcile`,
    payload,
    signal,
  );
}

export function markExecutionAttemptUncertain(
  attemptId: string,
  payload: {
    recovery_notes: string;
    evidence_reference: string;
    external_reference_id?: string;
  },
  signal?: AbortSignal,
): Promise<ExecutionAttempt> {
  return postJson<ExecutionAttempt>(
    `/api/v1/executions/${encodeURIComponent(attemptId)}/mark-uncertain`,
    payload,
    signal,
  );
}
