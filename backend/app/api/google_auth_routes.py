"""Google sign-in and first-password setup for the user workspace."""

from __future__ import annotations

from typing import Literal

import psycopg
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from app.api.auth_routes import (
    _assert_no_active_portal_session,
    _browser_binding,
    _extract_session_id_from_cookie,
    _resolve_portal_user,
    _set_auth_cookies,
    get_db_conn, get_otp_sender_dep,
    get_settings_dep,
)
from app.auth.workspace_invites import pending_notifications
from app.auth.google_accounts import (
    confirm_google_link,
    google_account_status,
    google_user_session,
    link_google_identity,
    set_initial_google_password,
)
from app.auth.google_identity import PROOF_TTL, exchange_google_code, read_browser_proof, sign_browser_proof, start_authorization
from app.auth.security import constant_time_equals
from app.auth.service import AuthenticatedUser, AuthServiceError
from app.config import Settings

router = APIRouter(prefix="/api/v1/auth/google", tags=["google-sign-in"])
_OAUTH_COOKIE = "vaultbi_google_oauth"
_PASSWORD_COOKIE = "vaultbi_google_password"


class GoogleStart(BaseModel):
    intent: Literal["login", "signup", "link", "password"]
    current_password: str = Field(default="", max_length=128)


class NewPassword(BaseModel):
    password: str = Field(min_length=10, max_length=128)


class GoogleCallback(BaseModel):
    state: str = ""
    code: str = ""
    error: str = ""


def _secure(settings: Settings) -> bool:
    return settings.cookie_secure or settings.app_public_origin.startswith("https://")


def _require_enabled(settings: Settings) -> None:
    if not settings.google_sign_in_enabled:
        raise HTTPException(404, "Google sign-in is unavailable.")


def _workspace_actor(
    request: Request, conn: psycopg.Connection, settings: Settings,
) -> tuple[AuthenticatedUser, dict[str, str]]:
    session = _extract_session_id_from_cookie(request, settings, portal="user")
    if session is None:
        raise HTTPException(401, "Sign in to your workspace first.")
    user = _resolve_portal_user(request, conn, settings, expected_portal="user")
    return user, {"user": str(user.user_id), "session": str(session)}


def _redirect(path: str, settings: Settings) -> RedirectResponse:
    response = RedirectResponse(path, status_code=303, headers={"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"})
    response.delete_cookie(_OAUTH_COOKIE, secure=_secure(settings), httponly=True, samesite="lax")
    return response


def _password_proof(request: Request, settings: Settings, binding: dict[str, str]) -> str:
    claims = read_browser_proof(settings, "password", request.cookies.get(_PASSWORD_COOKIE))
    subject = claims.get("google_subject")
    if not isinstance(subject, str) or any(claims.get(key) != value for key, value in binding.items()):
        raise AuthServiceError(403, "Confirm your Google account to set a password.")
    return subject


@router.get("/status")
def google_status(settings: Settings = Depends(get_settings_dep)) -> dict[str, bool]:
    return {"enabled": settings.google_sign_in_enabled}


@router.get("/account")
def google_account(
    request: Request, conn: psycopg.Connection = Depends(get_db_conn), settings: Settings = Depends(get_settings_dep),
) -> dict[str, bool]:
    if not settings.google_sign_in_enabled:
        return {"enabled": False, "linked": False, "has_password": False, "password_ready": False}
    user, binding = _workspace_actor(request, conn, settings)
    subject, password_hash = google_account_status(conn, user)
    try:
        password_ready = password_hash is None and _password_proof(request, settings, binding) == subject
    except AuthServiceError:
        password_ready = False
    return {"enabled": True, "linked": subject is not None, "has_password": password_hash is not None, "password_ready": password_ready}


@router.post("/start")
def google_start(
    body: GoogleStart, request: Request, response: Response,
    conn: psycopg.Connection = Depends(get_db_conn), settings: Settings = Depends(get_settings_dep),
) -> dict[str, str]:
    _require_enabled(settings)
    context = {"intent": body.intent, "tenant": str(settings.default_tenant_id)}
    if body.intent in {"link", "password"}:
        user, binding = _workspace_actor(request, conn, settings)
        context.update(binding)
        if body.intent == "link":
            confirm_google_link(conn, user, body.current_password)
        else:
            subject, password_hash = google_account_status(conn, user)
            if subject is None or password_hash is not None:
                raise AuthServiceError(409, "This account cannot set an initial password.")
            response.delete_cookie(_PASSWORD_COOKIE, secure=_secure(settings), httponly=True, samesite="lax")
    else:
        _assert_no_active_portal_session(request, conn, settings)
    url, proof = start_authorization(settings, context)
    response.set_cookie(_OAUTH_COOKIE, proof, max_age=PROOF_TTL, secure=_secure(settings), httponly=True, samesite="lax")
    return {"url": url}


@router.post("/callback")
def google_callback(
    body: GoogleCallback, request: Request, tasks: BackgroundTasks, sender=Depends(get_otp_sender_dep),
    conn: psycopg.Connection = Depends(get_db_conn), settings: Settings = Depends(get_settings_dep),
) -> RedirectResponse:
    fallback = "/login"
    try:
        _require_enabled(settings)
        oauth = read_browser_proof(settings, "oauth", request.cookies.get(_OAUTH_COOKIE))
        if (len(body.state) > 128 or not constant_time_equals(body.state, oauth["state"])
            or oauth["tenant"] != str(settings.default_tenant_id)):
            return _redirect("/login?google=failed", settings)

        intent = oauth["intent"]
        if intent in {"link", "password"}:
            fallback = "/profile"
        elif intent == "signup":
            fallback = "/signup"
        if body.error or not body.code or len(body.code) > 4096:
            return _redirect(f"{fallback}?google=failed", settings)

        if intent in {"link", "password"}:
            user, binding = _workspace_actor(request, conn, settings)
            if any(oauth.get(key) != value for key, value in binding.items()):
                return _redirect("/profile?google=failed", settings)
            identity = exchange_google_code(settings, body.code, oauth["verifier"], oauth["nonce"])
            if intent == "link":
                link_google_identity(conn, user, identity)
                return _redirect("/profile?google=linked", settings)

            subject, password_hash = google_account_status(conn, user)
            if password_hash is not None or subject != identity.subject:
                return _redirect("/profile?google=failed", settings)
            proof = sign_browser_proof(settings, "password", {**binding, "google_subject": subject})
            response = _redirect("/profile", settings)
            response.set_cookie(_PASSWORD_COOKIE, proof, max_age=PROOF_TTL, secure=_secure(settings), httponly=True, samesite="lax")
            return response

        if intent not in {"login", "signup"}:
            return _redirect("/login?google=failed", settings)
        _assert_no_active_portal_session(request, conn, settings)
        identity = exchange_google_code(settings, body.code, oauth["verifier"], oauth["nonce"])
        tokens = google_user_session(
            conn, settings, identity, signup=intent == "signup", browser_binding=_browser_binding(request, settings),
            on_signup=lambda address: pending_notifications(conn, settings, sender, tasks, address),
        )
        if tokens is None:
            conn.commit()
            return _redirect("/login?google=pending", settings)
        response = _redirect("/workspace", settings)
        _set_auth_cookies(response, tokens, settings)
        return response
    except (AuthServiceError, HTTPException) as exc:
        if fallback == "/signup" and exc.status_code == 403 and settings.workspace_invite_only:
            return _redirect("/signup?google=invitation", settings)
        result = "account" if fallback != "/profile" and exc.status_code == 409 else "failed"
        return _redirect(f"{fallback}?google={result}", settings)


@router.post("/password")
def google_set_password(
    body: NewPassword, request: Request, response: Response,
    conn: psycopg.Connection = Depends(get_db_conn), settings: Settings = Depends(get_settings_dep),
) -> dict[str, str]:
    _require_enabled(settings)
    user, binding = _workspace_actor(request, conn, settings)
    subject = _password_proof(request, settings, binding)
    set_initial_google_password(conn, user, subject, body.password)
    response.delete_cookie(_PASSWORD_COOKIE, secure=_secure(settings), httponly=True, samesite="lax")
    return {"status": "password_set"}
