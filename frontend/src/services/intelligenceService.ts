import { getJson, postJson } from "./apiClient";
import type { PaginatedResponse } from "../types/financial";
import type {
  DetectionResult,
  IntelligenceSummary,
  ScanResponse,
} from "../types/intelligence";

export function runIntelligenceScan(
  options?: { as_of_date?: string; rule_codes?: string[] },
  signal?: AbortSignal,
): Promise<ScanResponse> {
  return postJson<ScanResponse>("/api/v1/intelligence/scan", options ?? {}, signal);
}

export function fetchIntelligenceResults(
  params?: { page?: number; page_size?: number; rule_code?: string; severity?: string },
  signal?: AbortSignal,
): Promise<PaginatedResponse<DetectionResult>> {
  return getJson<PaginatedResponse<DetectionResult>>(
    "/api/v1/intelligence/results",
    params ? { ...params } : undefined,
    signal,
  );
}

export function fetchIntelligenceSummary(
  signal?: AbortSignal,
): Promise<IntelligenceSummary> {
  return getJson<IntelligenceSummary>("/api/v1/intelligence/summary", undefined, signal);
}
