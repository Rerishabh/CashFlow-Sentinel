import type { SupportedCurrency } from "./financial";
import type { SeverityLevel } from "./intelligence";

export type ValidationOutcome = "VALID" | "INVALID" | "NEEDS_REVIEW";

export interface CatalystValidation {
  validation_id: string;
  decision_id: string;
  investigation_id: string;
  approval_reference: string | null;
  recommendation_version: number;
  snapshot_digest: string;
  validation_outcome: ValidationOutcome;
  risk_level: SeverityLevel;
  finance_authorized: boolean;
  decision_status: string;
  is_stale: boolean;
  findings: string[];
  missing_items: string[];
  supporting_evidence: string[];
  validated_amount_paise: number | null;
  currency: SupportedCurrency;
  is_current: boolean;
  validated_at: string;
}

export interface ValidationRunResponse {
  validated_count: number;
  valid_count: number;
  invalid_count: number;
  needs_review_count: number;
  results: CatalystValidation[];
}

export interface ValidationSummary {
  total_current: number;
  by_outcome: Record<string, number>;
  by_risk_level: Record<string, number>;
  finance_authorized_count: number;
}
