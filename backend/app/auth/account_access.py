"""Administrator enrollment and self-service profile operations."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import psycopg

from app.auth.email_otp import ConsoleEmailOtpSender, EmailDeliveryError, EmailOtpSender
from app.auth.security import generate_refresh_token, hash_password, hmac_sha256_hex, verify_password
from app.auth.service import AuthenticatedUser, AuthServiceError, USERNAME_RE
from app.config import Settings
from app.db.connection import actor_transaction
from app.security.dlp import scan_and_redact


def account_profile(conn: psycopg.Connection, actor: AuthenticatedUser, display_name: str | None = None) -> dict:
    with actor_transaction(conn, actor.tenant_id, actor.user_id, actor.role):
        if display_name is not None:
            conn.execute(
                "UPDATE auth_core.users SET display_name = %s WHERE user_id = %s AND tenant_id = %s",
                (display_name.strip() or None, actor.user_id, actor.tenant_id),
            )
        row = conn.execute(
            """SELECT display_name, username, email, role, is_verified, password_hash IS NOT NULL FROM auth_core.users
               WHERE user_id = %s AND tenant_id = %s""",
            (actor.user_id, actor.tenant_id),
        ).fetchone()
    if row is None:
        raise AuthServiceError(401, "Account is unavailable.")
    return dict(zip(("display_name", "username", "email", "role", "is_verified", "has_password"), row, strict=True))


def _lock_admin_access(conn: psycopg.Connection, tenant_id: uuid.UUID) -> None:
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"admin-access:{tenant_id}",))


def confirm_admin_password(conn: psycopg.Connection, actor: AuthenticatedUser, password: str) -> None:
    row = conn.execute(
        """SELECT password_hash FROM auth_core.users WHERE user_id = %s AND tenant_id = %s
           AND role = 'admin' AND admin_allowed AND is_active AND is_verified FOR SHARE""",
        (actor.user_id, actor.tenant_id),
    ).fetchone()
    if row is None:
        raise AuthServiceError(403, "Administrator access is required.")
    if not verify_password(password, row[0]):
        raise AuthServiceError(403, "Current password confirmation failed.")


def _record_event(
    conn: psycopg.Connection, tenant_id: uuid.UUID, actor_id: uuid.UUID,
    event: str, invitation_id: uuid.UUID | None = None, target_user_id: uuid.UUID | None = None,
) -> None:
    conn.execute(
        """INSERT INTO auth_core.admin_access_events (event_id, tenant_id, invitation_id, actor_id, event, target_user_id)
           VALUES (%s, %s, %s, %s, %s, %s)""",
        (uuid.uuid4(), tenant_id, invitation_id, actor_id, event, target_user_id),
    )


def _change_admin_access(
    conn: psycopg.Connection, tenant_id: uuid.UUID, user_id: uuid.UUID,
    actor_id: uuid.UUID, old_role: str, role: str,
) -> None:
    promoting = role == "admin"
    conn.execute(
        """UPDATE auth_core.users SET role = %s, admin_allowed = %s, is_verified = (is_verified OR %s),
               membership = 'approved', membership_revision = membership_revision + 1,
               verified_at = COALESCE(verified_at, CASE WHEN %s THEN now() END)
               WHERE user_id = %s AND tenant_id = %s""",
        (role, promoting, promoting, promoting, user_id, tenant_id),
    )
    conn.execute(
        "UPDATE auth_core.refresh_sessions SET revoked_at = now() WHERE user_id = %s AND revoked_at IS NULL",
        (user_id,),
    )
    conn.execute(
        """INSERT INTO auth_core.role_change_audit
           (change_id, tenant_id, target_user_id, changed_by_user_id, old_role, new_role)
           VALUES (%s, %s, %s, %s, %s, %s)""",
        (uuid.uuid4(), tenant_id, user_id, actor_id, old_role, role),
    )


def list_admin_invitations(conn: psycopg.Connection, actor: AuthenticatedUser) -> list[dict]:
    with actor_transaction(conn, actor.tenant_id, actor.user_id, actor.role):
        rows = conn.execute(
            """
            SELECT i.invitation_id, i.email, i.target_user_id, i.issued_at, i.expires_at,
                   CASE WHEN i.accepted_at IS NOT NULL THEN 'accepted'
                        WHEN i.revoked_at IS NOT NULL THEN 'revoked'
                        WHEN i.expires_at <= now() THEN 'expired' ELSE 'pending' END,
                   i.reason, u.username, u.role
            FROM auth_core.admin_invitations i LEFT JOIN auth_core.users u
              ON u.user_id = i.target_user_id AND u.tenant_id = i.tenant_id
            WHERE i.tenant_id = %s ORDER BY i.issued_at DESC LIMIT 100
            """,
            (actor.tenant_id,),
        ).fetchall()
    keys = ("id", "email", "target_user_id", "issued_at", "expires_at", "status", "reason", "username", "role")
    return [dict(zip(keys, row, strict=True)) for row in rows]


def _revoke_invitation(
    conn: psycopg.Connection, actor: AuthenticatedUser, invitation_id: uuid.UUID,
) -> None:
    row = conn.execute(
        """UPDATE auth_core.admin_invitations SET revoked_at = now()
           WHERE invitation_id = %s AND tenant_id = %s AND revoked_at IS NULL AND accepted_at IS NULL
           RETURNING invitation_id""",
        (invitation_id, actor.tenant_id),
    ).fetchone()
    if row:
        _record_event(conn, actor.tenant_id, actor.user_id, "revoked", invitation_id)


def revoke_admin_invitation(
    conn: psycopg.Connection, actor: AuthenticatedUser, invitation_id: uuid.UUID, password: str,
) -> None:
    with conn.transaction():
        _lock_admin_access(conn, actor.tenant_id)
        confirm_admin_password(conn, actor, password)
        _revoke_invitation(conn, actor, invitation_id)


def issue_admin_invitation(
    conn: psycopg.Connection, actor: AuthenticatedUser, settings: Settings, sender: EmailOtpSender,
    *, password: str, reason: str = "", target_user_id: uuid.UUID | None = None,
    email: str | None = None, display_name: str | None = None, resend_id: uuid.UUID | None = None,
) -> dict:
    if settings.app_env == "production" and not settings.app_public_origin.startswith("https://"):
        raise AuthServiceError(503, "Administrator invitations require an HTTPS APP_PUBLIC_ORIGIN.")
    token = generate_refresh_token()
    invitation_id = uuid.uuid4()
    with conn.transaction():
        _lock_admin_access(conn, actor.tenant_id)
        confirm_admin_password(conn, actor, password)
        if resend_id:
            prior = conn.execute(
                """SELECT target_user_id, email, display_name, reason FROM auth_core.admin_invitations
                   WHERE invitation_id = %s AND tenant_id = %s AND accepted_at IS NULL""",
                (resend_id, actor.tenant_id),
            ).fetchone()
            if prior is None:
                raise AuthServiceError(404, "Invitation unavailable.")
            target_user_id, email, display_name, reason = prior

        if target_user_id:
            target = conn.execute(
                """SELECT email, role FROM auth_core.users WHERE user_id = %s AND tenant_id = %s
                   AND is_active AND is_verified AND membership='approved' AND password_hash IS NOT NULL""",
                (target_user_id, actor.tenant_id),
            ).fetchone()
            if target is None or target[1] == "admin":
                raise AuthServiceError(422, "Choose an active, verified non-admin account.")
            email, display_name = target[0], None
        else:
            if not email:
                raise AuthServiceError(422, "Enter the recipient's email address.")
            email = email.strip().lower()
            if conn.execute("SELECT auth_core.match_workspace_invite(%s,%s,NULL)",
                            (actor.tenant_id, email)).fetchone()[0]:
                raise AuthServiceError(409, "Revoke the pending workspace invitation first.")
            existing = conn.execute(
                "SELECT 1 FROM auth_core.users WHERE email_lower = %s",
                (email,),
            ).fetchone()
            if existing:
                raise AuthServiceError(409, "This email cannot be used for new enrollment. Check for an existing account.")
            display_name = (display_name or "").strip() or None

        clean_reason = scan_and_redact(reason.strip(), redact_emails=True).redacted_text[:280]
        if not clean_reason:
            raise AuthServiceError(422, "Enter a reason for the administrator invitation.")
        pending = conn.execute(
            """SELECT invitation_id FROM auth_core.admin_invitations WHERE tenant_id = %s AND email = %s
               AND accepted_at IS NULL AND revoked_at IS NULL""",
            (actor.tenant_id, email),
        ).fetchall()
        for (prior_id,) in pending:
            _revoke_invitation(conn, actor, prior_id)
        conn.execute(
            """INSERT INTO auth_core.admin_invitations
               (invitation_id, tenant_id, target_user_id, email, display_name, issued_by, reason, secret_hmac, expires_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, now() + interval '24 hours')""",
            (invitation_id, actor.tenant_id, target_user_id, email, display_name, actor.user_id, clean_reason,
             _invitation_digest(token, settings)),
        )
        _record_event(conn, actor.tenant_id, actor.user_id, "issued", invitation_id)

    link = f"{settings.app_public_origin}/join#{token}"
    try:
        sender.send_admin_invitation(to_email=email, link=link)
    except (EmailDeliveryError, httpx.HTTPError) as exc:
        with conn.transaction():
            _revoke_invitation(conn, actor, invitation_id)
        raise AuthServiceError(502, "Invitation delivery failed. Check email settings and try again.") from exc
    result: dict[str, Any] = {"id": invitation_id, "status": "issued"}
    if isinstance(sender, ConsoleEmailOtpSender):
        result["development_link"] = link
    return result


def _invitation_digest(token: str, settings: Settings) -> str:
    return hmac_sha256_hex(settings.otp_hmac_secret, f"admin-invitation:{token}")


def _lookup_invitation(conn: psycopg.Connection, token: str, settings: Settings, *, lock: bool = False) -> tuple:
    query = """
        SELECT invitation_id, target_user_id, email, display_name, issued_by, failed_attempts
        FROM auth_core.admin_invitations
        WHERE tenant_id = %s AND secret_hmac = %s AND expires_at > now()
          AND revoked_at IS NULL AND accepted_at IS NULL AND failed_attempts < 5
    """
    if lock:
        query += " FOR UPDATE"
    row = conn.execute(query, (settings.default_tenant_id, _invitation_digest(token, settings))).fetchone()
    if row is None:
        raise AuthServiceError(400, "This invitation is invalid, expired, or already used.")
    return row


def admin_invitation_details(conn: psycopg.Connection, token: str, settings: Settings) -> dict:
    with conn.transaction():
        invitation = _lookup_invitation(conn, token, settings)
    return {"existing_account": invitation[1] is not None}


def accept_admin_invitation(
    conn: psycopg.Connection, token: str, settings: Settings, *, username: str | None, password: str,
) -> None:
    tenant_id = settings.default_tenant_id
    failed = False
    try:
        with conn.transaction():
            _lock_admin_access(conn, tenant_id)
            invitation_id, user_id, email, display_name, issuer_id, _ = _lookup_invitation(
                conn, token, settings, lock=True,
            )
            issuer = conn.execute(
                """SELECT 1 FROM auth_core.users WHERE user_id = %s AND tenant_id = %s AND role = 'admin'
                   AND admin_allowed AND is_active AND is_verified""",
                (issuer_id, tenant_id),
            ).fetchone()
            if issuer is None:
                raise AuthServiceError(400, "The issuing administrator no longer has access.")
            if user_id:
                target = conn.execute(
                    """SELECT role, password_hash FROM auth_core.users WHERE user_id = %s AND tenant_id = %s
                       AND email_lower = lower(%s) AND is_verified AND is_active
                       AND membership='approved' AND password_hash IS NOT NULL FOR UPDATE""",
                    (user_id, tenant_id, email),
                ).fetchone()
                failed = target is None or target[0] == "admin" or not verify_password(password, target[1])
                if failed:
                    conn.execute(
                        "UPDATE auth_core.admin_invitations SET failed_attempts = failed_attempts + 1 WHERE invitation_id = %s",
                        (invitation_id,),
                    )
                else:
                    _change_admin_access(conn, tenant_id, user_id, issuer_id, target[0], "admin")
            else:
                clean_username = (username or "").strip()
                if not USERNAME_RE.fullmatch(clean_username) or len(password) < 10:
                    raise AuthServiceError(422, "Choose a valid username and a password of at least 10 characters.")
                user_id = uuid.uuid4()
                conn.execute(
                    """INSERT INTO auth_core.users (user_id, tenant_id, username, email, password_hash)
                       VALUES (%s, %s, %s, %s, %s)""",
                    (user_id, tenant_id, clean_username, email, hash_password(password)),
                )
                if display_name:
                    conn.execute("UPDATE auth_core.users SET display_name = %s WHERE user_id = %s", (display_name, user_id))
                _change_admin_access(conn, tenant_id, user_id, issuer_id, "executive_viewer", "admin")
            if not failed:
                conn.execute(
                    "UPDATE auth_core.admin_invitations SET accepted_at = now() WHERE invitation_id = %s",
                    (invitation_id,),
                )
                _record_event(conn, tenant_id, user_id, "accepted", invitation_id)
    except psycopg.errors.UniqueViolation as exc:
        raise AuthServiceError(409, "Username or email is already registered. Ask the administrator to check the invitation.") from exc
    if failed:
        raise AuthServiceError(403, "Confirm the password of the invited account.")


_TRANSITIONS = {
    "pending": {"approve": "approved", "remove": "removed"},
    "approved": {"suspend": "suspended", "remove": "removed"},
    "suspended": {"restore": "approved", "remove": "removed"},
    "removed": {"reopen": "pending"},
}


def change_membership(
    conn: psycopg.Connection, actor: AuthenticatedUser, target_id: uuid.UUID, *,
    action: str, revision: int, password: str, reason: str,
) -> tuple[str, str]:
    """Change workspace access without erasing the identity or granting elevated roles."""
    if actor.role != "admin" or actor.user_id == target_id:
        raise AuthServiceError(403, "Choose a workspace member other than yourself.")
    note = scan_and_redact(reason.strip(), redact_emails=True).redacted_text[:280]
    if not note:
        raise AuthServiceError(422, "Enter a reason for this change.")
    with conn.transaction():
        _lock_admin_access(conn, actor.tenant_id)
        confirm_admin_password(conn, actor, password)
        with actor_transaction(conn, actor.tenant_id, actor.user_id, actor.role):
            target = conn.execute(
                """SELECT role, membership, membership_revision FROM auth_core.users
                   WHERE user_id=%s AND tenant_id=%s AND is_active AND is_verified
                     AND role <> 'admin' AND NOT admin_allowed FOR UPDATE""",
                (target_id, actor.tenant_id),
            ).fetchone()
            if target is None:
                raise AuthServiceError(404, "Verified workspace member unavailable.")
            role, previous, current = target
            state = _TRANSITIONS[previous].get(action)
            if revision != current or not state or (action == "approve" and role != "executive_viewer"):
                raise AuthServiceError(409, "Refresh the directory and review the current membership.")
            conn.execute(
                """UPDATE auth_core.users SET membership=%s, membership_revision=membership_revision+1
                   WHERE user_id=%s AND tenant_id=%s""", (state, target_id, actor.tenant_id),
            )
            if state == "removed" and role != "executive_viewer":
                conn.execute("UPDATE auth_core.users SET role='executive_viewer' WHERE user_id=%s", (target_id,))
                conn.execute(
                    """INSERT INTO auth_core.role_change_audit
                       (change_id,tenant_id,target_user_id,changed_by_user_id,old_role,new_role)
                       VALUES (%s,%s,%s,%s,%s,'executive_viewer')""",
                    (uuid.uuid4(), actor.tenant_id, target_id, actor.user_id, role),
                )
            conn.execute(
                "UPDATE auth_core.refresh_sessions SET revoked_at=now() WHERE user_id=%s AND revoked_at IS NULL",
                (target_id,),
            )
            conn.execute(
                """UPDATE auth_core.admin_invitations SET revoked_at=now()
                   WHERE tenant_id=%s AND target_user_id=%s AND accepted_at IS NULL AND revoked_at IS NULL""",
                (actor.tenant_id, target_id),
            )
            conn.execute(
                """INSERT INTO auth_core.membership_events
                   (event_id,tenant_id,target_user_id,actor_id,previous_state,new_state,revision,reason)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                (uuid.uuid4(), actor.tenant_id, target_id, actor.user_id, previous, state, current + 1, note),
            )
    return state, previous


def remove_admin_access(
    conn: psycopg.Connection, actor: AuthenticatedUser, target_user_id: uuid.UUID, password: str,
) -> None:
    with conn.transaction():
        _lock_admin_access(conn, actor.tenant_id)
        confirm_admin_password(conn, actor, password)
        target = conn.execute(
            """SELECT 1 FROM auth_core.users WHERE user_id = %s AND tenant_id = %s AND role = 'admin'
               AND admin_allowed FOR UPDATE""",
            (target_user_id, actor.tenant_id),
        ).fetchone()
        if target is None:
            raise AuthServiceError(404, "Administrator account not found.")
        if actor.user_id == target_user_id:
            raise AuthServiceError(400, "Ask another authorized administrator to remove your access.")
        other = conn.execute(
            """SELECT 1 FROM auth_core.users WHERE tenant_id = %s AND user_id <> %s AND role = 'admin'
               AND admin_allowed AND is_active AND is_verified LIMIT 1""",
            (actor.tenant_id, target_user_id),
        ).fetchone()
        if other is None:
            raise AuthServiceError(409, "The last active administrator cannot be removed.")
        _change_admin_access(conn, actor.tenant_id, target_user_id, actor.user_id, "admin", "executive_viewer")
        _record_event(conn, actor.tenant_id, actor.user_id, "admin_removed", target_user_id=target_user_id)
