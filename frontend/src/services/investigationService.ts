import { getJson, postJson } from "./apiClient";
import type { PaginatedResponse } from "../types/financial";
import type {
  DecisionRecommendation,
  Investigation,
  InvestigationRunResponse,
  InvestigationSummary,
} from "../types/investigation";

export function runInvestigations(signal?: AbortSignal): Promise<InvestigationRunResponse> {
  return postJson<InvestigationRunResponse>("/api/v1/investigations/run", undefined, signal);
}

export function fetchInvestigations(
  params?: { page?: number; page_size?: number; investigation_status?: string; priority?: string },
  signal?: AbortSignal,
): Promise<PaginatedResponse<Investigation>> {
  return getJson<PaginatedResponse<Investigation>>(
    "/api/v1/investigations",
    params ? { ...params } : undefined,
    signal,
  );
}

export function fetchInvestigationSummary(
  signal?: AbortSignal,
): Promise<InvestigationSummary> {
  return getJson<InvestigationSummary>("/api/v1/investigations/summary", undefined, signal);
}

export function fetchDecisions(
  params?: {
    page?: number;
    page_size?: number;
    decision_status?: string;
    risk_level?: string;
    recommended_action?: string;
  },
  signal?: AbortSignal,
): Promise<PaginatedResponse<DecisionRecommendation>> {
  return getJson<PaginatedResponse<DecisionRecommendation>>(
    "/api/v1/decisions",
    params ? { ...params } : undefined,
    signal,
  );
}
