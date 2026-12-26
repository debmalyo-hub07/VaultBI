"""Cryptographic password hashing (Argon2id), OTP HMACs, and JWT session tokens."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from pwdlib import PasswordHash

_PASSWORD_HASHER = PasswordHash.recommended()
# Precomputed dummy hash to keep login timing uniform when username/email is unknown.
_DUMMY_HASH = _PASSWORD_HASHER.hash("dummy-timing-guard-password-!2026")
JWT_ALGORITHM = "HS256"


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _PASSWORD_HASHER.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored Argon2id hash."""
    try:
        return _PASSWORD_HASHER.verify(plain_password, password_hash)
    except Exception:
        return False


def dummy_password_check(plain_password: str) -> None:
    """Run constant-work Argon2id check for nonexistent accounts."""
    verify_password(plain_password, _DUMMY_HASH)


def generate_numeric_otp(length: int = 6) -> str:
    """Generate a cryptographically random numeric OTP code."""
    if length < 6 or length > 8:
        raise ValueError("OTP length must be between 6 and 8 digits.")
    upper = 10**length
    return f"{secrets.randbelow(upper):0{length}d}"


def generate_refresh_token() -> str:
    """Generate an opaque high-entropy refresh token."""
    return secrets.token_urlsafe(32)


def hmac_sha256_hex(secret: str, value: str) -> str:
    """Compute keyed HMAC-SHA256 hex digest for OTPs and refresh tokens."""
    return hmac.new(
        secret.encode("utf-8"),
        value.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def constant_time_equals(a: str, b: str) -> bool:
    """Compare two hex/token strings in constant time."""
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def create_access_token(
    *,
    user_id: uuid.UUID,
    tenant_id: uuid.UUID,
    username: str,
    role: str,
    secret_key: str,
    expires_minutes: int = 15,
    session_id: uuid.UUID | None = None,
    portal: str = "user",
) -> str:
    """Mint a signed HS256 JWT bound to user identity, RBAC role, portal, and optional session_id."""
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "tenant_id": str(tenant_id),
        "username": username,
        "role": role,
        "portal": portal,
        "jti": str(uuid.uuid4()),
        "iat": now,
        "exp": now + timedelta(minutes=expires_minutes),
    }
    if session_id is not None:
        payload["sid"] = str(session_id)
    return jwt.encode(payload, secret_key, algorithm=JWT_ALGORITHM)


def decode_access_token(token: str, *, secret_key: str) -> dict[str, Any]:
    """Decode and verify an HS256 JWT access token."""
    return jwt.decode(
        token, secret_key, algorithms=[JWT_ALGORITHM],
        options={"require": ["exp", "iat", "sub", "tenant_id", "portal", "jti"]},
    )
