"""Link a verified Google identity to a single VaultBI user."""

from __future__ import annotations

import re
import uuid

import psycopg

from app.auth.google_identity import GoogleIdentity
from app.auth.security import hash_password, verify_password
from app.auth.service import AuthenticatedUser, AuthServiceError, SessionTokens, check_workspace_invite, _create_session_tokens, _row_to_user
from app.config import Settings


def google_account_status(conn: psycopg.Connection, user: AuthenticatedUser) -> tuple[str | None, str | None]:
    with conn.transaction():
        row = conn.execute(
            """SELECT g.google_subject, u.password_hash
               FROM auth_core.users u LEFT JOIN auth_core.google_identities g USING (user_id)
               WHERE u.user_id = %s AND u.tenant_id = %s AND u.role <> 'admin' AND u.is_active AND u.is_verified""",
            (user.user_id, user.tenant_id),
        ).fetchone()
    if row is None:
        raise AuthServiceError(403, "The workspace account is unavailable.")
    return row[0], row[1]


def confirm_google_link(conn: psycopg.Connection, user: AuthenticatedUser, password: str) -> None:
    subject, password_hash = google_account_status(conn, user)
    if subject is not None:
        raise AuthServiceError(409, "This account already has a linked Google identity.")
    if password_hash is None or not verify_password(password, password_hash):
        raise AuthServiceError(403, "Current password confirmation failed.")


def link_google_identity(conn: psycopg.Connection, user: AuthenticatedUser, identity: GoogleIdentity) -> None:
    with conn.transaction():
        account = conn.execute(
            """SELECT email_lower FROM auth_core.users
               WHERE user_id = %s AND tenant_id = %s AND role <> 'admin'
                 AND is_active AND is_verified AND password_hash IS NOT NULL FOR UPDATE""",
            (user.user_id, user.tenant_id),
        ).fetchone()
        if account is None or account[0] != identity.email:
            raise AuthServiceError(403, "Choose the Google account with the same verified email address.")
        linked = conn.execute(
            """INSERT INTO auth_core.google_identities (user_id, google_subject) VALUES (%s, %s)
               ON CONFLICT DO NOTHING RETURNING user_id""",
            (user.user_id, identity.subject),
        ).fetchone()
        if linked is None:
            raise AuthServiceError(409, "This Google account cannot be linked to your profile.")


def google_user_session(
    conn: psycopg.Connection, settings: Settings, identity: GoogleIdentity, *, signup: bool, browser_binding: str | None, on_signup=None,
) -> SessionTokens | None:
    with conn.transaction():
        row = conn.execute(
            """SELECT u.user_id, u.tenant_id, u.username, u.email, u.role, u.is_verified, u.is_active, u.admin_allowed, u.membership
               FROM auth_core.google_identities g JOIN auth_core.users u USING (user_id)
               WHERE g.google_subject = %s FOR SHARE OF u""",
            (identity.subject,),
        ).fetchone()
        if row is not None:
            user = _row_to_user(row[:8])
            if (
                user.role == "admin" or user.tenant_id != settings.default_tenant_id
                or not user.is_active or not user.is_verified
            ):
                raise AuthServiceError(403, "This Google account cannot sign in to the workspace.")
            if row[8] == "pending":
                return None
            if row[8] != "approved":
                raise AuthServiceError(403, "Workspace access unavailable.")
        elif signup:
            user_id = uuid.uuid4()
            stem = re.sub(r"[^a-z0-9_.-]", "", identity.email.partition("@")[0])[:40] or "user"
            username = f"{stem}-{user_id.hex[:10]}"
            inserted = conn.execute(
                """INSERT INTO auth_core.users (user_id, tenant_id, username, email, password_hash)
                   VALUES (%s, %s, %s, %s, NULL) ON CONFLICT DO NOTHING RETURNING user_id""",
                (user_id, settings.default_tenant_id, username, identity.email),
            ).fetchone()
            if inserted is None:
                raise AuthServiceError(409, "An account already uses this address. Sign in and link Google in your profile.")
            linked = conn.execute(
                """INSERT INTO auth_core.google_identities (user_id, google_subject) VALUES (%s, %s)
                   ON CONFLICT DO NOTHING RETURNING user_id""",
                (user_id, identity.subject),
            ).fetchone()
            if linked is None:
                raise AuthServiceError(409, "This Google account already has a profile. Try signing in.")
            conn.execute("UPDATE auth_core.users SET is_verified = true, verified_at = now() WHERE user_id = %s", (user_id,))
            check_workspace_invite(conn, settings, identity.email, user_id)
            if on_signup:
                on_signup(identity.email)
            # Commit the verified identity without issuing credentials for a pending member.
            return None
        else:
            raise AuthServiceError(409, "Create a workspace account or link Google from your existing profile.")

        return _create_session_tokens(conn, user=user, settings=settings, browser_binding=browser_binding)


def set_initial_google_password(conn: psycopg.Connection, user: AuthenticatedUser, subject: str, password: str) -> None:
    password_hash = hash_password(password)
    with conn.transaction():
        updated = conn.execute(
            "SELECT auth_core.set_initial_google_password(%s, %s, %s, %s)",
            (user.user_id, user.tenant_id, subject, password_hash),
        ).fetchone()
        if updated is None or not updated[0]:
            raise AuthServiceError(409, "This account cannot set an initial password.")
