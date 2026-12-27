"""Administrator timeline and append-only workspace email attempts."""
import logging
import uuid

import httpx
import psycopg

from app.auth.account_access import confirm_admin_password
from app.auth.admin_security import reserve_shared
from app.auth.email_otp import EmailDeliveryError
from app.auth.email_templates import workspace_message
from app.auth.security import hmac_sha256_hex
from app.auth.service import AuthServiceError
from app.db.connection import actor_transaction, connect_runtime

logger = logging.getLogger(__name__)


def history(conn, actor, filters):
    terms = ["tenant_id=%s"]
    params = [actor.tenant_id]
    if filters.category:
        terms.append("category=%s")
        params.append(filters.category)
    if filters.member_id:
        terms.append("member_id=%s")
        params.append(filters.member_id)
    if filters.actor_id:
        terms.append("actor_id=%s")
        params.append(filters.actor_id)
    if filters.failed_only:
        terms.append("category='notification' AND new_value='failed'")
    if filters.search.strip():
        terms.append("""strpos(lower(concat_ws(' ',actor,member,action,previous_value,new_value,recipient)),lower(%s))>0""")
        params.append(filters.search.strip())
    if filters.cursor:
        terms.append("(occurred_at,event_key)<(%s,%s)")
        params.extend([filters.cursor.at, filters.cursor.key])
    with actor_transaction(conn, actor.tenant_id, actor.user_id, actor.role):
        rows = conn.execute(
            """SELECT event_key,occurred_at,category,action,actor_id,actor,member_id,member,
                      previous_value,new_value,reason,revision,recipient,retry_id
               FROM auth_core.access_history WHERE """ + " AND ".join(terms) +
            " ORDER BY occurred_at DESC,event_key DESC LIMIT 26", params,
        ).fetchall()
    columns = ("id","at","category","action","actor_id","actor","member_id","member",
               "previous","current","reason","revision","recipient","retry_id")
    return {"events": [dict(zip(columns, row, strict=True)) for row in rows[:25]],
            "next": {"at": rows[24][1], "key": rows[24][0]} if len(rows)>25 else None}


def attempt(conn, tenant, kind, *, actor=None, member=None, recipient=None, revision=None,
            invitation=None, parent=None):
    attempt_id = uuid.uuid4()
    conn.execute("SELECT set_config('app.tenant_id',%s,true)", (str(tenant),))
    result = conn.execute(
        """INSERT INTO auth_core.workspace_mail
           (attempt_id,tenant_id,actor_id,member_id,recipient_id,revision,invitation_id,kind,retry_of)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
        (attempt_id,tenant,actor,member,recipient,revision,invitation,kind,parent),
    )
    if not result.rowcount:
        raise AuthServiceError(409, "This attempt has already been retried. Refresh history.")
    return attempt_id


def dispatch(sender, email, kind, origin, tenant, attempt_id, conn=None):
    try:
        outcome = sender.send_workspace(to_email=email, message=workspace_message(kind, origin))
    except (EmailDeliveryError, httpx.HTTPError, ValueError):
        outcome = "failed"
        logger.warning("Workspace notification failed for %s", kind)

    def record(db):
        with db.transaction():
            db.execute("SELECT set_config('app.tenant_id',%s,true)", (str(tenant),))
            db.execute("""INSERT INTO auth_core.workspace_mail_results(attempt_id,tenant_id,outcome)
                          VALUES (%s,%s,%s)""", (attempt_id,tenant,outcome))

    try:
        if conn is None:
            # Background tasks must not reuse a released request connection.
            with connect_runtime() as db:
                record(db)
        else:
            record(conn)
    except psycopg.Error:
        logger.warning("Workspace notification outcome unconfirmed")
    return outcome


def retry(conn, actor, settings, sender, source, password):
    tenant = actor.tenant_id
    key = hmac_sha256_hex(settings.otp_hmac_secret, f"mail-retry:{tenant}:{actor.user_id}")
    if reserve_shared(conn, key, 5, 600):
        raise AuthServiceError(429, "Too many retries. Try again in ten minutes.")
    with actor_transaction(conn, tenant, actor.user_id, actor.role):
        confirm_admin_password(conn, actor, password)
        row = conn.execute(
            """SELECT m.kind,m.member_id,m.recipient_id,m.revision,m.invitation_id
               FROM auth_core.workspace_mail m JOIN auth_core.workspace_mail_results r
                 ON m.attempt_id=r.attempt_id AND m.tenant_id=r.tenant_id
               WHERE m.tenant_id=%s AND m.attempt_id=%s AND r.outcome='failed'""",
            (tenant,source),
        ).fetchone()
        if not row:
            raise AuthServiceError(404, "Failed notification unavailable.")
        kind, member, recipient, revision, invitation = row
        if invitation:
            address = conn.execute(
                """SELECT email FROM auth_core.workspace_invitations WHERE tenant_id=%s AND invitation_id=%s
                   AND accepted_at IS NULL AND revoked_at IS NULL AND NOT retired AND expires_at>clock_timestamp()
                   FOR SHARE""", (tenant, invitation),
            ).fetchone()
        else:
            state = {"review": "pending", "declined": "removed"}.get(kind, kind)
            address = conn.execute(
                """SELECT r.email FROM auth_core.users m JOIN auth_core.users r ON r.tenant_id=m.tenant_id
                   WHERE m.tenant_id=%s AND m.user_id=%s AND m.membership_revision=%s AND m.membership=%s
                     AND m.is_active AND m.is_verified AND r.user_id=%s AND r.is_active AND r.is_verified
                     AND (CASE WHEN %s='review' THEN r.role='admin' AND r.admin_allowed AND r.membership='approved'
                               ELSE r.user_id=m.user_id END) FOR SHARE OF r,m""",
                (tenant,member,revision,state,recipient,kind),
            ).fetchone()
        if not address:
            raise AuthServiceError(409, "Access or invitation status changed. This notification is obsolete.")
        new_id = attempt(conn, tenant, kind, actor=actor.user_id, member=member, recipient=recipient,
                         revision=revision, invitation=invitation, parent=source)
    return {"delivery": dispatch(sender, address[0], kind, settings.app_public_origin, tenant, new_id, conn)}
