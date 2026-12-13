import { getJson, postJson } from "./apiClient";
import type { PaginatedResponse } from "../types/financial";
import type {
  CatalystValidation,
  ValidationRunResponse,
  ValidationSummary,
} from "../types/validation";

export function runCatalystValidations(
  decisionIds?: string[],
  signal?: AbortSignal,
): Promise<ValidationRunResponse> {
  return postJson<ValidationRunResponse>(
    "/api/v1/validations/run",
    decisionIds ? { decision_ids: decisionIds } : {},
    signal,
  );
}

export function fetchValidations(
  params?: {
    page?: number;
    page_size?: number;
    validation_outcome?: string;
    risk_level?: string;
    current_only?: boolean;
  },
  signal?: AbortSignal,
): Promise<PaginatedResponse<CatalystValidation>> {
  return getJson<PaginatedResponse<CatalystValidation>>(
    "/api/v1/validations",
    params ? { ...params } : undefined,
    signal,
  );
}

export function fetchValidationSummary(
  signal?: AbortSignal,
): Promise<ValidationSummary> {
  return getJson<ValidationSummary>("/api/v1/validations/summary", undefined, signal);
}
