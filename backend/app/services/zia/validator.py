from dataclasses import dataclass
import re

from app.services.zia.types import GroundedContext, ProviderOutput, ZiaClaim

_KNOWN_ID_PATTERN = re.compile(
    r"\b(?:INVST|DEC|DET|INV|PAY|DSP|CN|REF|EVD|CASE|CUST|APR|VAL|USR)-[A-Z0-9_-]+\b"
)


@dataclass(frozen=True)
class ValidatedZiaResult:
    narrative: str
    validated_claims: list[ZiaClaim]
    rejected_claims_count: int
    referenced_ids: list[str]
    referenced_amounts_paise: list[int]
    grounding_status: str  # "GROUNDED" | "GROUNDED_WITH_UNVERIFIED_GAPS"


def validate_provider_output(
    output: ProviderOutput,
    context: GroundedContext,
) -> ValidatedZiaResult:
    """Strictly validate all claims, IDs, and amounts against GroundedContext.

    Any claim referencing an unknown ID or ungrounded integer paise amount is
    stripped/rejected. Any fabricated record IDs in narrative are neutralized.
    """
    validated_claims: list[ZiaClaim] = []
    rejected_count = 0
    valid_id_set: set[str] = set()
    valid_amt_set: set[int] = set()

    for claim in output.claims:
        ids_ok = all(ref_id in context.allowed_ids for ref_id in claim.referenced_ids)
        amts_ok = all(amt in context.allowed_amounts_paise for amt in claim.referenced_amounts_paise)

        # Also scan statement text for any inline record IDs not in allowed_ids
        inline_ids = _KNOWN_ID_PATTERN.findall(claim.statement)
        inline_ok = all(ref_id in context.allowed_ids for ref_id in inline_ids)

        if not (ids_ok and amts_ok and inline_ok):
            rejected_count += 1
            continue

        # Enforce unverified flag if evidence or amount is missing
        is_verified = claim.verified
        if context.has_missing_evidence or (
            context.target_type == "decision_recommendation"
            and context.estimated_amount_paise is None
        ):
            is_verified = False

        validated_claims.append(
            ZiaClaim(
                statement=claim.statement,
                verified=is_verified,
                referenced_ids=sorted(set(claim.referenced_ids)),
                referenced_amounts_paise=sorted(set(claim.referenced_amounts_paise)),
            )
        )
        valid_id_set.update(claim.referenced_ids)
        valid_amt_set.update(claim.referenced_amounts_paise)

    # Neutralize any ungrounded IDs in narrative text
    def _replace_unknown_id(match: re.Match[str]) -> str:
        token = match.group(0)
        if token in context.allowed_ids:
            valid_id_set.add(token)
            return token
        return "[UNGROUNDED_REF_REMOVED]"

    safe_narrative = _KNOWN_ID_PATTERN.sub(_replace_unknown_id, output.narrative).strip()
    if rejected_count > 0 or not safe_narrative:
        if validated_claims:
            safe_narrative = " ".join(c.statement for c in validated_claims)
        else:
            safe_narrative = (
                f"Advisory summary for {context.target_id}: no verified claims could be "
                "established beyond the grounded database records."
            )

    has_gaps = (
        context.has_missing_evidence
        or context.estimated_amount_paise is None
        or any(not c.verified for c in validated_claims)
        or rejected_count > 0
    )
    grounding_status = "GROUNDED_WITH_UNVERIFIED_GAPS" if has_gaps else "GROUNDED"

    return ValidatedZiaResult(
        narrative=safe_narrative,
        validated_claims=validated_claims,
        rejected_claims_count=rejected_count,
        referenced_ids=sorted(valid_id_set),
        referenced_amounts_paise=sorted(valid_amt_set),
        grounding_status=grounding_status,
    )
