"""Explicit opt-in because these checks start local PostgreSQL servers."""

from dataclasses import replace
import errno
import hashlib
import os
from pathlib import Path
import tempfile
import time

from cryptography.fernet import Fernet
import pytest

from app.db import recovery as rec
from app.db.migrate import MigrationError


@pytest.fixture
def scenario():
    from recovery_cutover import Scenario
    return Scenario()


pytestmark = pytest.mark.skipif(os.getenv("VAULTBI_INDEPENDENT_DRILL") != "1",
                                reason="Requires local PostgreSQL 18 server tools and explicit opt-in.")


@pytest.fixture
def drill(monkeypatch, request):
    for key in list(os.environ):
        if key.startswith(("PG", "DATABASE_", "VAULTBI_", "BREVO", "GMAIL", "GOOGLE", "GROQ")):
            monkeypatch.delenv(key)
    for name, value in dict(PYTHON_DOTENV_DISABLED="1", APP_ENV="test", EMAIL_OTP_PROVIDER="console",
                            LLM_MODE="off").items():
        monkeypatch.setenv(name, value)
    import independent_recovery as rehearsal

    with tempfile.TemporaryDirectory(prefix="vaultbi-drill-") as folder:
        root = Path(folder)
        with rehearsal.fresh_cluster(root / "source") as source:
            scenario = request.getfixturevalue("scenario") if "scenario" in request.fixturenames else None
            snapshot = rehearsal.capture(source, root, scenario)
            with rehearsal.fresh_cluster(root / "destination", source.port) as destination:
                yield rehearsal, source, destination, snapshot


@pytest.mark.parametrize("run", ["cold", "repeat"])
def test_independent_restore(drill, run):
    rehearsal, source, destination, snapshot = drill
    ready = time.monotonic()
    name = rehearsal.restore_offline(source, destination, snapshot)
    end = time.monotonic()
    with destination.connect(name) as conn:
        assert conn.execute("SELECT count(DISTINCT tenant_id),count(DISTINCT role),count(*) FROM auth_core.users").fetchone() == (2, 4, 8)
        assert conn.execute("SELECT count(*) FROM auth_core.refresh_sessions").fetchone() == (8,)
        assert conn.execute("SELECT count(*) FROM auth_core.workspace_invitations").fetchone() == (2,)
    print(f"{run} backup-window={snapshot.outage-snapshot.start:.2f}s "
          f"provision={ready-snapshot.outage:.2f}s restore-check={end-ready:.2f}s "
          f"offline-to-verified={end-snapshot.outage:.2f}s buckets={len(snapshot.totals)} "
          f"lost-USD-minor={snapshot.loss_minor} encrypted-bytes={snapshot.copy.stat().st_size}")


def test_failure_containment(drill, monkeypatch):
    rehearsal, source, destination, snapshot = drill
    original = snapshot.copy.read_bytes()
    damaged = snapshot.copy.with_suffix(".bad")
    damaged.write_bytes(original[:-40])
    with destination.connect() as admin:
        listing = "SELECT datname FROM pg_database ORDER BY datname"
        before = admin.execute(listing).fetchall()

        def blocked(reason, candidate=snapshot, target=destination):
            with pytest.raises(rec.RecoveryError, match=reason):
                rehearsal.restore_offline(source, target, candidate)
            assert admin.execute(listing).fetchall() == before
            assert snapshot.copy.read_bytes() == original

        blocked("Copy mismatch", replace(snapshot, copy=damaged))
        blocked("authentication", replace(snapshot, key=Fernet.generate_key()))
        blocked("Invalid cluster", replace(snapshot, source_id=destination.identity))
        blocked("Wrong destination", target=replace(destination, identity=destination.identity + 1))
        blocked("Incompatible bootstrap", replace(snapshot, reference={}))
        with pytest.raises(rec.RecoveryError, match="original disposable cluster"):
            rec.restore(destination.dsn(), snapshot.copy, snapshot.key)
        admin.execute("REVOKE bi_exec_role FROM vaultbi_api")
        try:
            blocked("role membership")
        finally:
            admin.execute("GRANT bi_exec_role TO vaultbi_api WITH INHERIT FALSE, SET TRUE")
        tool = rec._tool
        for failure in (InterruptedError("cancelled"), OSError(errno.ENOSPC, "simulated full disk")):
            def interrupt(name, *args, **kwargs):
                if name == "pg_restore":
                    raise failure
                return tool(name, *args, **kwargs)

            with monkeypatch.context() as patch:
                patch.setattr(rec, "_tool", interrupt)
                with pytest.raises(OSError) as caught:
                    rehearsal.restore_offline(source, destination, snapshot)
                assert caught.value is failure
            assert admin.execute(listing).fetchall() == before
        blocked("ledger mismatch", replace(snapshot, totals=[]))
        assert hashlib.sha256(snapshot.copy.read_bytes()).hexdigest() == snapshot.digest
        assert (source.directory / "original.vbi").read_bytes() == original
        rehearsal.restore_offline(source, destination, snapshot)
        # Keep destructive catalog faults last. Re-granting SELECT can change
        # ACL order and therefore the exact schema fingerprint.
        before = admin.execute(listing).fetchall()
        admin.execute("REVOKE SELECT ON bi_views.v_bi_txn_summary FROM bi_finance_role")
        blocked("Incompatible bootstrap")
        admin.execute("UPDATE vaultbi_migrations.history SET checksum=repeat('0',64) WHERE version=1")
        with pytest.raises(MigrationError, match="history mismatch"):
            rehearsal.restore_offline(source, destination, snapshot)
        assert admin.execute(listing).fetchall() == before
        admin.execute("ALTER ROLE bi_finance_role RENAME TO missing_finance")
        blocked("Missing or privileged")


def test_recovery_cutover(drill, scenario):
    import psycopg
    import recovery_cutover as cut
    from app.db import recovery_guard as guard
    from app.db.connection import actor_transaction, ActorPermissionChanged

    rehearsal, source, destination, snapshot = drill
    name = rehearsal.restore_offline(source, destination, snapshot)
    evidence = scenario.evidence
    with destination.connect(name) as db:
        for invalid in (None, replace(evidence, archive="stale"), replace(evidence, accounts={}),
                        replace(evidence, accounts=guard.account_state(db))):
            with pytest.raises(rec.RecoveryError):
                guard.quarantine(db, destination.identity, source.identity, snapshot.digest, invalid, scenario.pin)
        assert db.execute("SELECT count(*) FROM auth_core.refresh_sessions WHERE revoked_at IS NULL").fetchone() == (8,)
        assert guard.quarantine(db, destination.identity, source.identity, snapshot.digest, evidence, scenario.pin) == 4
        assert db.execute("""SELECT count(*) FROM auth_core.users WHERE user_id=ANY(%s)
                          AND NOT is_active AND NOT admin_allowed AND membership='removed'""",
                          (scenario.changed,)).fetchone() == (4,)
        assert db.execute("""SELECT
            (SELECT count(*) FROM auth_core.google_identities),
            (SELECT count(*) FROM auth_core.email_otp_tokens WHERE consumed_at IS NULL),
            (SELECT count(*) FROM auth_core.admin_signins),
            (SELECT count(*) FROM auth_core.password_recovery),
            (SELECT count(*) FROM auth_core.admin_invitations WHERE revoked_at IS NULL),
            (SELECT count(*) FROM auth_core.workspace_invitations WHERE revoked_at IS NULL),
            (SELECT count(*) FROM auth_core.role_change_approvals WHERE consumed_at IS NULL),
            (SELECT count(*) FROM agent_core.hitl_approvals WHERE status<>'expired'),
            (SELECT count(*) FROM agent_core.chat_threads WHERE turn_token IS NOT NULL OR turn_until IS NOT NULL),
            (SELECT count(*) FROM auth_core.workspace_mail m JOIN auth_core.users u
             ON m.member_id=u.user_id AND m.revision=u.membership_revision)""").fetchone() == (0,) * 10
        assert db.execute("SELECT count(*) FROM auth_core.workspace_mail").fetchone() == (4,)
        with db.transaction():
            approved = rec._inventory(db)
        expected = cut.reports(db, scenario.tenants)

    with cut.route(destination, name, source, approved) as api:
        assert api.execute("SELECT current_database()").fetchone() == (name,)
    with pytest.raises(psycopg.OperationalError):
        cut.runtime(destination, name)
    with destination.connect(name) as db, db.transaction():
        assert rec._inventory(db) == approved
    cut.reverse(destination, name, source, approved)
    with source.connect() as db:
        assert guard.quarantine(db, source.identity, source.identity, snapshot.digest, evidence, scenario.pin) == 4
        with db.transaction():
            fallback = rec._inventory(db)
    with cut.route(source, "vaultbi_test_bootstrap", destination, fallback) as api:
        assert api.execute("SELECT current_database()").fetchone() == ("vaultbi_test_bootstrap",)
    cut.reverse(source, "vaultbi_test_bootstrap", destination, fallback)
    with cut.route(destination, name, source, approved) as api:
        cut.concurrent_reports(destination, name, api, scenario.actors, expected)
        for actor in scenario.actors:
            cut.validate_actor(api, scenario, actor, expected)
            peer = next(t for t in scenario.tenants if t != actor[0])
            with pytest.raises(ActorPermissionChanged), actor_transaction(api, peer, actor[1], actor[3]):
                pytest.fail("Actor crossed tenant boundary")
        for user, tenant, role in api.execute("""SELECT user_id,tenant_id,role FROM auth_core.users
                                             WHERE user_id=ANY(%s)""", (scenario.changed,)).fetchall():
            with pytest.raises(ActorPermissionChanged), actor_transaction(api, tenant, user, role):
                pytest.fail("Changed account regained access")
    with pytest.raises(rec.RecoveryError, match="reconciliation"), cut.route(destination, name, source, approved):
        pytest.fail("Stale approval accepted after new writes")
    with pytest.raises(rec.RecoveryError, match="New writes"):
        cut.reverse(destination, name, source, approved)
    source.require_offline()
    with destination.connect(name) as db:
        guard.fenced(db, destination.identity)


@pytest.mark.parametrize("cycle", [1, 2])
def test_resilience(drill, scenario, cycle, monkeypatch):
    """Each cycle starts with two new server identities and a new archive."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    import psycopg
    import recovery_cutover as cut
    from app.db import recovery_guard as guard

    rehearsal, source, destination, snapshot = drill
    evidence = scenario.evidence
    start = time.monotonic()
    name = rehearsal.restore_offline(source, destination, snapshot)

    def quarantine(db, record=evidence):
        return guard.quarantine(db, destination.identity, source.identity, snapshot.digest,
                                record, record.fingerprint())

    def inventory(db):
        with db.transaction():
            guard.fenced(db, destination.identity)
            return rec._inventory(db)

    with destination.connect(name) as db:
        untouched = inventory(db)
    with pytest.raises(rec.RecoveryError, match="receipt"), cut.route(destination, name, source, untouched):
        pytest.fail("Unprocessed database was opened")
    with destination.connect(name) as db:
        partial = dict(evidence.accounts)
        partial.pop(next(iter(partial)))
        with pytest.raises(rec.RecoveryError, match="Incomplete account register"):
            quarantine(db, replace(evidence, accounts=partial))
        with pytest.raises(rec.RecoveryError, match="Account state differs"):
            quarantine(db, replace(evidence, baseline=evidence.accounts))
        revoked = dict(evidence.accounts)
        for tenant, user, _, role, *_ in scenario.actors:
            if tenant == scenario.tenants[0] and role == "admin":
                revoked[tenant, user] = bytes(32)
        with pytest.raises(rec.RecoveryError, match="No verified administrator"):
            quarantine(db, replace(evidence, accounts=revoked))
        assert inventory(db) == untouched

        with destination.connect(name) as other, other.transaction():
            other.execute("SELECT pg_advisory_xact_lock(47301, 1)")
            with pytest.raises(rec.RecoveryError, match="Another recovery operator"):
                quarantine(db)
        # Cancel the actual PostgreSQL statement while account changes are uncommitted.
        def interrupt(conn, record):
            assert not conn.execute("SELECT FROM auth_core.refresh_sessions WHERE revoked_at IS NULL").fetchall()
            conn.execute("SET LOCAL statement_timeout='50ms'")
            conn.execute("SELECT pg_sleep(1)")

        with monkeypatch.context() as patch:
            patch.setattr(guard, "reconcile", interrupt)
            for _ in range(2):
                with pytest.raises(psycopg.errors.QueryCanceled):
                    quarantine(db)
                assert inventory(db) == untouched

        # A later interruption rolls back rows but cannot roll back nextval().
        original = guard.reconcile
        def after_replay(conn, record):
            original(conn, record)
            raise InterruptedError("interrupted after replay")

        with monkeypatch.context() as patch:
            patch.setattr(guard, "reconcile", after_replay)
            with pytest.raises(InterruptedError):
                quarantine(db)
        changed = inventory(db)
        assert {k for k, v in changed["relations"].items() if v != untouched["relations"][k]} == {
            "fintech_core.ledger_postings_posting_id_seq"}
        with pytest.raises(rec.RecoveryError, match="sequence mismatch"):
            quarantine(db)
        assert inventory(db) == changed
        assert db.execute("SELECT to_regclass('vaultbi_migrations.drill_receipt')").fetchone() == (None,)

    # Never reset a sequence on the failed copy. Recover to a different empty database.
    fresh = rehearsal.restore_offline(source, destination, snapshot)
    assert fresh != name
    with destination.connect(fresh) as db:
        # Change an attribute outside the eight fixed group roles, then undo it.
        db.execute("ALTER ROLE drill_runtime CONNECTION LIMIT 1")
        try:
            with pytest.raises(rec.RecoveryError, match="Unexpected role change"):
                quarantine(db)
        finally:
            db.execute("ALTER ROLE drill_runtime CONNECTION LIMIT -1")
        assert quarantine(db) == 4
        approved = inventory(db)
        with pytest.raises(rec.RecoveryError, match="already completed"):
            quarantine(db)
        assert inventory(db) == approved
        size = db.execute("SELECT pg_database_size(current_database())").fetchone()[0]

    # All contenders try while the first operator holds the complete route.
    gate = Barrier(5, timeout=15)
    def contend(index):
        gate.wait()
        with pytest.raises(rec.RecoveryError, match="Another recovery operator"):
            if index == 0:
                cut.reverse(destination, fresh, source, approved)
            elif index == 1:
                rehearsal.restore_offline(source, destination, snapshot)
            else:
                with cut.route(destination, fresh, source, approved):
                    pytest.fail("Second route opened")

    with pytest.raises(InterruptedError):
        with cut.route(destination, fresh, source, approved) as api:
            with ThreadPoolExecutor(max_workers=4) as pool:
                tasks = [pool.submit(contend, i) for i in range(4)]
                gate.wait()
                for task in tasks:
                    task.result(timeout=20)
            assert api.execute("SELECT current_database()").fetchone() == (fresh,)
            raise InterruptedError("interrupted route")
    with pytest.raises(psycopg.OperationalError):
        cut.runtime(destination, fresh)
    with destination.connect(fresh) as db:
        assert inventory(db) == approved
        before = rehearsal.ledger(db)
        rehearsal.marker(db, scenario.tenants, "new-write", 2501)
        assert rehearsal.ledger(db) == [(t, c, n + (c == "USD"), v + (2501 if c == "USD" else 0))
                                        for t, c, n, v in before]
        written = inventory(db)
    with pytest.raises(rec.RecoveryError, match="New writes"):
        cut.reverse(destination, fresh, source, approved)
    with pytest.raises(rec.RecoveryError, match="reconciliation"), cut.route(destination, fresh, source, approved):
        pytest.fail("Stale route was reused")
    source.require_offline()
    with destination.connect(fresh) as db:
        assert inventory(db) == written
        assert db.execute("""SELECT count(*) FROM pg_stat_activity WHERE datname=current_database()
                          AND usename='drill_runtime'""").fetchone() == (0,)
    assert hashlib.sha256(snapshot.copy.read_bytes()).hexdigest() == snapshot.digest
    print(f"resilience cycle={cycle} seconds={time.monotonic()-start:.2f} "
          f"database_bytes={size} archive_bytes={snapshot.copy.stat().st_size} runtime_sessions=0")
