"""Workspace invitations never grant a role or replace identity verification."""
from app.auth import access_history

from app.auth.account_access import _lock_admin_access, confirm_admin_password
from app.auth.admin_security import reserve_shared
from app.auth.security import hmac_sha256_hex
from app.auth.service import AuthServiceError
from app.db.connection import actor_transaction


def directory(conn, actor, settings):
    with actor_transaction(conn, actor.tenant_id, actor.user_id, actor.role):
        rows = conn.execute(
            """SELECT invitation_id,email,expires_at,
                   CASE WHEN accepted_at IS NOT NULL THEN 'accepted'
                        WHEN revoked_at IS NOT NULL THEN 'revoked'
                        WHEN expires_at<=clock_timestamp() THEN 'expired' ELSE 'pending' END
               FROM auth_core.workspace_invitations WHERE tenant_id=%s
               ORDER BY (accepted_at IS NULL AND revoked_at IS NULL AND expires_at>now()) DESC,
                        created_at DESC""", (actor.tenant_id,),
        ).fetchall()
    return {"invite_only": settings.workspace_invite_only, "invitations": [
        dict(zip(("id", "email", "expires_at", "status"), row, strict=True)) for row in rows
    ]}


def manage(conn, actor, settings, sender, *, password, email=None, revoke_id=None):
    key = hmac_sha256_hex(settings.otp_hmac_secret, f"member-invite:{actor.tenant_id}:{actor.user_id}")
    if reserve_shared(conn, key, 10, 600):
        raise AuthServiceError(429, "Too many invitation changes. Try again in ten minutes.")
    tenant = actor.tenant_id
    with conn.transaction():
        _lock_admin_access(conn, tenant)
        with actor_transaction(conn, tenant, actor.user_id, actor.role):
            confirm_admin_password(conn, actor, password)
            if revoke_id:
                result = conn.execute(
                    """UPDATE auth_core.workspace_invitations SET revoked_at=now(),revoked_by=%s
                       WHERE invitation_id=%s AND tenant_id=%s AND accepted_at IS NULL AND revoked_at IS NULL
                       AND expires_at>clock_timestamp()""", (actor.user_id, revoke_id, tenant),
                )
                if not result.rowcount:
                    raise AuthServiceError(409, "Invitation unavailable. Refresh the list.")
                return {"status": "revoked"}
            email = email.strip().lower()
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (str(tenant)+email,))
            if conn.execute(
                """SELECT 1 FROM auth_core.users WHERE tenant_id=%s AND email_lower=%s AND
                   (is_verified OR NOT is_active OR membership<>'pending' OR admin_allowed OR role='admin')
                   UNION ALL SELECT 1 FROM auth_core.admin_invitations WHERE tenant_id=%s AND lower(email)=%s
                   AND accepted_at IS NULL AND revoked_at IS NULL AND expires_at>now()""",
                (tenant, email, tenant, email),
            ).fetchone():
                raise AuthServiceError(409, "Review existing access before inviting this address.")
            conn.execute(
                """UPDATE auth_core.workspace_invitations SET retired=true
                   WHERE tenant_id=%s AND email=%s AND accepted_at IS NULL AND revoked_at IS NULL
                   AND NOT retired AND expires_at<=clock_timestamp()""", (tenant, email),
            )
            row = conn.execute(
                """INSERT INTO auth_core.workspace_invitations(tenant_id,email,issued_by)
                   VALUES (%s,%s,%s) ON CONFLICT DO NOTHING RETURNING invitation_id""",
                (tenant, email, actor.user_id),
            ).fetchone()
            if not row:
                raise AuthServiceError(409, "A pending invitation already exists. Revoke it before reissuing.")
            attempt_id = access_history.attempt(conn, tenant, "invite", actor=actor.user_id, invitation=row[0])
    # Never hold the workspace lock while waiting for the mail provider.
    delivered = access_history.dispatch(sender, email, "invite", settings.app_public_origin, tenant, attempt_id, conn)
    return {"status": "pending", "id": row[0], "delivery": delivered}


def pending_notifications(conn, settings, sender, tasks, email):
    tenant = settings.default_tenant_id
    member, revision = conn.execute(
        """SELECT user_id, membership_revision FROM auth_core.users WHERE tenant_id=%s AND email_lower=lower(%s)""",
        (tenant, email),
    ).fetchone()
    admins = conn.execute(
        """SELECT user_id,email FROM auth_core.users WHERE tenant_id=%s AND role='admin' AND admin_allowed
           AND is_verified AND is_active AND membership='approved'""", (tenant,),
    ).fetchall()
    for recipient, address in [(member, email), *admins]:
        kind = "pending" if recipient == member else "review"
        attempt_id = access_history.attempt(conn, tenant, kind, member=member, recipient=recipient, revision=revision)
        tasks.add_task(access_history.dispatch, sender, address, kind, settings.app_public_origin, tenant, attempt_id)
