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

export type ExecutionAttemptStatus =
  | "PENDING"
  | "IN_PROGRESS"
  | "SUCCEEDED"
  | "FAILED"
  | "UNCERTAIN"
  | "RECONCILED_SUCCEEDED"
  | "RECONCILED_FAILED";

export interface ExecutionRecoveryRecord {
  recovery_id: string;
  attempt_id: string;
  intent_id: string;
  organization_id: string;
  external_reference_id: string | null;
  adapter_outcome: string;
  recovery_status:
    | "PENDING_RECONCILIATION"
    | "RESOLVED_SUCCEEDED"
    | "RESOLVED_FAILED";
  persistence_error: string;
  reconciliation_notes: string | null;
  resolved_at: string | null;
  created_at: string;
}

export interface ExecutionAttempt {
  attempt_id: string;
  intent_id: string;
  decision_id: string;
  idempotency_key: string;
  recommendation_version: number;
  snapshot_digest: string;
  intent_status_at_start: string;
  action_type: string;
  amount_paise: number | null;
  currency: string;
  sandbox_mode: boolean;
  status: ExecutionAttemptStatus;
  external_reference_id: string | null;
  initiated_by_role: string | null;
  outcome_notes: string | null;
  error_message: string | null;
  reconciliation_notes: string | null;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
  recovery_records: ExecutionRecoveryRecord[];
}
