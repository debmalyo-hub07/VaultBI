"""Confidential OpenID Connect code exchange with Google."""

from __future__ import annotations

import base64
import hashlib
import secrets
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt

from app.auth.security import constant_time_equals, hmac_sha256_hex
from app.auth.service import AuthServiceError
from app.config import Settings

CALLBACK_PATH = "/api/proxy/auth/google/callback"
PROOF_TTL = 300
_GOOGLE_KEYS = jwt.PyJWKClient("https://www.googleapis.com/oauth2/v3/certs", timeout=5)


@dataclass(frozen=True)
class GoogleIdentity:
    subject: str
    email: str


def _proof_key(settings: Settings, purpose: str) -> str:
    return hmac_sha256_hex(settings.google_sign_in_client_secret, f"vaultbi-google:{purpose}:{settings.jwt_secret_key}")


def sign_browser_proof(settings: Settings, purpose: str, claims: dict[str, Any]) -> str:
    now = int(time.time())
    return jwt.encode({**claims, "iat": now, "exp": now + PROOF_TTL}, _proof_key(settings, purpose), algorithm="HS256")


def read_browser_proof(settings: Settings, purpose: str, token: str | None) -> dict[str, Any]:
    if not token:
        raise AuthServiceError(400, "Start the Google verification again.")
    try:
        return jwt.decode(token, _proof_key(settings, purpose), algorithms=["HS256"], options={"require": ["iat", "exp"]})
    except jwt.PyJWTError as exc:
        raise AuthServiceError(400, "Start the Google verification again.") from exc


def start_authorization(settings: Settings, context: dict[str, Any]) -> tuple[str, str]:
    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
    query = urlencode({
        "client_id": settings.google_sign_in_client_id,
        "redirect_uri": settings.app_public_origin + CALLBACK_PATH,
        "response_type": "code",
        "scope": "openid email",
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "prompt": "select_account",
    })
    proof = sign_browser_proof(settings, "oauth", {**context, "state": state, "nonce": nonce, "verifier": verifier})
    return f"https://accounts.google.com/o/oauth2/v2/auth?{query}", proof


def exchange_google_code(settings: Settings, code: str, verifier: str, nonce: str) -> GoogleIdentity:
    try:
        response = httpx.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": code,
                "client_id": settings.google_sign_in_client_id,
                "client_secret": settings.google_sign_in_client_secret,
                "redirect_uri": settings.app_public_origin + CALLBACK_PATH,
                "grant_type": "authorization_code",
                "code_verifier": verifier,
            },
            timeout=8.0,
            follow_redirects=False,
        )
        response.raise_for_status()
        token = response.json()["id_token"]
        if not isinstance(token, str) or len(token) > 16384:
            raise ValueError("Invalid identity token")
        key = _GOOGLE_KEYS.get_signing_key_from_jwt(token).key
        claims = jwt.decode(
            token, key, algorithms=["RS256"], audience=settings.google_sign_in_client_id,
            issuer=("https://accounts.google.com", "accounts.google.com"),
            options={"require": ["sub", "aud", "iss", "exp", "iat", "nonce", "email", "email_verified"], "strict_aud": True},
        )
    except (httpx.HTTPError, jwt.PyJWTError, KeyError, TypeError, ValueError) as exc:
        raise AuthServiceError(400, "Google sign-in could not be verified.") from exc

    subject, email, actual_nonce = claims["sub"], claims["email"], claims["nonce"]
    if (
        not isinstance(subject, str) or not 1 <= len(subject) <= 255
        or not isinstance(email, str) or not 5 <= len(email) <= 254 or "@" not in email
        or claims["email_verified"] is not True
        or not (email.lower().endswith("@gmail.com") or isinstance(claims.get("hd"), str) and claims["hd"])
        or not isinstance(actual_nonce, str) or not constant_time_equals(actual_nonce, nonce)
        or claims.get("azp", settings.google_sign_in_client_id) != settings.google_sign_in_client_id
    ):
        raise AuthServiceError(400, "Google sign-in could not be verified.")
    return GoogleIdentity(subject, email.lower())
