import { getJson, postJson } from "./apiClient";

export interface ZohoConnectionStatus {
  integration_enabled: boolean;
  region: string | null;
  accounts_url: string | null;
  books_api_base_url: string | null;
  credentials_configured: boolean;
  missing_fields: string[];
  configuration_state: "disabled" | "incomplete" | "configured";
  authentication_state: "not_checked" | "authenticated" | "reconnect_required";
  connection_state: "disabled" | "not_configured" | "ready" | "reconnect_required";
  message: string;
}

export interface ZohoDiscrepancy {
  record_type: string;
  local_identifier: string | null;
  zoho_identifier: string | null;
  category: string;
  local_value: string | null;
  zoho_value: string | null;
  amount_difference_paise: number | null;
  explanation: string;
  verification_status: string;
}

export interface ZohoReconciliationSummary {
  run_reference: string | null;
  fetch_status: "success" | "partial" | "failed" | "not_run";
  reconciliation_status: "completed" | "partial" | "failed" | "not_run";
  authentication_state: "authenticated" | "not_checked" | "reconnect_required";
  pages_fetched: number;
  record_counts: Record<string, number>;
  discrepancy_count: number;
  error_summary: string | null;
  last_successful_run_reference: string | null;
  last_successful_at: string | null;
  executed_at: string | null;
  discrepancies: ZohoDiscrepancy[];
}

export interface ZohoSyncCheckpoint {
  organization_id: string;
  entity_type: string;
  last_successful_cursor: string | null;
  last_attempted_cursor: string | null;
  fetch_status: "success" | "partial" | "failed" | "not_run";
  pages_fetched: number;
  records_fetched: number;
  error_summary: string | null;
  last_attempted_at: string | null;
  last_successful_at: string | null;
}

export interface ZohoSyncRunResponse {
  checkpoints: ZohoSyncCheckpoint[];
  reconciliation: ZohoReconciliationSummary;
  mappings_created: number;
  mappings_updated: number;
  mappings_unchanged: number;
}

export function fetchZohoStatus(signal?: AbortSignal): Promise<ZohoConnectionStatus> {
  return getJson<ZohoConnectionStatus>("/api/v1/integrations/zoho/status", undefined, signal);
}

export function fetchZohoReconciliation(
  signal?: AbortSignal,
): Promise<ZohoReconciliationSummary> {
  return getJson<ZohoReconciliationSummary>(
    "/api/v1/integrations/zoho/books/reconciliation",
    undefined,
    signal,
  );
}

export function runZohoReconciliation(
  signal?: AbortSignal,
): Promise<ZohoReconciliationSummary> {
  return postJson<ZohoReconciliationSummary>(
    "/api/v1/integrations/zoho/books/reconciliation/run",
    {},
    signal,
  );
}

export function fetchZohoCheckpoints(
  signal?: AbortSignal,
): Promise<ZohoSyncCheckpoint[]> {
  return getJson<ZohoSyncCheckpoint[]>(
    "/api/v1/integrations/zoho/books/sync/checkpoints",
    undefined,
    signal,
  );
}

export function runZohoIncrementalSync(
  signal?: AbortSignal,
): Promise<ZohoSyncRunResponse> {
  return postJson<ZohoSyncRunResponse>(
    "/api/v1/integrations/zoho/books/sync/run",
    {},
    signal,
  );
}

export function fetchZohoReconciliationHistory(
  params?: { page?: number; page_size?: number },
  signal?: AbortSignal,
): Promise<{ items: ZohoReconciliationSummary[]; total: number }> {
  return getJson<{ items: ZohoReconciliationSummary[]; total: number }>(
    "/api/v1/integrations/zoho/books/reconciliation/history",
    params ? { ...params } : undefined,
    signal,
  );
}
