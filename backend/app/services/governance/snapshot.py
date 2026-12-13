import hashlib
import json
from typing import Any


def build_canonical_snapshot_payload(
    *,
    decision_id: str,
    recommendation_version: int,
    recommended_action: str,
    estimated_amount_paise: int | None,
    currency: str,
    supporting_detection_ids: list[str],
    supporting_evidence: list[str],
) -> dict[str, Any]:
    """Build deterministic canonical dictionary for SHA-256 snapshot hashing.

    Preserves None vs 0 for estimated_amount_paise and sorts list fields.
    """
    return {
        "currency": currency,
        "decision_id": decision_id,
        "estimated_amount_paise": estimated_amount_paise,
        "recommendation_version": recommendation_version,
        "recommended_action": recommended_action,
        "supporting_detection_ids": sorted(supporting_detection_ids),
        "supporting_evidence": sorted(supporting_evidence),
    }


def serialize_canonical_json(payload: dict[str, Any]) -> str:
    """Serialize payload with sorted keys and compact separators."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_snapshot_digest(
    *,
    decision_id: str,
    recommendation_version: int,
    recommended_action: str,
    estimated_amount_paise: int | None,
    currency: str,
    supporting_detection_ids: list[str],
    supporting_evidence: list[str],
) -> str:
    """Compute SHA-256 hex digest over canonical approval-relevant fields."""
    payload = build_canonical_snapshot_payload(
        decision_id=decision_id,
        recommendation_version=recommendation_version,
        recommended_action=recommended_action,
        estimated_amount_paise=estimated_amount_paise,
        currency=currency,
        supporting_detection_ids=supporting_detection_ids,
        supporting_evidence=supporting_evidence,
    )
    canonical = serialize_canonical_json(payload)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
