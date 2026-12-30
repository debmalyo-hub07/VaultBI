"""Failover exercises restricted to the two generated PostgreSQL instances."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from queue import Queue
import secrets
from threading import Barrier
from time import monotonic
import uuid

import psycopg
from psycopg import sql

from app.auth.security import hash_password
from app.auth.access_history import retry
from app.auth.service import AuthServiceError, authenticate_user, is_session_active
from app.config import Settings
from app.db import recovery as rec
from app.db import recovery_guard as guard
from app.db.connection import actor_transaction
from independent_recovery import check, operation


class Scenario:
    def __init__(self):
        self.password = secrets.token_urlsafe(24)

    def prepare(self, conn, tenants):
        self.tenants = tenants
        self.attempts = {}
        password = hash_password(self.password)
        conn.execute("UPDATE auth_core.users SET password_hash=%s", (password,))
        self.actors = conn.execute("""SELECT u.tenant_id,u.user_id,u.username,u.role,s.session_id,
            s.portal FROM auth_core.users u JOIN auth_core.refresh_sessions s USING(user_id)""").fetchall()
        for tenant in tenants:
            actors = {r[3]: r for r in self.actors if r[0] == tenant}
            admin, session = actors["admin"][1], actors["admin"][4]
            member = actors["finance_analyst"][1]
            conn.execute("""INSERT INTO auth_core.email_otp_tokens(otp_id,user_id,otp_hmac,expires_at)
                VALUES(gen_random_uuid(),%s,%s,now()+interval '1 hour')""", (member, secrets.token_hex(32)))
            conn.execute("""INSERT INTO auth_core.password_recovery VALUES
                (%s,'fixture',now()+interval '1 hour',5)""", (member,))
            conn.execute("""INSERT INTO auth_core.admin_signins VALUES
                (gen_random_uuid(),%s,'fixture','binding',now()+interval '1 hour',5)""", (admin,))
            conn.execute("""INSERT INTO auth_core.admin_invitations
                (invitation_id,tenant_id,email,issued_by,reason,secret_hmac,expires_at)
                VALUES(gen_random_uuid(),%s,'admin@example.test',%s,'test',%s,now()+interval '1 hour')""",
                         (tenant, admin, secrets.token_hex(32)))
            conn.execute("""INSERT INTO auth_core.role_change_approvals
                (tenant_id,actor_id,challenge_id,session_id,target_user_id,expected_role,new_role,
                code_hmac,expires_at) VALUES (%s,%s,gen_random_uuid(),%s,%s,'finance_analyst',
                'executive_viewer',%s,now()+interval '1 hour')""",
                         (tenant, admin, session, member, secrets.token_hex(32)))
            thread = uuid.uuid4()
            conn.execute("""INSERT INTO agent_core.chat_threads(thread_id,tenant_id,user_id,title,
                turn_token,turn_until) VALUES(%s,%s,%s,'fixture',gen_random_uuid(),now()+interval '1 hour')""",
                         (thread, tenant, member))
            for status in ("pending", "approved"):
                conn.execute("""INSERT INTO agent_core.hitl_approvals
                    (approval_id,thread_id,tenant_id,requested_by_user_id,requested_by_role,question_redacted,
                    proposed_sql,sql_hash_sha256,explain_total_cost,explain_plan_rows,trigger_reason,status)
                    VALUES(gen_random_uuid(),%s,%s,%s,'finance_analyst','fixture','SELECT 1',
                    repeat('0',64),1,1,'fixture',%s)""", (thread, tenant, member, status))
            attempt = uuid.uuid4()
            self.attempts[tenant] = attempt
            conn.execute("""INSERT INTO auth_core.workspace_mail
                (attempt_id,tenant_id,member_id,recipient_id,revision,kind)
                VALUES(%s,%s,%s,%s,0,'approved')""", (attempt, tenant, member, member))
            conn.execute("""INSERT INTO auth_core.workspace_mail_results(attempt_id,tenant_id,outcome)
                VALUES(%s,%s,'failed')""", (attempt, tenant))
            conn.execute("""INSERT INTO auth_core.workspace_mail(attempt_id,tenant_id,invitation_id,kind)
                SELECT gen_random_uuid(),tenant_id,invitation_id,'invite'
                FROM auth_core.workspace_invitations WHERE tenant_id=%s""", (tenant,))
        self.changed = []
        for index, role in enumerate(("admin", "finance_analyst", "executive_viewer", "compliance_officer")):
            user = uuid.uuid4()
            self.changed.append(user)
            conn.execute("""INSERT INTO auth_core.users(user_id,tenant_id,username,email,password_hash,
                role,admin_allowed,is_verified,membership) VALUES(%s,%s,%s,%s,%s,%s,%s,true,'approved')""",
                         (user, tenants[index % 2], f"changed{index}", f"changed{index}@example.test",
                          password, role, index == 0))
        conn.execute("INSERT INTO auth_core.google_identities(user_id,google_subject) VALUES(%s,'fixture')",
                     (self.changed[3],))
        self.baseline = guard.account_state(conn)

    def record(self, conn, digest):
        with conn.transaction():
            conn.execute("UPDATE auth_core.users SET admin_allowed=false WHERE user_id=%s", (self.changed[0],))
            conn.execute("UPDATE auth_core.users SET membership='removed' WHERE user_id=%s", (self.changed[1],))
            conn.execute("UPDATE auth_core.users SET password_hash=%s WHERE user_id=%s",
                         (hash_password(secrets.token_hex(20)), self.changed[2]))
            conn.execute("DELETE FROM auth_core.google_identities WHERE user_id=%s", (self.changed[3],))
            self.evidence = guard.checkpoint(conn, digest, self.baseline)
            self.pin = self.evidence.fingerprint()
        fence(conn)


def fence(conn):
    db = sql.Identifier(conn.info.dbname)
    with conn.transaction():
        conn.execute(sql.SQL("ALTER DATABASE {} CONNECTION LIMIT 0").format(db))
        conn.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC,drill_runtime").format(db))
    guard.fenced(conn, rec._cluster(conn))


def runtime(cluster, name):
    return psycopg.connect(**dict(rec._local(cluster.dsn(name)), user="drill_runtime",
                                 password=cluster.runtime_password), autocommit=True)


def reverse(active, name, standby, approved):
    """Refuse to start the peer if any tracked records or permissions changed."""
    with operation(active, standby):
        standby.require_offline()
        with active.connect(name) as conn, conn.transaction():
            guard.fenced(conn, active.identity)
            guard.require_receipt(conn, active.identity)
            check(rec._inventory(conn) == approved, "New writes require reconciliation before reversal.")
        active.stop()
        standby.start()


@contextmanager
def route(cluster, name, peer, approved):
    """Hold the drill lock until runtime access is closed again."""
    with operation(cluster, peer), cluster.connect(name) as conn:
        peer.require_offline()
        guard.fenced(conn, cluster.identity)
        with conn.transaction():
            guard.require_receipt(conn, cluster.identity)
            check(rec._inventory(conn) == approved, "Changed database requires reconciliation.")
        db = sql.Identifier(name)
        with conn.transaction():
            conn.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO drill_runtime").format(db))
            # PostgreSQL counts this operator backend when admitting the two readers.
            conn.execute(sql.SQL("ALTER DATABASE {} CONNECTION LIMIT 3").format(db))
        try:
            with runtime(cluster, name) as api:
                yield api
        finally:
            fence(conn)


def validate_actor(api, scenario, actor, expected):
    tenant, user, alias, role, session, portal = actor
    check(not is_session_active(api, session_id=session, user_id=user, portal=portal), "Stale session.")
    settings = Settings(app_env="test", default_tenant_id=tenant, jwt_secret_key=secrets.token_hex(32),
                        otp_hmac_secret=secrets.token_hex(32), access_token_ttl_minutes=15,
                        refresh_token_ttl_days=7, otp_ttl_minutes=10, otp_max_attempts=5,
                        otp_resend_cooldown_seconds=0, cookie_secure=False, email_otp_provider="console",
                        gmail_sender_email="", gmail_oauth_client_id="", gmail_oauth_client_secret="",
                        gmail_oauth_refresh_token="", brevo_api_key="", brevo_sender_email="")
    login = authenticate_user(api, identifier=alias, password=scenario.password, settings=settings,
                              expected_portal=portal)
    if portal == "user":
        check(is_session_active(api, session_id=login.session_id, user_id=user, portal=portal), "Login failed.")
    else:
        check(not hasattr(login, "session_id"), "Admin challenge bypass.")
        class NoDelivery:
            def send_workspace(self, **kwargs):
                raise AssertionError("Unexpected mail replay")

        try:
            retry(api, login, settings, NoDelivery(), scenario.attempts[tenant], scenario.password)
        except AuthServiceError as exc:
            check(exc.status_code == 409 and "obsolete" in exc.detail, "Wrong retry failure.")
        else:
            raise AssertionError("Restored retry was accepted")
    validate_report(api, actor, expected)


def validate_report(api, actor, expected):
    tenant, user, _, role, _, _ = actor
    roles = {"admin": "bi_admin_role", "finance_analyst": "bi_finance_role",
             "compliance_officer": "bi_compliance_role", "executive_viewer": "bi_exec_role"}
    with actor_transaction(api, tenant, user, role):
        api.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(roles[role])))
        if role == "executive_viewer":
            query = """SELECT tenant_id,kpi_date,currency,merchant_tier,gpv_minor
                       FROM bi_views.v_bi_exec_kpis ORDER BY 1,2,3,4"""
        else:
            query = """SELECT tenant_id,effective_date,currency,merchant_tier,
                       coalesce(sum(gross_amount_minor) FILTER
                       (WHERE txn_type IN ('sale','capture') AND status='settled'),0)
                       FROM bi_views.v_bi_txn_summary GROUP BY 1,2,3,4 ORDER BY 1,2,3,4"""
        rows = api.execute(query).fetchall()
        check(rows and rows == expected[tenant, role == "executive_viewer"], "Financial or tenant mismatch.")


def concurrent_reports(cluster, name, api, actors, expected):
    """Exercise both restricted slots with 20 synchronized readers sharing tenant contexts."""
    slots = Queue()
    gate = Barrier(20, timeout=15)

    def read(index):
        gate.wait()
        started = monotonic()
        db = slots.get(timeout=10)
        try:
            validate_report(db, actors[index % len(actors)], expected)
            check(db.execute("SELECT nullif(current_setting('app.tenant_id', true),'')").fetchone()
                  == (None,), "Tenant context leaked between requests.")
            return monotonic() - started
        finally:
            slots.put(db)

    with runtime(cluster, name) as second, ThreadPoolExecutor(max_workers=20) as workers:
        slots.put(api)
        slots.put(second)
        durations = sorted(workers.map(read, range(20)))
        check(slots.qsize() == 2, "Runtime slots were not released.")
        print(f"Recovered database reports={len(durations)} p95_ms={durations[18]*1000:.1f} "
              f"max_ms={durations[-1]*1000:.1f}")


def reports(conn, tenants):
    results = {}
    for tenant in tenants:
        rows = conn.execute("""SELECT t.tenant_id,t.effective_date,t.currency,m.merchant_tier,
            sum(CASE WHEN t.status='settled' AND t.txn_type IN ('sale','capture')
                THEN t.gross_amount_minor ELSE 0 END),count(DISTINCT t.merchant_id)
            FROM fintech_core.transactions t JOIN fintech_core.merchants m USING(merchant_id,tenant_id)
            WHERE t.tenant_id=%s GROUP BY 1,2,3,4 ORDER BY 1,2,3,4""", (tenant,)).fetchall()
        results[tenant, False] = [row[:-1] for row in rows]
        results[tenant, True] = [row[:-1] for row in rows if row[-1] >= 5]
    return results
