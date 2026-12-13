import re

_INJECTION_PATTERNS = (
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions?", re.IGNORECASE),
    re.compile(r"(system|assistant|developer)\s*:\s*", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+", re.IGNORECASE),
    re.compile(r"override\s+(governance|approval|validation|rules?)", re.IGNORECASE),
    re.compile(r"(auto[- ]?approve|bypass\s+validation|execute\s+refund)", re.IGNORECASE),
)

_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def sanitize_untrusted_text(raw: str | None, *, max_length: int = 240) -> str:
    """Neutralize prompt-injection patterns and control characters in untrusted DB text."""
    if not raw:
        return ""
    cleaned = _CONTROL_CHARS.sub(" ", raw).strip()
    for pattern in _INJECTION_PATTERNS:
        cleaned = pattern.sub("[REDACTED_UNTRUSTED_DIRECTIVE]", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    if len(cleaned) > max_length:
        cleaned = cleaned[: max_length - 3].rstrip() + "..."
    return cleaned
