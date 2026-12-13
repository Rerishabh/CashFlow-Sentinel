import { getJson, postJson } from "./apiClient";
import type { PaginatedResponse } from "../types/financial";
import type { ZiaInsight } from "../types/zia";

export function explainInvestigation(investigationId: string): Promise<ZiaInsight> {
  return postJson<ZiaInsight>(
    `/api/v1/zia/investigations/${encodeURIComponent(investigationId)}/explain`,
    {},
  );
}

export function explainDecision(decisionId: string): Promise<ZiaInsight> {
  return postJson<ZiaInsight>(
    `/api/v1/zia/decisions/${encodeURIComponent(decisionId)}/explain`,
    {},
  );
}

export function fetchZiaInsights(
  params?: {
    page?: number;
    page_size?: number;
    target_type?: string;
    target_id?: string;
    current_only?: boolean;
  },
  signal?: AbortSignal,
): Promise<PaginatedResponse<ZiaInsight>> {
  return getJson<PaginatedResponse<ZiaInsight>>(
    "/api/v1/zia/insights",
    params ? { ...params } : undefined,
    signal,
  );
}
