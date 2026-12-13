export interface ZiaClaim {
  statement: string;
  verified: boolean;
  referenced_ids: string[];
  referenced_amounts_paise: number[];
}

export interface ZiaInsight {
  insight_id: string;
  target_type: "investigation" | "decision_recommendation";
  target_id: string;
  investigation_id: string;
  decision_id: string | null;
  recommendation_version: number | null;
  snapshot_digest: string | null;
  validation_id: string | null;
  validation_outcome: string | null;
  provider_name: string;
  narrative: string;
  validated_claims: ZiaClaim[];
  rejected_claims_count: number;
  referenced_ids: string[];
  referenced_amounts_paise: number[];
  grounding_status: "GROUNDED" | "GROUNDED_WITH_UNVERIFIED_GAPS";
  advisory_only: boolean;
  is_current: boolean;
  is_stale: boolean;
  generated_at: string;
}
