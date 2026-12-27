"""Auth, 1-time Email OTP, refresh session rotation, and admin role management services."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
import psycopg

from app.agent.overview import build_overview_payload
from app.auth.email_otp import EmailOtpSender
from app.auth.rbac import VALID_ROLES, get_role_capability
from app.auth.security import (
    constant_time_equals,
    create_access_token,
    dummy_password_check,
    generate_numeric_otp,
    generate_refresh_token,
    hash_password,
    hmac_sha256_hex,
    verify_password,
)
from app.config import CONSOLE_OTP_ENVIRONMENTS, Settings
from app.db.connection import actor_transaction

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,64}$")


class AuthServiceError(Exception):
    """Domain error mapped cleanly to HTTP status codes in FastAPI routes."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass(frozen=True)
class AuthenticatedUser:
    user_id: uuid.UUID
    tenant_id: uuid.UUID
    username: str
    email: str
    role: str
    is_verified: bool
    is_active: bool
    admin_allowed: bool = False
    display_name: str | None = None


@dataclass(frozen=True, repr=False)
class SessionTokens:
    user: AuthenticatedUser
    access_token: str
    refresh_token: str
    session_id: uuid.UUID
    portal: str = "user"
    refresh_max_age: int = 0


def _row_to_user(row: tuple[Any, ...]) -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id=row[0],
        tenant_id=row[1],
        username=row[2],
        email=row[3],
        role=row[4],
        is_verified=bool(row[5]),
        is_active=bool(row[6]),
        admin_allowed=bool(row[7]) if len(row) > 7 else False,
        display_name=row[8] if len(row) > 8 else None,
    )


def verification_reference(user_id: uuid.UUID, settings: Settings) -> str:
    return jwt.encode(
        {"sub": str(user_id), "purpose": "email-verification", "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
        settings.otp_hmac_secret, algorithm="HS256",
    )


def email_for_verification(conn: psycopg.Connection, reference: str, settings: Settings) -> str:
    try:
        data = jwt.decode(reference, settings.otp_hmac_secret, algorithms=["HS256"], options={"require": ["exp", "sub"]})
        if data.get("purpose") != "email-verification":
            raise ValueError("Wrong verification purpose")
        user_id = uuid.UUID(data["sub"])
    except (jwt.PyJWTError, KeyError, ValueError) as exc:
        raise AuthServiceError(400, "Verification link expired. Return to sign-up or enter your account email.") from exc
    with conn.transaction():
        row = conn.execute(
            "SELECT email FROM auth_core.users WHERE user_id = %s AND tenant_id = %s AND is_active AND NOT is_verified",
            (user_id, settings.default_tenant_id),
        ).fetchone()
    if row is None:
        raise AuthServiceError(400, "Invalid verification request.")
    return row[0]


def _issue_otp_for_user(
    conn: psycopg.Connection,
    *,
    user_id: uuid.UUID,
    settings: Settings,
) -> str:
    otp_code = generate_numeric_otp(6)
    otp_hmac = hmac_sha256_hex(settings.otp_hmac_secret, f"{user_id}:{otp_code}")
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=settings.otp_ttl_minutes)
    otp_id = uuid.uuid4()

    conn.execute(
        """
        UPDATE auth_core.email_otp_tokens
           SET consumed_at = now()
         WHERE user_id = %s
           AND consumed_at IS NULL
        """,
        (user_id,),
    )
    conn.execute(
        """
        INSERT INTO auth_core.email_otp_tokens (otp_id, user_id, otp_hmac, expires_at)
        VALUES (%s, %s, %s, %s)
        """,
        (otp_id, user_id, otp_hmac, expires_at),
    )
    return otp_code


def check_workspace_invite(conn, settings, email, member=None):
    if not settings.workspace_invite_only and member is None:
        return
    matched = conn.execute("SELECT auth_core.match_workspace_invite(%s,%s,%s)",
                           (settings.default_tenant_id, email, member)).fetchone()[0]
    if settings.workspace_invite_only and not matched:
        raise AuthServiceError(403, "Use a current workspace invitation and its exact email address.")


def signup_user(
    conn: psycopg.Connection,
    *,
    username: str,
    email: str,
    password: str,
    settings: Settings,
    otp_sender: EmailOtpSender,
) -> dict[str, Any]:
    """Create a least-privilege unverified user (`executive_viewer`) and send 1-time OTP."""
    clean_username = username.strip()
    clean_email = email.strip().lower()

    if not USERNAME_RE.match(clean_username):
        raise AuthServiceError(422, "Username must be 3-64 characters using letters, digits, '.', '_', or '-'.")
    if len(password) < 10:
        raise AuthServiceError(422, "Password must be at least 10 characters long.")

    password_hash = hash_password(password)
    user_id = uuid.uuid4()

    try:
        with conn.transaction():
            check_workspace_invite(conn, settings, clean_email)
            conn.execute(
                """
                INSERT INTO auth_core.users (
                    user_id, tenant_id, username, email, password_hash
                )
                VALUES (%s, %s, %s, %s, %s)
                """,
                (user_id, settings.default_tenant_id, clean_username, clean_email, password_hash),
            )
            otp_code = _issue_otp_for_user(conn, user_id=user_id, settings=settings)
    except psycopg.errors.UniqueViolation as exc:
        raise AuthServiceError(409, "Username or email is already registered.") from exc

    delivery_receipt = otp_sender.send_otp(
        to_email=clean_email,
        username=clean_username,
        otp_code=otp_code,
        expires_minutes=settings.otp_ttl_minutes,
    )
    return {
        "user_id": str(user_id),
        "username": clean_username,
        "email": clean_email,
        "role": "executive_viewer",
        "is_verified": False,
        "otp_delivery": delivery_receipt.split(":", 1)[0],
        "verification_ref": verification_reference(user_id, settings),
    }


def verify_email_otp(
    conn: psycopg.Connection,
    *,
    email: str,
    otp_code: str,
    settings: Settings,
) -> AuthenticatedUser:
    """Verify a 1-time email OTP with expiry and max-attempt lockout enforcement."""
    clean_email = email.strip().lower()
    clean_otp = otp_code.strip()

    error_to_raise: AuthServiceError | None = None
    verified_user: AuthenticatedUser | None = None

    with conn.transaction():
        row = conn.execute(
            """
            SELECT u.user_id, u.tenant_id, u.username, u.email, u.role, u.is_verified, u.is_active
            FROM auth_core.users u
            WHERE u.email_lower = lower(%s) AND u.tenant_id = %s AND u.is_active FOR UPDATE
            """,
            (clean_email, settings.default_tenant_id),
        ).fetchone()
        if row is None:
            raise AuthServiceError(400, "Invalid verification request.")

        user = _row_to_user(row)
        if user.is_verified:
            raise AuthServiceError(400, "Invalid verification request.")

        token_row = conn.execute(
            """
            SELECT otp_id, otp_hmac, attempt_count, expires_at
            FROM auth_core.email_otp_tokens
            WHERE user_id = %s
              AND consumed_at IS NULL
            ORDER BY created_at DESC
            LIMIT 1
            FOR UPDATE
            """,
            (user.user_id,),
        ).fetchone()
        if token_row is None:
            raise AuthServiceError(400, "No active verification code found; request a new OTP.")

        otp_id, expected_hmac, attempt_count, expires_at = token_row
        now = datetime.now(timezone.utc)

        if attempt_count >= settings.otp_max_attempts:
            raise AuthServiceError(423, "Maximum OTP attempts exceeded; request a new verification code.")
        if expires_at <= now:
            raise AuthServiceError(400, "Verification code has expired; request a new verification code.")

        candidate_hmac = hmac_sha256_hex(settings.otp_hmac_secret, f"{user.user_id}:{clean_otp}")
        if not constant_time_equals(candidate_hmac, expected_hmac):
            conn.execute(
                """
                UPDATE auth_core.email_otp_tokens
                   SET attempt_count = attempt_count + 1
                 WHERE otp_id = %s
                """,
                (otp_id,),
            )
            remaining = max(0, settings.otp_max_attempts - (attempt_count + 1))
            if remaining == 0:
                error_to_raise = AuthServiceError(
                    423, "Maximum OTP attempts exceeded; request a new verification code."
                )
            else:
                error_to_raise = AuthServiceError(
                    400, f"Invalid verification code ({remaining} attempts remaining)."
                )
        else:
            conn.execute(
                "UPDATE auth_core.email_otp_tokens SET consumed_at = now() WHERE otp_id = %s",
                (otp_id,),
            )
            conn.execute(
                """
                UPDATE auth_core.users
                   SET is_verified = true,
                       verified_at = COALESCE(verified_at, now())
                 WHERE user_id = %s
                """,
                (user.user_id,),
            )
            check_workspace_invite(conn, settings, clean_email, user.user_id)
            verified_user = AuthenticatedUser(
                user_id=user.user_id,
                tenant_id=user.tenant_id,
                username=user.username,
                email=user.email,
                role=user.role,
                is_verified=True,
                is_active=user.is_active,
            )

    if error_to_raise is not None:
        raise error_to_raise
    assert verified_user is not None
    return verified_user


def resend_email_otp(
    conn: psycopg.Connection,
    *,
    email: str,
    settings: Settings,
    otp_sender: EmailOtpSender,
) -> dict[str, str]:
    """Re-issue a 1-time email OTP while enforcing a per-user cooldown."""
    clean_email = email.strip().lower()
    with conn.transaction():
        row = conn.execute(
            """
            SELECT user_id, username, email, is_verified
            FROM auth_core.users
            WHERE email_lower = lower(%s) AND tenant_id = %s AND is_active
            FOR UPDATE
            """,
            (clean_email, settings.default_tenant_id),
        ).fetchone()
        if row is None:
            raise AuthServiceError(404, "Account not found.")

        user_id, username, stored_email, is_verified = row
        if is_verified:
            raise AuthServiceError(400, "Account email is already verified.")

        check_workspace_invite(conn, settings, clean_email)
        latest = conn.execute(
            """
            SELECT created_at
            FROM auth_core.email_otp_tokens
            WHERE user_id = %s
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (user_id,),
        ).fetchone()
        if latest is not None:
            elapsed = (datetime.now(timezone.utc) - latest[0]).total_seconds()
            if elapsed < settings.otp_resend_cooldown_seconds:
                wait_s = int(settings.otp_resend_cooldown_seconds - elapsed) + 1
                raise AuthServiceError(429, f"Please wait {wait_s}s before requesting another OTP.")

        otp_code = _issue_otp_for_user(conn, user_id=user_id, settings=settings)

    receipt = otp_sender.send_otp(
        to_email=stored_email,
        username=username,
        otp_code=otp_code,
        expires_minutes=settings.otp_ttl_minutes,
    )
    return {"status": "sent", "otp_delivery": receipt.split(":", 1)[0]}


def _create_session_tokens(
    conn: psycopg.Connection,
    *,
    user: AuthenticatedUser,
    settings: Settings,
    portal: str = "user",
    browser_binding: str | None = None,
) -> SessionTokens:
    raw_refresh = generate_refresh_token()
    refresh_hmac = hmac_sha256_hex(settings.otp_hmac_secret, raw_refresh)
    session_id = uuid.uuid4()
    expires_at = datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_ttl_days)

    if browser_binding:
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (browser_binding,))
        active = conn.execute(
            """
            SELECT 1 FROM auth_core.refresh_sessions s JOIN auth_core.users u USING (user_id)
            WHERE s.browser_binding = %s AND s.revoked_at IS NULL AND s.expires_at > now()
              AND u.is_active AND u.is_verified AND (s.portal <> 'admin' OR u.admin_allowed)
            """,
            (browser_binding,),
        ).fetchone()
        if active:
            raise AuthServiceError(409, "Sign out from the active VaultBI session before switching accounts.")
    conn.execute(
        """
        INSERT INTO auth_core.refresh_sessions (session_id, user_id, token_hmac, expires_at, portal, browser_binding)
        VALUES (%s, %s, %s, %s, %s, %s)
        """,
        (session_id, user.user_id, refresh_hmac, expires_at, portal, browser_binding),
    )

    return _session_tokens(user, settings, portal, session_id, raw_refresh, expires_at)


def _session_tokens(
    user: AuthenticatedUser, settings: Settings, portal: str, session_id: uuid.UUID,
    raw_refresh: str, expires_at: datetime,
) -> SessionTokens:
    access_token = create_access_token(
        user_id=user.user_id,
        tenant_id=user.tenant_id,
        username=user.username,
        role=user.role,
        secret_key=settings.jwt_secret_key,
        expires_minutes=settings.access_token_ttl_minutes,
        session_id=session_id,
        portal=portal,
    )
    return SessionTokens(
        user=user,
        access_token=access_token,
        refresh_token=raw_refresh,
        session_id=session_id,
        portal=portal,
        refresh_max_age=max(0, int((expires_at - datetime.now(timezone.utc)).total_seconds())),
    )


def has_any_admin(conn: psycopg.Connection, *, tenant_id: uuid.UUID) -> bool:
    """Return True if at least one admin account already exists for the configured tenant."""
    with conn.transaction():
        row = conn.execute(
            """SELECT EXISTS (SELECT 1 FROM auth_core.users
               WHERE tenant_id = %s AND role = 'admin' AND admin_allowed AND is_active AND is_verified)""",
            (tenant_id,),
        ).fetchone()
    return bool(row and row[0])


def authenticate_user(
    conn: psycopg.Connection,
    *,
    identifier: str,
    password: str,
    settings: Settings,
    expected_portal: str = "user",
    browser_binding: str | None = None,
) -> SessionTokens | AuthenticatedUser:
    """Admin password verification alone must never issue a session."""
    clean_id = identifier.strip()
    with conn.transaction():
        row = conn.execute(
            """
            SELECT user_id, tenant_id, username, email, role, is_verified, is_active, admin_allowed, password_hash, membership
            FROM auth_core.users
            WHERE tenant_id = %s AND (username_lower = lower(%s) OR email_lower = lower(%s))
            LIMIT 1
            FOR SHARE
            """,
            (settings.default_tenant_id, clean_id, clean_id),
        ).fetchone()
        if row is None:
            dummy_password_check(password)
            raise AuthServiceError(401, "Invalid credentials.")

        user = _row_to_user(row[:8])
        stored_hash = row[8]
        if stored_hash is None:
            dummy_password_check(password)
            raise AuthServiceError(401, "Invalid credentials.")
        if not verify_password(password, stored_hash):
            raise AuthServiceError(401, "Invalid credentials.")
        if not user.is_active:
            raise AuthServiceError(403, "Account is deactivated.")
        if not user.is_verified:
            raise AuthServiceError(403, "Email verification required before login.")
        if row[9] == "pending":
            raise AuthServiceError(403, "Email verified. Workspace approval is pending. Sign in again after approval.")
        if row[9] != "approved":
            raise AuthServiceError(403, "Workspace access is unavailable. Contact your workspace organizer.")
        if expected_portal == "admin" and (user.role != "admin" or not user.admin_allowed):
            raise AuthServiceError(403, "Admin credentials required for this portal.")
        if expected_portal == "admin":
            return user
        if expected_portal == "user" and user.role == "admin":
            raise AuthServiceError(403, "This account cannot sign in here.")

        return _create_session_tokens(
            conn, user=user, settings=settings, portal=expected_portal, browser_binding=browser_binding,
        )


def refresh_user_session(
    conn: psycopg.Connection,
    *,
    refresh_token: str,
    settings: Settings,
    expected_portal: str = "user",
) -> SessionTokens:
    """Rotate a valid refresh session token into fresh access + refresh tokens."""
    token_hmac = hmac_sha256_hex(settings.otp_hmac_secret, refresh_token)
    with conn.transaction():
        row = conn.execute(
            """
            SELECT s.session_id, s.expires_at, s.revoked_at,
                   u.user_id, u.tenant_id, u.username, u.email, u.role, u.is_verified, u.is_active, u.admin_allowed,
                   s.token_hmac, COALESCE(s.previous_token_until > now(), false)
            FROM auth_core.refresh_sessions s
            JOIN auth_core.users u ON u.user_id = s.user_id
            WHERE (s.token_hmac = %s OR (s.previous_token_hmac = %s AND s.previous_token_until > now()))
              AND s.portal = %s
              AND u.membership = 'approved'
            FOR UPDATE OF s
            """,
            (token_hmac, token_hmac, expected_portal),
        ).fetchone()
        if row is None:
            raise AuthServiceError(401, "Invalid refresh session.")

        session_id, expires_at, revoked_at = row[0], row[1], row[2]
        user = _row_to_user(row[3:11])
        current_hmac, within_rotation = row[11:13]
        if revoked_at is not None or expires_at <= datetime.now(timezone.utc):
            raise AuthServiceError(401, "Refresh session expired or revoked.")
        if not user.is_active or not user.is_verified:
            raise AuthServiceError(403, "Account is inactive or unverified.")
        if expected_portal == "admin" and (user.role != "admin" or not user.admin_allowed):
            raise AuthServiceError(403, "Admin credentials required.")
        if expected_portal == "user" and user.role == "admin":
            raise AuthServiceError(403, "Use Admin portal for admin sessions.")

        # Concurrent refreshes from the same browser receive the same successor.
        successor = hmac_sha256_hex(settings.otp_hmac_secret, f"refresh-successor:{refresh_token}")
        if current_hmac != token_hmac:
            if not constant_time_equals(current_hmac, hmac_sha256_hex(settings.otp_hmac_secret, successor)):
                raise AuthServiceError(401, "Invalid refresh session.")
            return _session_tokens(user, settings, expected_portal, session_id, successor, expires_at)
        if within_rotation:
            return _session_tokens(user, settings, expected_portal, session_id, refresh_token, expires_at)
        conn.execute(
            """
            UPDATE auth_core.refresh_sessions
              SET previous_token_hmac = token_hmac, previous_token_until = now() + interval '15 seconds', token_hmac = %s
              WHERE session_id = %s
            """,
            (hmac_sha256_hex(settings.otp_hmac_secret, successor), session_id),
        )
        return _session_tokens(user, settings, expected_portal, session_id, successor, expires_at)


def logout_user_session(
    conn: psycopg.Connection,
    *,
    refresh_token: str | None = None,
    session_id: uuid.UUID | None = None,
    settings: Settings,
    portal: str = "user",
) -> None:
    """Revoke a session immediately in PostgreSQL by session_id and/or refresh_token."""
    if not refresh_token and session_id is None:
        return
    with conn.transaction():
        if session_id is not None:
            conn.execute(
                """
                UPDATE auth_core.refresh_sessions
                   SET revoked_at = COALESCE(revoked_at, now())
                 WHERE session_id = %s AND portal = %s AND revoked_at IS NULL
                """,
                (session_id, portal),
            )
        if refresh_token:
            token_hmac = hmac_sha256_hex(settings.otp_hmac_secret, refresh_token)
            conn.execute(
                """
                UPDATE auth_core.refresh_sessions
                   SET revoked_at = COALESCE(revoked_at, now())
                 WHERE (token_hmac = %s OR (previous_token_hmac = %s AND previous_token_until > now()))
                   AND portal = %s AND revoked_at IS NULL
                """,
                (token_hmac, token_hmac, portal),
            )


def is_session_active(
    conn: psycopg.Connection, *, session_id: uuid.UUID, user_id: uuid.UUID, portal: str,
) -> bool:
    """Check expiry independently of activity so telemetry cannot keep a session alive."""
    with conn.transaction():
        row = conn.execute(
            """
            SELECT session_id FROM auth_core.refresh_sessions
            WHERE session_id = %s AND user_id = %s AND portal = %s
              AND revoked_at IS NULL AND expires_at > now()
            """,
            (session_id, user_id, portal),
        ).fetchone()
    return row is not None


def touch_session(conn: psycopg.Connection, *, session_id: uuid.UUID, user_id: uuid.UUID, days: int) -> bool:
    with conn.transaction():
        row = conn.execute(
            """
            UPDATE auth_core.refresh_sessions SET last_seen_at = now(), expires_at = now() + make_interval(days => %s)
            WHERE session_id = %s AND user_id = %s AND revoked_at IS NULL AND expires_at > now()
            RETURNING session_id
            """,
            (days, session_id, user_id),
        ).fetchone()
    return row is not None


def get_active_user_by_id(conn: psycopg.Connection, user_id: uuid.UUID) -> AuthenticatedUser:
    """Fetch current active, verified user state from DB (reflects immediate role changes)."""
    with conn.transaction():
        row = conn.execute(
            """
            SELECT user_id, tenant_id, username, email, role, is_verified, is_active, admin_allowed, display_name
            FROM auth_core.users
            WHERE user_id = %s AND membership = 'approved'
            """,
            (user_id,),
        ).fetchone()
    if row is None:
        raise AuthServiceError(401, "User session no longer exists.")
    user = _row_to_user(row)
    if not user.is_active or not user.is_verified:
        raise AuthServiceError(403, "Account is inactive or unverified.")
    return user


def list_users_for_admin(conn: psycopg.Connection, *, tenant_id: uuid.UUID) -> list[dict[str, Any]]:
    """List users in the tenant (excluding password hashes)."""
    with conn.transaction():
        rows = conn.execute(
            """
            SELECT user_id, username, email, role, is_verified, is_active, created_at, verified_at,
                   membership, membership_revision
            FROM auth_core.users
            WHERE tenant_id = %s
            ORDER BY created_at DESC
            """,
            (tenant_id,),
        ).fetchall()
    return [
        {
            "user_id": str(r[0]),
            "username": r[1],
            "email": r[2],
            "role": r[3],
            "is_verified": bool(r[4]),
            "is_active": bool(r[5]),
            "created_at": r[6].isoformat() if r[6] else None,
            "verified_at": r[7].isoformat() if r[7] else None,
            "membership": r[8],
            "membership_revision": r[9],
        }
        for r in rows
    ]


def update_user_role(
    conn: psycopg.Connection,
    *,
    target_user_id: uuid.UUID,
    new_role: str,
    admin_user: AuthenticatedUser,
    expected_role: str | None = None,
    expected_revision: int | None = None,
) -> AuthenticatedUser:
    """Promote or demote a user's RBAC role and record an immutable audit entry."""
    if new_role not in VALID_ROLES:
        raise AuthServiceError(422, f"Invalid role {new_role!r}. Must be one of {VALID_ROLES}.")
    if new_role == "admin":
        raise AuthServiceError(403, "Use Admin Invitations to grant Administrator access.")

    with actor_transaction(conn, admin_user.tenant_id, admin_user.user_id, admin_user.role):
        row = conn.execute(
            """
            SELECT user_id, tenant_id, username, email, role, is_verified, is_active
            FROM auth_core.users
            WHERE user_id = %s AND tenant_id = %s
              AND membership = 'approved' AND is_verified AND is_active
              AND (%s::integer IS NULL OR membership_revision = %s)
            FOR UPDATE
            """,
            (target_user_id, admin_user.tenant_id, expected_revision, expected_revision),
        ).fetchone()
        if row is None:
            raise AuthServiceError(404, "Target user not found in tenant.")

        target = _row_to_user(row)
        if target.user_id == admin_user.user_id:
            raise AuthServiceError(400, "Active user cannot modify their own role.")
        if target.role == "admin":
            raise AuthServiceError(403, "Use Admin Invitations to manage Administrator access.")
        if expected_role is not None and target.role != expected_role:
            raise AuthServiceError(409, "This user's role changed. Refresh the directory and review the change again.")

        if target.role == new_role:
            return target

        conn.execute(
            "UPDATE auth_core.users SET role = %s WHERE user_id = %s",
            (new_role, target.user_id),
        )
        conn.execute(
            "UPDATE auth_core.refresh_sessions SET revoked_at = now() WHERE user_id = %s AND revoked_at IS NULL",
            (target.user_id,),
        )
        conn.execute(
            """
            INSERT INTO auth_core.role_change_audit (
                change_id, tenant_id, target_user_id, changed_by_user_id, old_role, new_role
            )
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (
                uuid.uuid4(),
                admin_user.tenant_id,
                target.user_id,
                admin_user.user_id,
                target.role,
                new_role,
            ),
        )

    return AuthenticatedUser(
        user_id=target.user_id,
        tenant_id=target.tenant_id,
        username=target.username,
        email=target.email,
        role=new_role,
        is_verified=target.is_verified,
        is_active=target.is_active,
    )


def get_user_dashboard_for_admin(
    conn: Any,
    *,
    target_user_id: uuid.UUID,
    admin_user: AuthenticatedUser,
    settings: Settings,
) -> dict[str, Any]:
    """Return a target user's role-scoped BI overview, chat threads, and audit receipts for Admin inspection."""
    with actor_transaction(conn, admin_user.tenant_id, admin_user.user_id, admin_user.role):
        row = conn.execute(
            """
            SELECT user_id, tenant_id, username, email, role, is_verified, is_active, created_at
            FROM auth_core.users
            WHERE user_id = %s AND tenant_id = %s
              AND membership = 'approved' AND is_verified AND is_active
            """,
            (target_user_id, admin_user.tenant_id),
        ).fetchone()
        if row is None:
            raise AuthServiceError(404, "Target user not found in tenant.")
        target = _row_to_user(row[:7])
        target_created_at = row[7].isoformat() if row[7] else None

        active_sessions = conn.execute(
            """
            SELECT COUNT(*)
            FROM auth_core.refresh_sessions
            WHERE user_id = %s AND revoked_at IS NULL AND expires_at > now()
            """,
            (target.user_id,),
        ).fetchone()[0]

        threads = conn.execute(
            """
            SELECT thread_id, title, active_artifact, created_at, updated_at
            FROM agent_core.chat_threads
            WHERE tenant_id = %s::uuid AND user_id = %s::uuid
            ORDER BY updated_at DESC
            LIMIT 12
            """,
            (str(target.tenant_id), str(target.user_id)),
        ).fetchall()

        audit_rows = conn.execute(
            """
            SELECT audit_id, question_redacted, gate_decision, block_reason,
                   row_count, db_execution_ms, created_at
            FROM fintech_core.bi_query_audit_log
            WHERE tenant_id = %s::uuid AND user_id = %s::uuid
            ORDER BY created_at DESC
            LIMIT 15
            """,
            (str(target.tenant_id), str(target.user_id)),
        ).fetchall()

    cap = get_role_capability(target.role)
    overview = build_overview_payload(
        conn,
        role=target.role,  # type: ignore[arg-type]
        tenant_id=target.tenant_id,
        statement_timeout_ms=settings.statement_timeout_ms,
    )

    return {
        "user": {
            "user_id": str(target.user_id),
            "tenant_id": str(target.tenant_id),
            "username": target.username,
            "email": target.email,
            "role": target.role,
            "is_verified": target.is_verified,
            "is_active": target.is_active,
            "active_session_count": int(active_sessions),
            "created_at": target_created_at,
        },
        "capability": {
            "role": cap.role,
            "db_role": cap.db_role,
            "allowed_views": list(cap.allowed_views),
            "can_export_csv": cap.can_export_csv,
            "can_manage_roles": cap.can_manage_roles,
            "can_trigger_ingestion": cap.can_trigger_ingestion,
            "description": cap.description,
        },
        "overview": overview,
        "recent_threads": [
            {
                "thread_id": str(t[0]),
                "title": t[1],
                "active_artifact": t[2],
                "created_at": t[3].isoformat(),
                "updated_at": t[4].isoformat(),
            }
            for t in threads
        ],
        "recent_audit_runs": [
            {
                "audit_id": str(a[0]),
                "question_redacted": a[1],
                "gate_decision": a[2],
                "rejection_reason": a[3],
                "row_count": int(a[4] or 0),
                "execution_ms": float(a[5]) if a[5] is not None else None,
                "created_at": a[6].isoformat(),
            }
            for a in audit_rows
        ],
    }


def _otp_provider_health(settings: Settings) -> dict[str, Any]:
    provider = settings.email_otp_provider
    if provider == "brevo":
        configured = bool(settings.brevo_api_key and settings.brevo_sender_email)
        sender = settings.brevo_sender_email
    elif provider == "gmail_api":
        configured = bool(
            settings.gmail_sender_email
            and settings.gmail_oauth_client_id
            and settings.gmail_oauth_client_secret
            and settings.gmail_oauth_refresh_token
        )
        sender = settings.gmail_sender_email
    else:
        configured = provider == "console" and settings.app_env in CONSOLE_OTP_ENVIRONMENTS
        sender = ""
    return {
        "provider": provider,
        "configured": configured,
        "sender_email": sender,
        "app_env": settings.app_env,
    }


def get_admin_command_telemetry(
    conn: Any,
    *,
    admin_user: AuthenticatedUser,
    settings: Settings,
) -> dict[str, Any]:
    """Return real-time tenant command telemetry, BI trends, query gate bar chart, and health."""
    with actor_transaction(conn, admin_user.tenant_id, admin_user.user_id, admin_user.role):
        user_stats_row = conn.execute(
            """
            SELECT COUNT(*) AS total_users,
                   COUNT(*) FILTER (WHERE is_verified) AS verified_users,
                   COUNT(*) FILTER (WHERE is_active AND is_verified AND membership = 'approved') AS active_users
            FROM auth_core.users
            WHERE tenant_id = %s
            """,
            (admin_user.tenant_id,),
        ).fetchone()

        role_rows = conn.execute(
            """
            SELECT role, COUNT(*)
            FROM auth_core.users
            WHERE tenant_id = %s
            GROUP BY role
            """,
            (admin_user.tenant_id,),
        ).fetchall()

        active_sessions = conn.execute(
            """
            SELECT COUNT(*)
            FROM auth_core.refresh_sessions s
            JOIN auth_core.users u ON u.user_id = s.user_id
            WHERE u.tenant_id = %s
              AND s.revoked_at IS NULL
              AND s.expires_at > now()
            """,
            (admin_user.tenant_id,),
        ).fetchone()[0]

        approval_row = conn.execute(
            """
            SELECT COUNT(*) FILTER (WHERE status = 'pending') AS pending,
                   COUNT(*) AS total
            FROM agent_core.hitl_approvals
            WHERE tenant_id = %s::uuid
            """,
            (str(admin_user.tenant_id),),
        ).fetchone()

        golden_count = conn.execute(
            "SELECT COUNT(*) FROM agent_core.golden_sql_examples"
        ).fetchone()[0]
        thread_count = conn.execute(
            "SELECT COUNT(*) FROM agent_core.chat_threads WHERE tenant_id = %s::uuid",
            (str(admin_user.tenant_id),),
        ).fetchone()[0]
        export_count = conn.execute(
            "SELECT COUNT(*) FROM agent_core.csv_export_audit WHERE tenant_id = %s::uuid",
            (str(admin_user.tenant_id),),
        ).fetchone()[0]

        decision_rows = conn.execute(
            """
            SELECT gate_decision, COUNT(*) AS cnt, COALESCE(AVG(db_execution_ms), 0) AS avg_ms
            FROM fintech_core.bi_query_audit_log
            WHERE tenant_id = %s::uuid
            GROUP BY gate_decision
            ORDER BY cnt DESC
            """,
            (str(admin_user.tenant_id),),
        ).fetchall()

        daily_query_rows = conn.execute(
            """
            SELECT to_char(date_trunc('day', created_at), 'YYYY-MM-DD') AS day_label,
                   gate_decision,
                   COUNT(*) AS cnt
            FROM fintech_core.bi_query_audit_log
            WHERE tenant_id = %s::uuid
              AND created_at >= CURRENT_DATE - INTERVAL '14 days'
            GROUP BY 1, 2
            ORDER BY 1 ASC, 2 ASC
            """,
            (str(admin_user.tenant_id),),
        ).fetchall()

        recent_audits = conn.execute(
            """
            SELECT a.audit_id, a.question_redacted, a.user_role, a.gate_decision,
                   a.block_reason, a.row_count, a.db_execution_ms, a.created_at, u.username
            FROM fintech_core.bi_query_audit_log a
            LEFT JOIN auth_core.users u ON u.user_id = a.user_id
            WHERE a.tenant_id = %s::uuid
            ORDER BY a.created_at DESC
            LIMIT 12
            """,
            (str(admin_user.tenant_id),),
        ).fetchall()

        ingestion_rows = conn.execute(
            """
            SELECT run_id, source_name, record_count, rejected_count, status, started_at, completed_at
            FROM fintech_core.ingestion_runs
            ORDER BY started_at DESC
            LIMIT 6
            """
        ).fetchall()

    overview = build_overview_payload(
        conn,
        role="admin",
        tenant_id=admin_user.tenant_id,
        statement_timeout_ms=settings.statement_timeout_ms,
    )

    decision_breakdown = [
        {"decision": str(r[0]), "count": int(r[1]), "avg_ms": round(float(r[2] or 0), 2)}
        for r in decision_rows
    ]
    total_runs = sum(d["count"] for d in decision_breakdown)
    avg_ms = (
        round(sum(d["avg_ms"] * d["count"] for d in decision_breakdown) / total_runs, 2)
        if total_runs
        else 0.0
    )

    bar_values = (
        [{"day": str(r[0]), "decision": str(r[1]), "queries": int(r[2])} for r in daily_query_rows]
        if daily_query_rows
        else [{"day": "No runs yet", "decision": "allowed", "queries": 0}]
    )
    query_volume_bar_spec = {
        "$schema": "https://vega.github.io/schema/vega-lite/v5.json",
        "title": "14-Day Query Activity by Governance Decision",
        "data": {"values": bar_values},
        "mark": {"type": "bar", "cornerRadiusTopLeft": 4, "cornerRadiusTopRight": 4},
        "encoding": {
            "x": {"field": "day", "type": "ordinal", "title": "Date"},
            "y": {"field": "queries", "type": "quantitative", "title": "Query Runs"},
            "color": {
                "field": "decision",
                "type": "nominal",
                "title": "Gate Decision",
                "scale": {
                    "domain": ["allowed", "hitl_approved", "hitl_pending", "blocked", "error"],
                    "range": ["#10b981", "#0ea5e9", "#f59e0b", "#ef4444", "#a855f7"],
                },
            },
            "tooltip": [
                {"field": "day", "type": "ordinal", "title": "Date"},
                {"field": "decision", "type": "nominal", "title": "Gate"},
                {"field": "queries", "type": "quantitative", "title": "Count"},
            ],
        },
        "width": "container",
        "height": 230,
        "config": {"background": "transparent"},
    }

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "user_summary": {
            "total_users": int(user_stats_row[0] or 0),
            "verified_users": int(user_stats_row[1] or 0),
            "active_users": int(user_stats_row[2] or 0),
            "active_sessions": int(active_sessions or 0),
            "role_counts": {str(r[0]): int(r[1]) for r in role_rows},
        },
        "governance_summary": {
            "pending_approvals": int(approval_row[0] or 0),
            "total_approvals": int(approval_row[1] or 0),
            "golden_examples_count": int(golden_count or 0),
            "chat_threads_count": int(thread_count or 0),
            "csv_exports_count": int(export_count or 0),
        },
        "query_telemetry": {
            "total_runs": total_runs,
            "avg_execution_ms": avg_ms,
            "decision_breakdown": decision_breakdown,
        },
        "query_volume_bar_spec": query_volume_bar_spec,
        "overview": overview,
        "recent_audit_runs": [
            {
                "audit_id": str(r[0]),
                "question_redacted": r[1] or "SQL Execution",
                "user_role": r[2],
                "gate_decision": r[3],
                "block_reason": r[4],
                "row_count": int(r[5] or 0),
                "execution_ms": round(float(r[6]), 2) if r[6] is not None else None,
                "created_at": r[7].isoformat(),
                "username": r[8] or "system",
            }
            for r in recent_audits
        ],
        "recent_ingestion_runs": [
            {
                "run_id": str(r[0]),
                "source_name": r[1],
                "record_count": int(r[2] or 0),
                "rejected_count": int(r[3] or 0),
                "status": r[4],
                "started_at": r[5].isoformat() if r[5] else None,
                "completed_at": r[6].isoformat() if r[6] else None,
            }
            for r in ingestion_rows
        ],
        "email_otp_status": _otp_provider_health(settings),
    }
