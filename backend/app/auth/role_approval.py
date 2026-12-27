"""Verify approval for a single tenant-scoped workspace role change."""

import uuid

import httpx
import psycopg

from app.auth.account_access import confirm_admin_password
from app.auth.email_otp import ConsoleEmailOtpSender, EmailDeliveryError, EmailOtpSender
from app.auth.security import constant_time_equals, generate_numeric_otp, hmac_sha256_hex
from app.auth.service import AuthenticatedUser, AuthServiceError, update_user_role
from app.config import Settings
from app.db.connection import actor_transaction

_CODE_MINUTES = 5
_MAX_ATTEMPTS = 5


def _code_hmac(settings: Settings, challenge_id: uuid.UUID, code: str) -> str:
    return hmac_sha256_hex(settings.otp_hmac_secret, f"role-change:{challenge_id}:{code}")


def _lock_admin_session(conn: psycopg.Connection, actor: AuthenticatedUser, session_id: uuid.UUID) -> None:
    row = conn.execute(
        """SELECT 1 FROM auth_core.refresh_sessions
           WHERE session_id = %s AND user_id = %s AND portal = 'admin'
             AND revoked_at IS NULL AND expires_at > now()
           FOR SHARE""",
        (session_id, actor.user_id),
    ).fetchone()
    if row is None:
        raise AuthServiceError(401, "Sign in to the administrator portal again.")


def issue_role_approval(
    conn: psycopg.Connection, actor: AuthenticatedUser, session_id: uuid.UUID, settings: Settings,
    sender: EmailOtpSender, *, target_id: uuid.UUID, expected_role: str, new_role: str,
    password: str,
) -> dict:
    if target_id == actor.user_id or expected_role == new_role or "admin" in (new_role, expected_role):
        raise AuthServiceError(422, "Choose a different workspace role for a non-admin account.")

    challenge_id = uuid.uuid4()
    code = generate_numeric_otp()
    with actor_transaction(conn, actor.tenant_id, actor.user_id, actor.role):
        _lock_admin_session(conn, actor, session_id)
        confirm_admin_password(conn, actor, password)
        target = conn.execute(
            """SELECT role, membership_revision FROM auth_core.users WHERE tenant_id = %s AND user_id = %s
               AND is_verified AND is_active AND membership='approved' FOR SHARE""",
            (actor.tenant_id, target_id),
        ).fetchone()
        if target is None:
            raise AuthServiceError(404, "Target user not found in tenant.")
        if target[0] != expected_role:
            raise AuthServiceError(409, "This user's role changed. Refresh the directory and review the change again.")
        issued = conn.execute(
            """INSERT INTO auth_core.role_change_approvals
                   (tenant_id, actor_id, challenge_id, session_id, target_user_id, expected_role, new_role,
                    code_hmac, expires_at, membership_revision)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, now() + make_interval(mins => %s), %s)
               ON CONFLICT (tenant_id, actor_id) DO UPDATE SET
                   challenge_id = EXCLUDED.challenge_id, session_id = EXCLUDED.session_id,
                   target_user_id = EXCLUDED.target_user_id, expected_role = EXCLUDED.expected_role,
                   new_role = EXCLUDED.new_role, code_hmac = EXCLUDED.code_hmac,
                   membership_revision = EXCLUDED.membership_revision,
                   issued_at = EXCLUDED.issued_at, expires_at = EXCLUDED.expires_at,
                   attempts = 0, consumed_at = NULL
               WHERE role_change_approvals.issued_at <= now() - interval '1 minute'
               RETURNING expires_at""",
            (actor.tenant_id, actor.user_id, challenge_id, session_id, target_id, expected_role, new_role,
             _code_hmac(settings, challenge_id, code), _CODE_MINUTES, target[1]),
        ).fetchone()
        if issued is None:
            raise AuthServiceError(429, "Wait one minute after your last request before requesting another code.")

    try:
        sender.send_otp(
            to_email=actor.email, username=actor.username, otp_code=code,
            expires_minutes=_CODE_MINUTES, role_change=True,
        )
    except (EmailDeliveryError, httpx.HTTPError):
        with actor_transaction(conn, actor.tenant_id, actor.user_id, actor.role):
            conn.execute(
                "UPDATE auth_core.role_change_approvals SET consumed_at = now() WHERE challenge_id = %s",
                (challenge_id,),
            )
        raise AuthServiceError(502, "Code delivery failed. Check the email provider before requesting another code.") from None

    return {
        "challenge_id": challenge_id,
        "expires_at": issued[0].isoformat(),
        "delivery": "console" if isinstance(sender, ConsoleEmailOtpSender) else "email",
    }


def approve_role_change(
    conn: psycopg.Connection, actor: AuthenticatedUser, session_id: uuid.UUID, settings: Settings,
    *, target_id: uuid.UUID, challenge_id: uuid.UUID, code: str, confirmation: str,
) -> AuthenticatedUser:
    if confirmation != "APPROVE":
        raise AuthServiceError(422, "Type APPROVE to confirm this reassignment.")
    updated = None
    with actor_transaction(conn, actor.tenant_id, actor.user_id, actor.role):
        _lock_admin_session(conn, actor, session_id)
        row = conn.execute(
            """SELECT expected_role, new_role, code_hmac, membership_revision FROM auth_core.role_change_approvals
               WHERE tenant_id = %s AND actor_id = %s AND session_id = %s AND target_user_id = %s
                 AND challenge_id = %s AND expires_at > now() AND consumed_at IS NULL AND attempts < %s
               FOR UPDATE""",
            (actor.tenant_id, actor.user_id, session_id, target_id, challenge_id, _MAX_ATTEMPTS),
        ).fetchone()
        if row is None:
            raise AuthServiceError(410, "This code is unavailable or expired. Request a new code.")
        expected_role, new_role, digest, revision = row
        if constant_time_equals(digest, _code_hmac(settings, challenge_id, code)):
            updated = update_user_role(
                conn, target_user_id=target_id, new_role=new_role, admin_user=actor, expected_role=expected_role,
                expected_revision=revision,
            )
            conn.execute(
                "UPDATE auth_core.role_change_approvals SET consumed_at = now() WHERE challenge_id = %s",
                (challenge_id,),
            )
        else:
            conn.execute(
                "UPDATE auth_core.role_change_approvals SET attempts = attempts + 1 WHERE challenge_id = %s",
                (challenge_id,),
            )
    if updated is None:
        raise AuthServiceError(422, "Incorrect code. After five failed attempts, you need a new code.")
    return updated
