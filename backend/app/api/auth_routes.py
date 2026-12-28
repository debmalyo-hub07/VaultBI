"""FastAPI Auth, 1-Time Email OTP, HttpOnly JWT Cookies, and Admin RBAC Routes."""

from __future__ import annotations

import asyncio
import math
import threading
import time
import uuid
from collections import OrderedDict, deque
from contextlib import ExitStack
from dataclasses import replace
from typing import Any, AsyncIterator, Callable, Literal

import httpx
import jwt
import psycopg
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from fastapi.concurrency import contextmanager_in_threadpool
from psycopg_pool import PoolTimeout
from pydantic import AwareDatetime, BaseModel, EmailStr, Field

from app.metrics import Service, http_service, measure
from app.auth import access_history, admin_security, passwords, workspace_invites
from app.auth.account_access import (
    change_membership, confirm_admin_password,
    accept_admin_invitation, account_profile, admin_invitation_details, issue_admin_invitation,
    list_admin_invitations, remove_admin_access, revoke_admin_invitation,
)
from app.auth.email_otp import EmailDeliveryError, EmailOtpSender, get_email_otp_sender
from app.auth.rbac import AppRole, get_role_capability
from app.auth.role_approval import approve_role_change, issue_role_approval
from app.auth.security import decode_access_token, hmac_sha256_hex
from app.auth.service import (
    AuthenticatedUser,
    AuthServiceError,
    SessionTokens,
    authenticate_user,
    email_for_verification,
    get_active_user_by_id,
    get_user_dashboard_for_admin,
    has_any_admin,
    is_session_active,
    list_users_for_admin,
    logout_user_session,
    refresh_user_session,
    resend_email_otp,
    signup_user,
    touch_session,
    verify_email_otp,
)
from app.config import Settings, get_settings
from app.db.connection import connect_runtime

router = APIRouter(prefix="/api/v1", tags=["auth-and-rbac"])


def get_settings_dep() -> Settings:
    return get_settings()


def get_otp_sender_dep(settings: Settings = Depends(get_settings_dep)) -> EmailOtpSender:
    return get_email_otp_sender(settings)


async def checkout_runtime(
    request: Request, scope: ExitStack, validate: Callable[[psycopg.Connection], None] | None = None,
) -> psycopg.Connection:
    service = Service.DIAGNOSTICS_CHECKOUT if http_service(request.scope) == Service.DIAGNOSTICS else Service.CHECKOUT
    with measure(service):
        return await _checkout_runtime(request, scope, validate)


async def _checkout_runtime(request: Request, scope: ExitStack, validate) -> psycopg.Connection:
    """Wait asynchronously so database borrowers can still run their sync dependencies."""
    pool = request.state.runtime_pool
    slots = request.state.checkout_slots
    loop = asyncio.get_running_loop()
    deadline = loop.time() + pool.timeout
    try:
        async with asyncio.timeout_at(deadline):
            await slots.acquire(getattr(request.state, "admitted_workspace", None))
    except TimeoutError as exc:
        raise PoolTimeout("Runtime checkout timed out") from exc

    def checkout():
        with ExitStack() as lease:
            conn = lease.enter_context(connect_runtime(pool, timeout=max(.001, deadline - loop.time())))
            if validate is not None:
                validate(conn)
            return conn, lease.pop_all()

    def release_late(result):
        try:
            if not result.cancelled() and result.exception() is None:
                result.result()[1].close()
        finally:
            slots.release()

    try:
        pending = loop.run_in_executor(None, checkout)
    except BaseException:
        slots.release()
        raise
    try:
        conn, lease = await asyncio.shield(pending)
    except asyncio.CancelledError:
        # A disconnect cannot stop an in-flight synchronous checkout.
        pending.add_done_callback(release_late)
        raise
    except BaseException:
        slots.release()
        raise
    scope.callback(loop.call_soon_threadsafe, slots.release)
    scope.enter_context(lease)
    return conn


async def get_db_conn(request: Request) -> AsyncIterator[psycopg.Connection]:
    pool = getattr(request.state, "runtime_pool", None)
    if pool is None:
        async with contextmanager_in_threadpool(connect_runtime()) as conn:
            yield conn
        return
    async with contextmanager_in_threadpool(ExitStack()) as scope:
        request.state.db_scope = scope
        yield await checkout_runtime(request, scope)


def _cookie_names(portal: str) -> tuple[str, str, str]:
    if portal == "admin":
        return ("admin_access_token", "admin_refresh_token", "/api/v1/auth/admin")
    return ("access_token", "refresh_token", "/api/v1/auth")


def _set_auth_cookies(
    response: Response,
    tokens: SessionTokens,
    settings: Settings,
    *,
    portal: str | None = None,
) -> None:
    resolved_portal = portal or tokens.portal or "user"
    access_key, refresh_key, refresh_path = _cookie_names(resolved_portal)
    access_max_age = min(settings.access_token_ttl_minutes * 60, tokens.refresh_max_age)

    response.set_cookie(
        key=access_key,
        value=tokens.access_token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        max_age=access_max_age,
        path="/",
    )
    response.set_cookie(
        key=refresh_key,
        value=tokens.refresh_token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        max_age=tokens.refresh_max_age,
        path="/",
    )
    response.delete_cookie(key=refresh_key, path=refresh_path, secure=settings.cookie_secure, samesite="lax")


def _clear_auth_cookies(response: Response, settings: Settings, *, portal: str = "user") -> None:
    access_key, refresh_key, refresh_path = _cookie_names(portal)
    response.delete_cookie(key=access_key, path="/", secure=settings.cookie_secure, samesite="lax")
    response.delete_cookie(key=refresh_key, path="/", secure=settings.cookie_secure, samesite="lax")
    response.delete_cookie(key=refresh_key, path=refresh_path, secure=settings.cookie_secure, samesite="lax")


def _extract_bearer_or_cookie(request: Request, *, portal: str = "user") -> str | None:
    access_key, _, _ = _cookie_names(portal)
    cookie_token = request.cookies.get(access_key)
    if cookie_token:
        return cookie_token
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip() or None
    return None


def _extract_session_id_from_cookie(request: Request, settings: Settings, *, portal: str) -> uuid.UUID | None:
    access_key, _, _ = _cookie_names(portal)
    token = request.cookies.get(access_key)
    if not token:
        return None
    try:
        payload = decode_access_token(token, secret_key=settings.jwt_secret_key)
        if payload.get("portal") != portal:
            return None
        sid = payload.get("sid")
        return uuid.UUID(str(sid)) if sid else None
    except (jwt.PyJWTError, ValueError):
        return None


def _resolve_portal_user(
    request: Request,
    conn: psycopg.Connection,
    settings: Settings,
    *,
    expected_portal: str,
) -> AuthenticatedUser:
    if expected_portal == "user":
        _enforce_admin_boundary(request, conn, settings)
    token = _extract_bearer_or_cookie(request, portal=expected_portal)
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required.")

    try:
        payload = decode_access_token(token, secret_key=settings.jwt_secret_key)
        user_id = uuid.UUID(str(payload["sub"]))
        tenant_id = uuid.UUID(str(payload["tenant_id"]))
        token_portal = str(payload.get("portal") or "user")
        sid_raw = payload.get("sid")
        session_id = uuid.UUID(str(sid_raw)) if sid_raw else None
    except (jwt.PyJWTError, KeyError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token.") from exc

    if token_portal != expected_portal:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Session does not belong to this portal. Sign in through the dedicated portal.",
        )

    if session_id is None or not is_session_active(
        conn, session_id=session_id, user_id=user_id, portal=expected_portal,
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session has been logged out or expired.")

    try:
        user = get_active_user_by_id(conn, user_id)
    except AuthServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    if user.tenant_id != tenant_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session tenant changed.")
    if expected_portal == "admin" and (user.role != "admin" or not user.admin_allowed):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin role required.")
    if expected_portal == "user" and user.role == "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin accounts must sign in through the dedicated Admin Portal.",
        )
    if str(payload.get("role")) != user.role:
        raise HTTPException(status_code=403, detail="Your role changed. Sign in again.")
    if expected_portal == "admin":
        _revoke_user_cookie_session(request, conn, settings)
        request.state.admin_session_id = session_id
    return user


def _active_portal_cookie(request: Request, conn: psycopg.Connection, settings: Settings, portal: str) -> bool:
    _, refresh_key, _ = _cookie_names(portal)
    refresh = request.cookies.get(refresh_key)
    session_id = _extract_session_id_from_cookie(request, settings, portal=portal)
    if session_id is None and not refresh:
        return False
    digest = hmac_sha256_hex(settings.otp_hmac_secret, refresh) if refresh else None
    with conn.transaction():
        active = conn.execute(
            """
            SELECT 1 FROM auth_core.refresh_sessions s JOIN auth_core.users u USING (user_id)
            WHERE (s.session_id = %s OR s.token_hmac = %s OR
                   (s.previous_token_hmac = %s AND s.previous_token_until > now()))
              AND s.portal = %s AND s.revoked_at IS NULL AND s.expires_at > now()
              AND u.is_active AND u.is_verified
              AND CASE WHEN s.portal = 'admin' THEN u.role = 'admin' AND u.admin_allowed ELSE u.role <> 'admin' END
            """,
            (session_id, digest, digest, portal),
        ).fetchone()
    return active is not None


def _revoke_user_cookie_session(request: Request, conn: psycopg.Connection, settings: Settings) -> None:
    logout_user_session(
        conn, settings=settings, portal="user", refresh_token=request.cookies.get("refresh_token"),
        session_id=_extract_session_id_from_cookie(request, settings, portal="user"),
    )


def _enforce_admin_boundary(request: Request, conn: psycopg.Connection, settings: Settings) -> None:
    if _active_portal_cookie(request, conn, settings, "admin"):
        _revoke_user_cookie_session(request, conn, settings)
        raise HTTPException(status_code=403, detail="Sign out of the Admin portal to use the user workspace.")


def _assert_no_active_portal_session(request: Request, conn: psycopg.Connection, settings: Settings) -> None:
    if _active_portal_cookie(request, conn, settings, "admin"):
        _revoke_user_cookie_session(request, conn, settings)
    elif not _active_portal_cookie(request, conn, settings, "user"):
        return
    raise HTTPException(status_code=409, detail="Sign out from the active VaultBI session before switching accounts.")


def _browser_binding(request: Request, settings: Settings) -> str | None:
    value = request.cookies.get("vaultbi_browser")
    return hmac_sha256_hex(settings.otp_hmac_secret, f"browser-session:{value}") if value else None


def get_current_user(
    request: Request,
    conn: psycopg.Connection = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
) -> AuthenticatedUser:
    return _resolve_portal_user(request, conn, settings, expected_portal="user")


def get_current_admin(
    request: Request,
    conn: psycopg.Connection = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
) -> AuthenticatedUser:
    return _resolve_portal_user(request, conn, settings, expected_portal="admin")


def require_admin(admin_user: AuthenticatedUser = Depends(get_current_admin)) -> AuthenticatedUser:
    return admin_user


def _detect_portal_from_request(request: Request, settings: Settings) -> str:
    portal = request.headers.get("x-vaultbi-portal")
    if portal in {"user", "admin"}:
        return portal
    if request.cookies.get("admin_access_token"):
        return "admin"
    if request.cookies.get("access_token"):
        return "user"
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        raw = auth_header[7:].strip()
        try:
            payload = decode_access_token(raw, secret_key=settings.jwt_secret_key)
            if str(payload.get("portal") or "user") == "admin":
                return "admin"
        except jwt.PyJWTError:
            pass
    return "user"


def get_current_chat_actor(
    request: Request,
    conn: psycopg.Connection = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
) -> AuthenticatedUser:
    """Authenticate either a standard User Portal member OR Admin Portal user cleanly via portal isolation."""
    portal = _detect_portal_from_request(request, settings)
    return _resolve_portal_user(request, conn, settings, expected_portal=portal)


def get_governance_reviewer(
    request: Request,
    conn: psycopg.Connection = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
) -> AuthenticatedUser:
    """Authenticate either a Compliance Officer (User Portal) or Admin (Admin Portal) for HITL governance."""
    portal = _detect_portal_from_request(request, settings)
    if portal == "admin":
        return _resolve_portal_user(request, conn, settings, expected_portal="admin")

    user = _resolve_portal_user(request, conn, settings, expected_portal="user")
    if user.role != "compliance_officer":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden.")
    return user


class SignupRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    email: EmailStr
    password: str = Field(min_length=10, max_length=128)


class VerifyOtpRequest(BaseModel):
    email: EmailStr | None = None
    verification_ref: str | None = Field(default=None, max_length=512)
    otp_code: str = Field(min_length=6, max_length=8)


class ResendOtpRequest(BaseModel):
    email: EmailStr | None = None
    verification_ref: str | None = Field(default=None, max_length=512)


class LoginRequest(BaseModel):
    identifier: str = Field(min_length=3, max_length=254, description="Username or email")
    password: str = Field(min_length=1, max_length=128)


class LoginBudget:
    """Rolling per-worker limit for authentication requests, including unknown accounts."""

    def __init__(self, limit: int = 10, seconds: int = 60) -> None:
        self.limit = limit
        self.seconds = seconds
        self._lock = threading.Lock()
        self._attempts: OrderedDict[str, deque[float]] = OrderedDict()

    def reserve(self, key: str) -> int:
        with self._lock:
            now = time.monotonic()
            # Each queue is ordered by its last accepted attempt.
            while self._attempts and next(iter(self._attempts.values()))[-1] <= now - self.seconds:
                self._attempts.popitem(last=False)
            attempts = self._attempts.setdefault(key, deque())
            while attempts and attempts[0] <= now - self.seconds:
                attempts.popleft()
            if len(attempts) >= self.limit:
                return max(1, math.ceil(attempts[0] + self.seconds - now))
            attempts.append(now)
            self._attempts.move_to_end(key)
            if len(self._attempts) > 8192:
                self._attempts.popitem(last=False)
            return 0


_login_budget = LoginBudget()
_signup_budget = LoginBudget(limit=5, seconds=600)
_resend_budget = LoginBudget(limit=5, seconds=600)


def _limit_email(budget: LoginBudget, settings: Settings, email: str, conn=None) -> None:
    key = hmac_sha256_hex(settings.otp_hmac_secret, f"mail:{settings.default_tenant_id}:{email.strip().lower()}")
    prefix = "signup:" if budget is _signup_budget else "resend:"
    retry = budget.reserve(key) if conn is None else admin_security.reserve_shared(
        conn, prefix + key, budget.limit, budget.seconds)
    if retry:
        raise HTTPException(429, "Please wait before trying again.", headers={"Retry-After": str(retry)})


def limit_password_login(body: LoginRequest, settings: Settings = Depends(get_settings_dep),
                         conn: psycopg.Connection = Depends(get_db_conn)) -> None:
    # Both portals use the same identifier budget. Never store the login address.
    key = hmac_sha256_hex(
        settings.otp_hmac_secret, f"login:{settings.default_tenant_id}:{body.identifier.strip().casefold()}",
    )
    retry = admin_security.reserve_shared(conn, key, _login_budget.limit, _login_budget.seconds)
    if retry:
        raise HTTPException(429, "Too many sign-in attempts. Try again shortly.", headers={"Retry-After": str(retry)})


class RoleApprovalRequest(BaseModel):
    role: AppRole
    expected_role: AppRole
    password: str = Field(min_length=1, max_length=128)


class ApproveRoleChangeRequest(BaseModel):
    challenge_id: uuid.UUID
    code: str = Field(pattern=r"^[0-9]{6}$")
    confirmation: str = Field(max_length=32)


class ProfileRequest(BaseModel):
    display_name: str = Field(max_length=80)


class ConfirmPasswordRequest(BaseModel):
    password: str = Field(min_length=1, max_length=128)


class AdminInviteRequest(ConfirmPasswordRequest):
    target_user_id: uuid.UUID | None = None
    email: EmailStr | None = None
    display_name: str | None = Field(default=None, max_length=80)
    reason: str = Field(min_length=1, max_length=280)


class InvitationTokenRequest(BaseModel):
    token: str = Field(min_length=43, max_length=43, pattern=r"^[A-Za-z0-9_-]+$")


class AcceptInvitationRequest(InvitationTokenRequest, ConfirmPasswordRequest):
    username: str | None = Field(default=None, max_length=64)


def _verification_email(conn: psycopg.Connection, body: VerifyOtpRequest | ResendOtpRequest, settings: Settings) -> str:
    if body.verification_ref:
        return email_for_verification(conn, body.verification_ref, settings)
    if body.email:
        return str(body.email)
    raise AuthServiceError(422, "Enter your account email or use the sign-up verification link.")


def _user_dict(user: AuthenticatedUser) -> dict[str, Any]:
    return {
        "user_id": str(user.user_id),
        "tenant_id": str(user.tenant_id),
        "username": user.username,
        "email": user.email,
        "role": user.role,
        "is_verified": user.is_verified,
        "is_active": user.is_active,
    }


@router.post("/auth/signup", status_code=status.HTTP_201_CREATED)
def signup_endpoint(
    body: SignupRequest,
    request: Request,
    conn: psycopg.Connection = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
    otp_sender: EmailOtpSender = Depends(get_otp_sender_dep),
) -> dict[str, Any]:
    _assert_no_active_portal_session(request, conn, settings)
    try:
        _limit_email(_signup_budget, settings, str(body.email), conn)
        return signup_user(
            conn,
            username=body.username,
            email=str(body.email),
            password=body.password,
            settings=settings,
            otp_sender=otp_sender,
        )
    except AuthServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except (EmailDeliveryError, httpx.HTTPError) as exc:
        raise HTTPException(status_code=502, detail="Verification email unavailable. Try resending later.") from exc


@router.post("/auth/verify-otp")
def verify_otp_endpoint(
    body: VerifyOtpRequest, tasks: BackgroundTasks, sender=Depends(get_otp_sender_dep),
    conn: psycopg.Connection = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    try:
        member = verify_email_otp(
            conn,
            email=_verification_email(conn, body, settings),
            otp_code=body.otp_code,
            settings=settings,
        )
        workspace_invites.pending_notifications(conn, settings, sender, tasks, member.email)
        conn.commit()
        return {"status": "verified"}
    except AuthServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.post("/auth/resend-otp")
def resend_otp_endpoint(
    body: ResendOtpRequest,
    conn: psycopg.Connection = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
    otp_sender: EmailOtpSender = Depends(get_otp_sender_dep),
) -> dict[str, str]:
    try:
        email = _verification_email(conn, body, settings)
        _limit_email(_resend_budget, settings, email, conn)
        result = resend_email_otp(
            conn,
            email=email,
            settings=settings,
            otp_sender=otp_sender,
        )
        return result if body.verification_ref else {"status": "requested"}
    except AuthServiceError as exc:
        # An email alone is not evidence of account ownership.
        if body.email and not body.verification_ref and exc.status_code in (400, 403, 404, 429):
            return {"status": "requested"}
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except (EmailDeliveryError, httpx.HTTPError) as exc:
        raise HTTPException(status_code=502, detail="Verification email unavailable. Try resending later.") from exc


class RecoveryRequest(BaseModel):
    email: EmailStr


class RecoveryConfirmation(RecoveryRequest):
    code: str = Field(pattern=r"^[0-9]{8}$")
    new_password: str = Field(min_length=10, max_length=128)


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=10, max_length=128)


@router.post("/auth/recovery", status_code=202)
def start_recovery(
    body: RecoveryRequest, tasks: BackgroundTasks, conn=Depends(get_db_conn),
    settings=Depends(get_settings_dep), sender=Depends(get_otp_sender_dep),
):
    passwords.request_code(conn, settings, body.email, sender, tasks)
    return {"status": "requested"}


@router.post("/auth/recovery/confirm")
def complete_recovery(
    body: RecoveryConfirmation, tasks: BackgroundTasks, conn=Depends(get_db_conn),
    settings=Depends(get_settings_dep), sender=Depends(get_otp_sender_dep),
):
    passwords.reset(conn, settings, body.email, body.code, body.new_password, sender, tasks)
    return {"status": "updated"}


@router.post("/auth/profile/password")
@router.post("/auth/admin/profile/password")
def change_password(
    body: PasswordChange, request: Request, response: Response, tasks: BackgroundTasks,
    conn=Depends(get_db_conn), settings=Depends(get_settings_dep), sender=Depends(get_otp_sender_dep),
):
    portal = "admin" if request.url.path.endswith("/admin/profile/password") else "user"
    actor = _resolve_portal_user(request, conn, settings, expected_portal=portal)
    sid = _extract_session_id_from_cookie(request, settings, portal=portal)
    passwords.change(conn, settings, actor, sid, body.current_password, body.new_password, sender, tasks)
    _clear_auth_cookies(response, settings, portal=portal)
    return {"status": "updated"}


@router.post("/auth/login", dependencies=[Depends(limit_password_login)])
def login_endpoint(
    body: LoginRequest,
    request: Request,
    response: Response,
    conn: psycopg.Connection = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    _assert_no_active_portal_session(request, conn, settings)
    try:
        tokens = authenticate_user(
            conn,
            identifier=body.identifier,
            password=body.password,
            settings=settings,
            expected_portal="user",
            browser_binding=_browser_binding(request, settings),
        )
    except AuthServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    _set_auth_cookies(response, tokens, settings, portal="user")
    return {"status": "authenticated", "user": _user_dict(tokens.user)}


@router.post("/auth/refresh")
def refresh_endpoint(
    request: Request,
    response: Response,
    conn: psycopg.Connection = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    _enforce_admin_boundary(request, conn, settings)
    raw_refresh = request.cookies.get("refresh_token")
    if not raw_refresh:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh cookie missing.")
    try:
        tokens = refresh_user_session(
            conn,
            refresh_token=raw_refresh,
            settings=settings,
            expected_portal="user",
        )
    except AuthServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    _set_auth_cookies(response, tokens, settings, portal="user")
    return {"status": "refreshed", "user": _user_dict(tokens.user)}


@router.post("/auth/logout")
def logout_endpoint(
    request: Request,
    response: Response,
    conn: psycopg.Connection = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, str]:
    sid = _extract_session_id_from_cookie(request, settings, portal="user")
    logout_user_session(
        conn,
        refresh_token=request.cookies.get("refresh_token"),
        session_id=sid,
        settings=settings,
    )
    _clear_auth_cookies(response, settings, portal="user")
    return {"status": "logged_out"}


@router.get("/auth/me")
def me_endpoint(user: AuthenticatedUser = Depends(get_current_user)) -> dict[str, Any]:
    return {**_user_dict(user), "display_name": user.display_name}


@router.get("/auth/admin/status")
def admin_status_endpoint(
    conn: psycopg.Connection = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, bool]:
    """Report whether the first Admin account has already been initialized for the active tenant."""
    return {"admin_exists": has_any_admin(conn, tenant_id=settings.default_tenant_id)}


@router.post("/auth/admin/setup", status_code=status.HTTP_201_CREATED)
def admin_setup_endpoint() -> None:
    """Keep the setup URL available to clients with operator-bootstrap instructions."""
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin setup requires an operator.")


@router.post("/auth/admin/login", dependencies=[Depends(limit_password_login)])
def admin_login_endpoint(
    body: LoginRequest,
    request: Request,
    sender: EmailOtpSender = Depends(get_otp_sender_dep),
    conn: psycopg.Connection = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    _assert_no_active_portal_session(request, conn, settings)
    try:
        # Keep the account lock until the challenge exists, including during a concurrent reset.
        with conn.transaction():
            binding = _browser_binding(request, settings)
            user = authenticate_user(
                conn, identifier=body.identifier, password=body.password, settings=settings,
                expected_portal="admin", browser_binding=binding,
            )
            return admin_security.start(conn, settings, user, binding,
                                        admin_security.device_label(request.headers.get("user-agent", "")), sender)
    except (EmailDeliveryError, httpx.HTTPError) as exc:
        raise HTTPException(502, "Sign-in verification is unavailable. Please try again later.") from exc
    except AuthServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


class AdminSignInProof(BaseModel):
    challenge_id: uuid.UUID
    code: str = Field(pattern=r"^[0-9]{6}$")


@router.post("/auth/admin/verify-login")
def verify_admin_login(body: AdminSignInProof, request: Request, response: Response,
                       sender: EmailOtpSender = Depends(get_otp_sender_dep),
                       conn: psycopg.Connection = Depends(get_db_conn), settings: Settings = Depends(get_settings_dep)):
    _assert_no_active_portal_session(request, conn, settings)
    try:
        tokens = admin_security.finish(conn, settings, body.challenge_id, body.code, _browser_binding(request, settings),
                                       admin_security.device_label(request.headers.get("user-agent", "")), sender)
    except AuthServiceError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    _set_auth_cookies(response, tokens, settings, portal="admin")
    return {"status": "authenticated", "user": _user_dict(tokens.user)}


@router.post("/auth/admin/refresh")
def admin_refresh_endpoint(
    request: Request,
    response: Response,
    conn: psycopg.Connection = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    raw_refresh = request.cookies.get("admin_refresh_token")
    if not raw_refresh:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh cookie missing.")
    try:
        tokens = refresh_user_session(
            conn,
            refresh_token=raw_refresh,
            settings=settings,
            expected_portal="admin",
        )
    except AuthServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    _set_auth_cookies(response, tokens, settings, portal="admin")
    _revoke_user_cookie_session(request, conn, settings)
    _clear_auth_cookies(response, settings, portal="user")
    return {"status": "refreshed", "user": _user_dict(tokens.user)}


@router.post("/auth/admin/logout")
def admin_logout_endpoint(
    request: Request,
    response: Response,
    conn: psycopg.Connection = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, str]:
    sid = _extract_session_id_from_cookie(request, settings, portal="admin")
    logout_user_session(
        conn,
        refresh_token=request.cookies.get("admin_refresh_token"),
        session_id=sid,
        settings=settings,
        portal="admin",
    )
    _clear_auth_cookies(response, settings, portal="admin")
    return {"status": "logged_out"}


@router.get("/auth/admin/me")
def admin_me_endpoint(admin_user: AuthenticatedUser = Depends(get_current_admin)) -> dict[str, Any]:
    return {**_user_dict(admin_user), "display_name": admin_user.display_name}


@router.post("/auth/activity")
@router.post("/auth/admin/activity")
def account_activity(
    request: Request, response: Response, conn: psycopg.Connection = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, str]:
    portal = "admin" if request.url.path.endswith("/admin/activity") else "user"
    actor = _resolve_portal_user(request, conn, settings, expected_portal=portal)
    _, refresh_key, _ = _cookie_names(portal)
    refresh = request.cookies.get(refresh_key)
    session_id = _extract_session_id_from_cookie(request, settings, portal=portal)
    if not refresh or session_id is None:
        raise HTTPException(status_code=401, detail="Session has expired.")
    with conn.transaction():
        renewed = refresh_user_session(conn, refresh_token=refresh, settings=settings, expected_portal=portal)
        if renewed.session_id != session_id or not touch_session(
            conn, session_id=session_id, user_id=actor.user_id, days=settings.refresh_token_ttl_days,
        ):
            raise AuthServiceError(401, "Session has expired.")
    _set_auth_cookies(response, replace(renewed, refresh_max_age=settings.refresh_token_ttl_days * 86400), settings)
    return {"status": "active"}


@router.get("/auth/profile")
@router.get("/auth/admin/profile")
def read_account_profile(
    request: Request, conn: psycopg.Connection = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
) -> dict:
    portal = "admin" if request.url.path.endswith("/admin/profile") else "user"
    return account_profile(conn, _resolve_portal_user(request, conn, settings, expected_portal=portal))


@router.patch("/auth/profile")
@router.patch("/auth/admin/profile")
def update_account_profile(
    body: ProfileRequest, request: Request, conn: psycopg.Connection = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
) -> dict:
    portal = "admin" if request.url.path.endswith("/admin/profile") else "user"
    actor = _resolve_portal_user(request, conn, settings, expected_portal=portal)
    return account_profile(conn, actor, display_name=body.display_name)


@router.get("/admin/invitations")
def get_admin_invitations(
    admin: AuthenticatedUser = Depends(get_current_admin), conn: psycopg.Connection = Depends(get_db_conn),
) -> dict:
    return {"invitations": list_admin_invitations(conn, admin)}


@router.post("/admin/invitations", status_code=201)
def create_admin_invitation(
    body: AdminInviteRequest, admin: AuthenticatedUser = Depends(get_current_admin),
    conn: psycopg.Connection = Depends(get_db_conn), settings: Settings = Depends(get_settings_dep),
    sender: EmailOtpSender = Depends(get_otp_sender_dep),
) -> dict:
    if bool(body.target_user_id) == bool(body.email):
        raise HTTPException(status_code=422, detail="Choose one existing account or enter a new email address.")
    return issue_admin_invitation(conn, admin, settings, sender, **body.model_dump())


@router.post("/admin/invitations/{invitation_id}/resend", status_code=201)
def resend_admin_invitation(
    invitation_id: uuid.UUID, body: ConfirmPasswordRequest, admin: AuthenticatedUser = Depends(get_current_admin),
    conn: psycopg.Connection = Depends(get_db_conn), settings: Settings = Depends(get_settings_dep),
    sender: EmailOtpSender = Depends(get_otp_sender_dep),
) -> dict:
    return issue_admin_invitation(conn, admin, settings, sender, password=body.password, resend_id=invitation_id)


@router.post("/admin/invitations/{invitation_id}/revoke")
def revoke_invitation_endpoint(
    invitation_id: uuid.UUID, body: ConfirmPasswordRequest, admin: AuthenticatedUser = Depends(get_current_admin),
    conn: psycopg.Connection = Depends(get_db_conn),
) -> dict:
    revoke_admin_invitation(conn, admin, invitation_id, body.password)
    return {"status": "revoked"}


@router.post("/admin/users/{user_id}/remove-admin-access")
def remove_admin_access_endpoint(
    user_id: uuid.UUID, body: ConfirmPasswordRequest, admin: AuthenticatedUser = Depends(get_current_admin),
    conn: psycopg.Connection = Depends(get_db_conn),
) -> dict:
    remove_admin_access(conn, admin, user_id, body.password)
    return {"status": "updated"}


@router.post("/auth/admin-invitation/details")
def view_admin_invitation(
    body: InvitationTokenRequest, request: Request, conn: psycopg.Connection = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
) -> dict:
    _enforce_admin_boundary(request, conn, settings)
    return admin_invitation_details(conn, body.token, settings)


@router.post("/auth/admin-invitation/accept")
def redeem_admin_invitation(
    body: AcceptInvitationRequest, request: Request, response: Response,
    conn: psycopg.Connection = Depends(get_db_conn), settings: Settings = Depends(get_settings_dep),
) -> dict:
    _assert_no_active_portal_session(request, conn, settings)
    accept_admin_invitation(conn, body.token, settings, username=body.username, password=body.password)
    _clear_auth_cookies(response, settings, portal="user")
    return {"status": "accepted"}


@router.get("/bi/capabilities")
def bi_capabilities_endpoint(user: AuthenticatedUser = Depends(get_current_user)) -> dict[str, Any]:
    """Return server-enforced RBAC view & tool capabilities for the verified JWT role."""
    cap = get_role_capability(user.role)
    return {
        "user": _user_dict(user),
        "db_role": cap.db_role,
        "allowed_views": list(cap.allowed_views),
        "allowed_tools": list(cap.allowed_tools),
        "can_export_csv": cap.can_export_csv,
        "can_manage_roles": cap.can_manage_roles,
        "can_trigger_ingestion": cap.can_trigger_ingestion,
        "description": cap.description,
    }


@router.get("/admin/users")
def admin_list_users(
    admin_user: AuthenticatedUser = Depends(get_current_admin),
    conn: psycopg.Connection = Depends(get_db_conn),
) -> dict[str, Any]:
    return {"users": list_users_for_admin(conn, tenant_id=admin_user.tenant_id)}


class MemberInvitePassword(BaseModel):
    password: str = Field(min_length=1, max_length=128)


class MemberInviteRequest(MemberInvitePassword):
    email: EmailStr


@router.get("/admin/workspace-invitations")
def member_invitations(actor=Depends(get_current_admin), conn=Depends(get_db_conn), settings=Depends(get_settings_dep)):
    return workspace_invites.directory(conn, actor, settings)


@router.post("/admin/workspace-invitations", status_code=201)
def invite_member(body: MemberInviteRequest, actor=Depends(get_current_admin), conn=Depends(get_db_conn),
                  settings=Depends(get_settings_dep), sender=Depends(get_otp_sender_dep)):
    return workspace_invites.manage(conn, actor, settings, sender, **body.model_dump())


@router.post("/admin/workspace-invitations/{invitation_id}/revoke")
def revoke_member_invite(invitation_id: uuid.UUID, body: MemberInvitePassword, actor=Depends(get_current_admin),
                         conn=Depends(get_db_conn), settings=Depends(get_settings_dep)):
    return workspace_invites.manage(conn, actor, settings, None, password=body.password, revoke_id=invitation_id)


class MembershipChange(BaseModel):
    action: Literal["approve", "suspend", "restore", "remove", "reopen"]
    revision: int = Field(ge=0, strict=True)
    password: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=1, max_length=280)


@router.patch("/admin/users/{user_id}/membership")
def admin_change_membership(
    user_id: uuid.UUID, body: MembershipChange, tasks: BackgroundTasks,
    sender=Depends(get_otp_sender_dep), settings=Depends(get_settings_dep),
    admin_user: AuthenticatedUser = Depends(get_current_admin),
    conn: psycopg.Connection = Depends(get_db_conn),
) -> dict[str, str]:
    tenant = admin_user.tenant_id
    with conn.transaction():
        state, previous = change_membership(conn, admin_user, user_id, **body.model_dump())
        address = conn.execute("SELECT email FROM auth_core.users WHERE user_id=%s AND tenant_id=%s",
                               (user_id, tenant)).fetchone()[0]
        kind = "declined" if state == "removed" and previous == "pending" else state
        attempt_id = access_history.attempt(conn, tenant, kind, actor=admin_user.user_id, member=user_id,
                                            recipient=user_id, revision=body.revision + 1)
    conn.commit()
    tasks.add_task(access_history.dispatch, sender, address, kind, settings.app_public_origin, tenant, attempt_id)
    return {"membership": state}


@router.get("/admin/users/{user_id}/dashboard")
def admin_user_dashboard(
    user_id: uuid.UUID,
    admin_user: AuthenticatedUser = Depends(get_current_admin),
    conn: psycopg.Connection = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    try:
        return get_user_dashboard_for_admin(
            conn,
            target_user_id=user_id,
            admin_user=admin_user,
            settings=settings,
        )
    except AuthServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


def _role_approval_session(request: Request) -> uuid.UUID:
    session_id = getattr(request.state, "admin_session_id", None)
    if session_id is None:
        raise HTTPException(status_code=401, detail="Sign in to the administrator portal again.")
    return session_id


@router.post("/admin/users/{user_id}/role/approval", status_code=201)
def admin_request_role_approval(
    user_id: uuid.UUID,
    body: RoleApprovalRequest,
    request: Request,
    admin_user: AuthenticatedUser = Depends(get_current_admin),
    conn: psycopg.Connection = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
    sender: EmailOtpSender = Depends(get_otp_sender_dep),
) -> dict[str, Any]:
    return issue_role_approval(
        conn, admin_user, _role_approval_session(request), settings, sender,
        target_id=user_id, expected_role=body.expected_role, new_role=body.role,
        password=body.password,
    )


@router.patch("/admin/users/{user_id}/role")
def admin_update_role(
    user_id: uuid.UUID,
    body: ApproveRoleChangeRequest,
    request: Request,
    admin_user: AuthenticatedUser = Depends(get_current_admin),
    conn: psycopg.Connection = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    updated = approve_role_change(
        conn, admin_user, _role_approval_session(request), settings,
        target_id=user_id, challenge_id=body.challenge_id, code=body.code, confirmation=body.confirmation,
    )
    return {"status": "updated", "user": _user_dict(updated)}


@router.get("/auth/admin/security")
def admin_security_summary(request: Request, actor: AuthenticatedUser = Depends(get_current_admin),
                           conn: psycopg.Connection = Depends(get_db_conn)):
    current = _role_approval_session(request)
    sessions = conn.execute(
        """SELECT session_id,coalesce(device,'Other browser'),created_at,expires_at
           FROM auth_core.refresh_sessions WHERE user_id=%s AND portal='admin'
           AND revoked_at IS NULL AND expires_at>now() ORDER BY created_at DESC""", (actor.user_id,),
    ).fetchall()
    events = conn.execute(
        """SELECT event,device,occurred_at FROM auth_core.admin_security_events
           WHERE user_id=%s AND occurred_at>now()-interval '30 days' ORDER BY occurred_at DESC LIMIT 20""",
        (actor.user_id,),
    ).fetchall()
    return {"sessions": [dict(id=sid, device=device, created=created, expires=expires, current=sid == current)
                         for sid, device, created, expires in sessions],
            "events": [dict(event=event, device=device, at=at) for event, device, at in events]}


class RevokeSessions(ConfirmPasswordRequest):
    session_id: uuid.UUID | None = None


@router.post("/auth/admin/security/revoke")
def revoke_sessions(body: RevokeSessions, request: Request, actor: AuthenticatedUser = Depends(get_current_admin),
                    conn: psycopg.Connection = Depends(get_db_conn)):
    current = _role_approval_session(request)
    confirm_admin_password(conn, actor, body.password)
    result = conn.execute(
        """UPDATE auth_core.refresh_sessions SET revoked_at=now() WHERE user_id=%s AND portal='admin'
           AND session_id<>%s AND revoked_at IS NULL AND expires_at>now()
           AND (%s::uuid IS NULL OR session_id=%s)""", (actor.user_id, current, body.session_id, body.session_id),
    )
    if body.session_id is None:
        conn.execute("DELETE FROM auth_core.admin_signins WHERE user_id=%s", (actor.user_id,))
    admin_security.event(conn, actor.user_id, "Session revocation requested",
                         admin_security.device_label(request.headers.get("user-agent", "")))
    return {"revoked": result.rowcount}


class HistoryCursor(BaseModel):
    at: AwareDatetime
    key: str = Field(min_length=1, max_length=120)


class HistoryFilter(BaseModel):
    category: Literal["membership", "role", "administrator", "security", "invitation", "notification"] | None = None
    search: str = Field(default="", max_length=100)
    member_id: uuid.UUID | None = None
    actor_id: uuid.UUID | None = None
    failed_only: bool = False
    cursor: HistoryCursor | None = None


@router.post("/admin/access-history")
def history_page(body: HistoryFilter, response: Response, actor=Depends(get_current_admin), conn=Depends(get_db_conn)):
    response.headers["Cache-Control"] = "no-store"
    return access_history.history(conn, actor, body)


@router.post("/admin/access-history/{attempt_id}/retry")
def retry_notification(attempt_id: uuid.UUID, body: MemberInvitePassword, actor=Depends(get_current_admin),
                       conn=Depends(get_db_conn), settings=Depends(get_settings_dep), sender=Depends(get_otp_sender_dep)):
    return access_history.retry(conn, actor, settings, sender, attempt_id, body.password)
