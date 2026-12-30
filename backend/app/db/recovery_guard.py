"""Operator-only controls for fenced, disposable VaultBI recovery rehearsals."""

import hashlib
import re
from dataclasses import dataclass

from app.db.recovery import RecoveryError, _cluster, _inventory, _role_digest


def require(value, reason):
    if not value:
        raise RecoveryError(reason)


def fenced(conn, identity):
    """Require an exclusive operator connection. Fail before making changes."""
    require(conn.info.host == conn.info.hostaddr == "127.0.0.1" and
            re.fullmatch(r"vaultbi_test_(bootstrap|drill_[0-9a-f]{32})", conn.info.dbname)
            and _cluster(conn) == identity, "Unexpected recovery database.")
    require(conn.execute("""
        SELECT datconnlimit=0 AND NOT has_database_privilege('drill_runtime',d.oid,'CONNECT')
          AND NOT EXISTS (SELECT FROM pg_stat_activity WHERE datid=d.oid
                          AND pid<>pg_backend_pid() AND backend_type='client backend')
        FROM pg_database d WHERE datname=current_database()
    """).fetchone() == (True,), "Recovery database is not isolated.")


def account_state(conn):
    # Only opaque comparisons leave the database reader. Never copy passwords
    # or Google identity values into the incident record.
    rows = conn.execute("""
        SELECT u.tenant_id,u.user_id,u.role,u.admin_allowed,u.is_active,u.is_verified,
               u.membership,u.membership_revision,u.password_hash,u.email_lower,
               u.username_lower,g.google_subject
        FROM auth_core.users u LEFT JOIN auth_core.google_identities g USING(user_id)
        ORDER BY u.tenant_id,u.user_id
    """).fetchall()
    return {(t, u): hashlib.sha256(repr(fields).encode()).digest() for t, u, *fields in rows}


def financial_state(conn):
    # Includes identity sequence positions and per-row hashes. _inventory also
    # checks entry balance separately for every tenant and currency.
    inventory = _inventory(conn)
    return {k: v for k, v in inventory["relations"].items() if k.startswith("fintech_core.")}


@dataclass(frozen=True, repr=False)
class Evidence:
    source: int
    archive: str
    roles: str
    baseline: dict
    accounts: dict
    financial: dict
    entries: tuple
    postings: tuple

    def fingerprint(self):
        """Pin separately at capture time in the trusted drill coordinator."""
        return hashlib.sha256(repr((self.source, self.archive, self.roles, self.baseline, self.accounts, self.financial,
                                    self.entries, self.postings)).encode()).digest()


def checkpoint(conn, archive, baseline):
    """Capture the known synthetic delta while the source is quiesced."""
    entries = conn.execute("""SELECT entry_id,tenant_id,idempotency_key,entry_type,posted_at
        FROM fintech_core.ledger_entries WHERE idempotency_key='drill-after'
        ORDER BY tenant_id""").fetchall()
    postings = conn.execute("""SELECT posting_id,p.tenant_id,p.entry_id,account_id,currency,
        direction,amount_minor,p.posted_at FROM fintech_core.ledger_postings p
        JOIN fintech_core.ledger_entries e USING(tenant_id,entry_id)
        WHERE e.idempotency_key='drill-after' ORDER BY posting_id""").fetchall()
    return Evidence(_cluster(conn), archive, _role_digest(conn), baseline.copy(), account_state(conn), financial_state(conn),
                    tuple(entries), tuple(postings))


def reconcile(conn, evidence):
    """Replay only the pinned, synthetic journal. Any other difference blocks release."""
    current = financial_state(conn)
    if current != evidence.financial:
        # nextval survives transaction rollback. Reject a partially replayed
        # target before another INSERT can advance its sequence again.
        last, called = current["fintech_core.ledger_postings_posting_id_seq"]
        first = last + int(called)
        require(evidence.postings and all(row[0] == first + index
                for index, row in enumerate(evidence.postings)),
                "Ledger sequence mismatch. Rebuild the target.")
        for row in evidence.entries:
            conn.execute("""INSERT INTO fintech_core.ledger_entries
                (entry_id,tenant_id,idempotency_key,entry_type,posted_at)
                VALUES (%s,%s,%s,%s,%s)""", row)
        for posting_id, *row in evidence.postings:
            actual = conn.execute("""INSERT INTO fintech_core.ledger_postings
                (tenant_id,entry_id,account_id,currency,direction,amount_minor,posted_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING posting_id""", row).fetchone()
            require(actual == (posting_id,), "Ledger sequence mismatch. Rebuild the target.")
        conn.execute("SET CONSTRAINTS ALL IMMEDIATE")
        require(financial_state(conn) == evidence.financial, "Unreconciled financial change.")


def require_receipt(conn, identity):
    require(conn.execute("SELECT to_regclass('vaultbi_migrations.drill_receipt')").fetchone()[0],
            "Quarantine receipt required.")
    require(conn.execute("SELECT cluster_id,roles FROM vaultbi_migrations.drill_receipt").fetchall()
            == [(identity, _role_digest(conn))], "Recovery role or cluster mismatch.")


def quarantine(conn, identity, source, archive, evidence, pin):
    """Run before granting runtime access. Discard a failed target, including its sequences."""
    require(isinstance(evidence, Evidence) and evidence.source == source
            and evidence.archive == archive and evidence.accounts and evidence.financial
            and evidence.fingerprint() == pin,
            "Missing or mismatched recovery evidence.")
    with conn.transaction():
        require(conn.execute("SELECT pg_try_advisory_xact_lock(47301, 1)").fetchone()[0],
                "Another recovery operator is active.")
        fenced(conn, identity)
        require(conn.execute("SELECT to_regclass('vaultbi_migrations.drill_receipt')").fetchone()[0] is None,
                "Recovery already completed.")
        require(_role_digest(conn) == evidence.roles, "Unexpected role change.")
        restored = account_state(conn)
        require(restored.keys() == evidence.accounts.keys() == evidence.baseline.keys(),
                "Incomplete account register.")
        require(restored == (evidence.accounts if identity == source else evidence.baseline),
                "Account state differs from the checkpoint.")
        denied = [user for tenant, user in restored
                  if evidence.baseline[tenant, user] != evidence.accounts[tenant, user]]
        if denied:
            conn.execute("""UPDATE auth_core.users SET is_active=false,admin_allowed=false,
                membership='removed',password_hash='!recovery-locked'
                WHERE user_id=ANY(%s)""", (denied,))
            conn.execute("DELETE FROM auth_core.google_identities WHERE user_id=ANY(%s)", (denied,))
        # Invalidate failed membership-mail retries without rewriting historical receipts.
        conn.execute("UPDATE auth_core.users SET membership_revision=membership_revision+1")
        conn.execute("""UPDATE auth_core.refresh_sessions SET revoked_at=coalesce(revoked_at,now()),
                      previous_token_hmac=NULL,previous_token_until=NULL,browser_binding=NULL""")
        conn.execute("UPDATE auth_core.email_otp_tokens SET consumed_at=now() WHERE consumed_at IS NULL")
        conn.execute("DELETE FROM auth_core.password_recovery")
        conn.execute("DELETE FROM auth_core.admin_signins")
        conn.execute("UPDATE auth_core.role_change_approvals SET consumed_at=now() WHERE consumed_at IS NULL")
        conn.execute("""UPDATE auth_core.admin_invitations SET revoked_at=now()
                      WHERE accepted_at IS NULL AND revoked_at IS NULL""")
        conn.execute("""UPDATE auth_core.workspace_invitations SET revoked_at=now(),retired=true
                      WHERE accepted_at IS NULL AND revoked_at IS NULL""")
        conn.execute("""UPDATE agent_core.hitl_approvals SET status='expired',
                      decision_reason='Recovery requires fresh approval',decided_at=now()
                      WHERE status IN ('pending','approved')""")
        conn.execute("UPDATE agent_core.chat_threads SET turn_token=NULL,turn_until=NULL")
        require(not conn.execute("""SELECT EXISTS (
            SELECT FROM auth_core.users GROUP BY tenant_id HAVING count(*) FILTER (
                WHERE role='admin' AND admin_allowed AND is_active AND is_verified
                  AND membership='approved')=0)""").fetchone()[0], "No verified administrator.")
        reconcile(conn, evidence)
        # Local drill databases only. The receipt commits with the quarantine,
        # and the normal inventory includes it in subsequent cutover checks.
        conn.execute("""CREATE TABLE vaultbi_migrations.drill_receipt (
            cluster_id bigint PRIMARY KEY, roles text NOT NULL, archive text NOT NULL,
            denied integer NOT NULL, completed_at timestamptz DEFAULT clock_timestamp())""")
        conn.execute("REVOKE ALL ON vaultbi_migrations.drill_receipt FROM PUBLIC")
        conn.execute("""INSERT INTO vaultbi_migrations.drill_receipt(cluster_id,roles,archive,denied)
                      VALUES (%s,%s,%s,%s)""", (identity, _role_digest(conn), archive, len(denied)))
        return len(denied)
