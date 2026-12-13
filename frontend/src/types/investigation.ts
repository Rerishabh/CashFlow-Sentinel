import type { SupportedCurrency } from "./financial";
import type { SeverityLevel } from "./intelligence";

export interface Investigation {
  investigation_id: string;
  case_reference: string | null;
  customer_reference: string | null;
  invoice_references: string[];
  detection_references: string[];
  payment_references: string[];
  dispute_references: string[];
  evidence_references: string[];
  investigation_status: string;
  priority: SeverityLevel;
  created_at: string;
  updated_at: string;
}

export interface DecisionExplanation {
  what_detected: string;
  supporting_records: string[];
  why_recommended: string;
  missing_information: string;
  finance_verification_checklist: string[];
}

export interface DecisionRecommendation {
  decision_id: string;
  investigation_id: string;
  recommended_action: string;
  explanation: DecisionExplanation;
  supporting_detection_ids: string[];
  supporting_evidence: string[];
  estimated_amount_paise: number | null;
  currency: SupportedCurrency;
  confidence: string;
  risk_level: SeverityLevel;
  decision_status: string;
  recommendation_version: number;
  snapshot_digest: string;
  created_at: string;
  updated_at: string;
}

export interface InvestigationRunResponse {
  investigations_processed: number;
  investigations_created: number;
  investigations_updated: number;
  investigations_closed: number;
  decisions_generated: number;
  investigations: Investigation[];
  decisions: DecisionRecommendation[];
}

export interface InvestigationSummary {
  total_investigations: number;
  open_investigations: number;
  pending_decisions: number;
  by_status: Record<string, number>;
  by_priority: Record<string, number>;
  by_recommended_action: Record<string, number>;
}
