import base64
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
import secrets

PBKDF2_ALGORITHM = "sha256"
PBKDF2_ITERATIONS = 600_000


class TokenError(Exception):
    """Raised when an access token is invalid, malformed, or expired."""

    def __init__(self, message: str, code: str = "invalid_token") -> None:
        self.message = message
        self.code = code
        super().__init__(message)


@dataclass(frozen=True)
class TokenPayload:
    sub: str
    role: str
    jti: str
    iat: int
    exp: int


def hash_password(password: str) -> str:
    """Hash a plaintext password using PBKDF2-HMAC-SHA256 with a random 16-byte salt."""
    if not password or len(password) < 8:
        raise ValueError("Password must be at least 8 characters long.")
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac(
        PBKDF2_ALGORITHM,
        password.encode("utf-8"),
        salt,
        PBKDF2_ITERATIONS,
    )
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored PBKDF2-HMAC-SHA256 hash."""
    try:
        scheme, iter_str, salt_hex, hash_hex = stored_hash.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
    except (ValueError, TypeError):
        return False

    candidate = hashlib.pbkdf2_hmac(
        PBKDF2_ALGORITHM,
        password.encode("utf-8"),
        salt,
        iterations,
    )
    return hmac.compare_digest(candidate, expected)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + padding)


def create_access_token(
    *,
    user_id: str,
    role: str,
    secret_key: str,
    expires_minutes: int = 60,
) -> tuple[str, str, datetime]:
    """Create a signed HS256 JWT access token and return (token, jti, expires_at)."""
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=expires_minutes)
    jti = secrets.token_hex(16)

    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": user_id,
        "role": role,
        "jti": jti,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }

    header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    signature = hmac.new(secret_key.encode("utf-8"), signing_input, hashlib.sha256).digest()
    token = f"{header_b64}.{payload_b64}.{_b64url_encode(signature)}"
    return token, jti, expires_at


def decode_access_token(token: str, secret_key: str) -> TokenPayload:
    """Verify HS256 signature and expiration, returning TokenPayload."""
    parts = token.split(".")
    if len(parts) != 3:
        raise TokenError("Malformed authentication token.")

    header_b64, payload_b64, sig_b64 = parts
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_sig = hmac.new(secret_key.encode("utf-8"), signing_input, hashlib.sha256).digest()

    try:
        provided_sig = _b64url_decode(sig_b64)
        header_data = json.loads(_b64url_decode(header_b64))
        payload_data = json.loads(_b64url_decode(payload_b64))
    except Exception as exc:
        raise TokenError("Invalid authentication token encoding.") from exc

    if header_data.get("alg") != "HS256":
        raise TokenError("Unsupported token signing algorithm.")

    if not hmac.compare_digest(provided_sig, expected_sig):
        raise TokenError("Invalid token signature.")

    now_ts = int(datetime.now(timezone.utc).timestamp())
    exp = payload_data.get("exp")
    if not isinstance(exp, int) or exp <= now_ts:
        raise TokenError("Authentication token has expired.", code="token_expired")

    sub = payload_data.get("sub")
    role = payload_data.get("role")
    jti = payload_data.get("jti")
    iat = payload_data.get("iat")
    if not all(isinstance(v, str) and v for v in (sub, role, jti)) or not isinstance(iat, int):
        raise TokenError("Token payload is missing required claims.")

    return TokenPayload(sub=sub, role=role, jti=jti, iat=iat, exp=exp)
