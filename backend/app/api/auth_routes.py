"""FastAPI Auth, 1-Time Email OTP, HttpOnly JWT Cookies, and Admin RBAC Routes."""

from __future__ import annotations

import uuid
from typing import Any, Iterator

import jwt
import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, EmailStr, Field

from app.auth.email_otp import EmailDeliveryError, EmailOtpSender, get_email_otp_sender
from app.auth.rbac import AppRole, get_role_capability
from app.auth.security import decode_access_token
from app.auth.service import (
    AuthenticatedUser,
    AuthServiceError,
    SessionTokens,
    authenticate_user,
    get_active_user_by_id,
    get_user_dashboard_for_admin,
    has_any_admin,
    is_session_active,
    list_users_for_admin,
    logout_user_session,
    refresh_user_session,
    resend_email_otp,
    signup_user,
    update_user_role,
    verify_email_otp,
)
from app.config import Settings, get_settings
from app.db.connection import connect_runtime

router = APIRouter(prefix="/api/v1", tags=["auth-and-rbac"])


def get_settings_dep() -> Settings:
    return get_settings()


def get_otp_sender_dep(settings: Settings = Depends(get_settings_dep)) -> EmailOtpSender:
    return get_email_otp_sender(settings)


def get_db_conn() -> Iterator[psycopg.Connection]:
    with connect_runtime() as conn:
        yield conn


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
        idle_minutes=settings.session_idle_timeout_minutes,
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session has been logged out or expired.")

    try:
        user = get_active_user_by_id(conn, user_id)
    except AuthServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    if user.tenant_id != tenant_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session tenant changed.")
    if expected_portal == "admin" and user.role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin role required.")
    if expected_portal == "user" and user.role == "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin accounts must sign in through the dedicated Admin Portal.",
        )
    return user


def _assert_no_active_portal_session(
    request: Request,
    conn: psycopg.Connection,
    settings: Settings,
    *,
    portal: str,
) -> None:
    access_key, _, _ = _cookie_names(portal)
    token = request.cookies.get(access_key)
    if not token:
        return
    try:
        payload = decode_access_token(token, secret_key=settings.jwt_secret_key)
        if str(payload.get("portal") or "user") != portal:
            return
        sid_raw = payload.get("sid")
        user_id = uuid.UUID(str(payload["sub"]))
        if not sid_raw or not is_session_active(
            conn, session_id=uuid.UUID(str(sid_raw)), user_id=user_id, portal=portal,
            idle_minutes=settings.session_idle_timeout_minutes,
        ):
            return
        get_active_user_by_id(conn, user_id)
    except (jwt.PyJWTError, KeyError, ValueError, AuthServiceError):
        return
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="An active session is already signed in on this portal. Log out before switching accounts.",
    )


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
    email: EmailStr
    otp_code: str = Field(min_length=6, max_length=8)


class ResendOtpRequest(BaseModel):
    email: EmailStr


class LoginRequest(BaseModel):
    identifier: str = Field(min_length=3, max_length=254, description="Username or email")
    password: str = Field(min_length=1, max_length=128)


class UpdateRoleRequest(BaseModel):
    role: AppRole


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
    _assert_no_active_portal_session(request, conn, settings, portal="user")
    try:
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
    except EmailDeliveryError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@router.post("/auth/verify-otp")
def verify_otp_endpoint(
    body: VerifyOtpRequest,
    conn: psycopg.Connection = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    try:
        verify_email_otp(
            conn,
            email=str(body.email),
            otp_code=body.otp_code,
            settings=settings,
        )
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
        return resend_email_otp(
            conn,
            email=str(body.email),
            settings=settings,
            otp_sender=otp_sender,
        )
    except AuthServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except EmailDeliveryError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@router.post("/auth/login")
def login_endpoint(
    body: LoginRequest,
    request: Request,
    response: Response,
    conn: psycopg.Connection = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    _assert_no_active_portal_session(request, conn, settings, portal="user")
    try:
        tokens = authenticate_user(
            conn,
            identifier=body.identifier,
            password=body.password,
            settings=settings,
            expected_portal="user",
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
    return _user_dict(user)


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


@router.post("/auth/admin/login")
def admin_login_endpoint(
    body: LoginRequest,
    request: Request,
    response: Response,
    conn: psycopg.Connection = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    _assert_no_active_portal_session(request, conn, settings, portal="admin")
    try:
        tokens = authenticate_user(
            conn,
            identifier=body.identifier,
            password=body.password,
            settings=settings,
            expected_portal="admin",
        )
    except AuthServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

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
    return _user_dict(admin_user)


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


@router.patch("/admin/users/{user_id}/role")
def admin_update_role(
    user_id: uuid.UUID,
    body: UpdateRoleRequest,
    admin_user: AuthenticatedUser = Depends(get_current_admin),
    conn: psycopg.Connection = Depends(get_db_conn),
) -> dict[str, Any]:
    try:
        updated = update_user_role(
            conn,
            target_user_id=user_id,
            new_role=body.role,
            admin_user=admin_user,
        )
        return {"status": "updated", "user": _user_dict(updated)}
    except AuthServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
