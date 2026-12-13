import type { SupportedCurrency } from "./financial";

export type SeverityLevel = "critical" | "high" | "medium" | "low";

export interface ScanRun {
  id: number;
  scan_reference: string;
  rules_executed: string[];
  as_of_date: string;
  total_findings: number;
  new_findings_count: number;
  updated_findings_count: number;
  status: string;
  executed_at: string;
}

export interface DetectionResult {
  detection_id: string;
  rule_code: string;
  case_reference: string | null;
  invoice_reference: string | null;
  severity: SeverityLevel;
  title: string;
  description: string;
  detected_amount_paise: number;
  currency: SupportedCurrency;
  evidence_references: string[];
  confidence: string;
  recommended_action: string;
  detected_at: string;
}

export interface ScanResponse {
  scan_run: ScanRun;
  results: DetectionResult[];
}

export interface IntelligenceSummary {
  total_findings: number;
  total_detected_amount_paise: number;
  currency: SupportedCurrency;
  by_severity: Record<string, number>;
  by_rule: Record<string, number>;
  latest_scan: ScanRun | null;
}
