export type ExecutionIntentStatus =
  | "BLOCKED"
  | "READY_FOR_EXECUTION"
  | "STALE_INVALIDATED"
  | "CANCELLED";

export interface ExecutionIntent {
  intent_id: string;
  decision_id: string;
  investigation_id: string;
  approval_reference: string | null;
  validation_id: string | null;
  recommendation_version: number;
  snapshot_digest: string;
  action_type: string;
  amount_paise: number | null;
  currency: string;
  idempotency_key: string;
  status: ExecutionIntentStatus;
  blocking_reasons: string[];
  preflight_checks: Record<string, boolean>;
  prepared_at: string;
  updated_at: string;
  invalidated_at: string | null;
  invalidation_reason: string | null;
}

export interface ExecutionPrepareResponse {
  prepared_count: number;
  ready_count: number;
  blocked_count: number;
  stale_invalidated_count: number;
  intents: ExecutionIntent[];
}
