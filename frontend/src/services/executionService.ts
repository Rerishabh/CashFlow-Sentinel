import { getJson, postJson } from "./apiClient";
import type { PaginatedResponse } from "../types/financial";
import type { ExecutionIntent, ExecutionPrepareResponse } from "../types/execution";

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
