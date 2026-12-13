import type { SupportedCurrency } from "./financial";

export interface FinanceApproval {
  approval_reference: string;
  decision_id: string;
  investigation_id: string;
  reviewer_role: string;
  reviewer_email: string | null;
  outcome: "approved" | "rejected";
  reason: string | null;
  approved_amount_paise: number | null;
  currency: SupportedCurrency;
  recommendation_version: number;
  snapshot_digest: string;
  status: "active" | "invalidated" | "superseded";
  is_valid: boolean;
  validity_reasons: string[];
  is_stale: boolean;
  decision_status: string;
  created_at: string;
}

export interface AuditEvent {
  event_id: string;
  actor_role: string | null;
  actor_email: string | null;
  event_type: string;
  entity_type: string;
  entity_id: string;
  outcome: "allowed" | "denied" | "recorded";
  details_json: Record<string, unknown>;
  summary: string;
  created_at: string;
}
