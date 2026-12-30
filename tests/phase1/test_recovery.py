"""Offline backup rehearsal. Only generated databases in a disposable loopback cluster."""

import json
import os
import secrets
import shutil
import subprocess
import sys
import time
import uuid

from cryptography.fernet import Fernet
import psycopg
from psycopg import sql
import pytest

from app.db import recovery
from app.db.connection import DEFAULT_SEARCH_PATH, set_search_path
from app.db.migrate import apply_migrations
from app.ingestion.verified_importer import run_reference_ingestion, seed_synthetic_acquiring_ledger


def _dummy_dsn():
    return psycopg.conninfo.make_conninfo(
        host="127.0.0.1", dbname="vaultbi_test", port=5432, user="operator", password=secrets.token_hex(16)
    )


@pytest.mark.parametrize("suffix", [
    "host=example.invalid", "dbname=production", "hostaddr=192.0.2.1", "service=other", "port=1,2",
])
def test_reject_nonlocal_or_ambiguous_dsn(suffix):
    with pytest.raises(recovery.RecoveryError):
        recovery._local(_dummy_dsn() + " " + suffix)


def test_invalid_archive_rejected_before_connect(tmp_path, monkeypatch):
    monkeypatch.setattr(psycopg, "connect", lambda **kw: pytest.fail("unexpected connection"))
    path = tmp_path / "broken.vbi"
    key = Fernet.generate_key()
    for content in [b"", b"truncated", Fernet(key).encrypt(b"wrong format"),
                    Fernet(key).encrypt(recovery.FORMAT + b"[]\nPGDMP"),
                    Fernet(key).encrypt(recovery.FORMAT + b"{\nPGDMP")]:
        path.write_bytes(content)
        with pytest.raises(recovery.RecoveryError):
            recovery.restore(_dummy_dsn(), path, key)


def _require_tools():
    for tool in ("pg_dump", "pg_restore"):
        if not shutil.which(tool) or b"(PostgreSQL) 18." not in subprocess.check_output([tool, "--version"]):
            reason = f"Requires PostgreSQL 18 {tool} on PATH"
            if os.getenv("VAULTBI_REQUIRE_RECOVERY") == "1":
                pytest.fail(reason)
            pytest.skip(reason)


@pytest.mark.parametrize("version", [None, b"pg_dump (PostgreSQL) 17.8"])
def test_rollout_fails_if_tools_unavailable(monkeypatch, version):
    monkeypatch.setenv("VAULTBI_REQUIRE_RECOVERY", "1")
    monkeypatch.setattr(shutil, "which", lambda name: name if version else None)
    monkeypatch.setattr(subprocess, "check_output", lambda command: version)
    with pytest.raises(pytest.fail.Exception, match="PostgreSQL 18 pg_dump"):
        _require_tools()


@pytest.fixture
def source(isolate_database_connections):
    _require_tools()
    params = recovery._local(os.environ["DATABASE_URL_DIRECT"])
    name = "vaultbi_test_" + uuid.uuid4().hex
    with psycopg.connect(**params, autocommit=True) as operator:
        operator.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            dsn = psycopg.conninfo.make_conninfo(os.environ["DATABASE_URL_DIRECT"], dbname=name)
            with psycopg.connect(dsn) as db:
                apply_migrations(db)
                set_search_path(db, DEFAULT_SEARCH_PATH, local=False)
                db.commit()
                run_reference_ingestion(db, offline=True)
                tenant = uuid.uuid4()
                seed_synthetic_acquiring_ledger(db, tenant_id=tenant)
                for i, role in enumerate(["admin", "finance_analyst", "compliance_officer", "executive_viewer"]):
                    db.execute("""
                        INSERT INTO auth_core.users(user_id,tenant_id,username,email,password_hash,
                                                    role,admin_allowed,is_verified,membership)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,true,%s)
                    """, (uuid.uuid4(), tenant, f"user{i}", f"user{i}@example.test", "fixture", role,
                          i == 0, "suspended" if i == 2 else "approved"))
                db.execute("""INSERT INTO auth_core.google_identities(user_id,google_subject)
                              SELECT user_id,'synthetic' FROM auth_core.users WHERE username='user1'""")
                db.execute("""INSERT INTO auth_core.workspace_invitations(tenant_id,email,issued_by)
                              SELECT tenant_id,'invite@example.test',user_id FROM auth_core.users WHERE role='admin'""")
                db.execute("""INSERT INTO auth_core.refresh_sessions(session_id,user_id,token_hmac,portal,expires_at)
                              SELECT %s,user_id,%s,'admin',now()+interval '1 day'
                              FROM auth_core.users WHERE role='admin'""", (uuid.uuid4(), secrets.token_hex(32)))
                db.execute("""INSERT INTO auth_core.membership_events
                              (event_id, tenant_id, target_user_id, actor_id, previous_state, new_state, revision, reason)
                              SELECT %s, m.tenant_id, m.user_id, a.user_id, 'approved','suspended',1,'Test decision'
                              FROM auth_core.users m,auth_core.users a
                              WHERE a.role='admin' AND m.username='user2'""", (uuid.uuid4(),))
            yield operator, dsn
        finally:
            operator.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


@pytest.mark.db
def test_inventory_cli_reproducible_private_and_sensitive_to_drift(source, tmp_path, monkeypatch, capsys):
    _, dsn = source
    path = tmp_path / "baseline.json"
    monkeypatch.setenv("VAULTBI_TEST_DATABASE_URL", dsn)
    monkeypatch.delenv("VAULTBI_BACKUP_KEY", raising=False)

    def command(action):
        monkeypatch.setattr(sys, "argv", ["recovery", action, str(path)])
        return recovery.main()

    assert command("inventory") == 0
    original = path.read_bytes()
    report = json.loads(original)
    assert len(report["migrations"]) == 17
    assert len(report["schemas"]) == 7 and len(report["groups"]) == 8
    assert command("compare") == 0
    with pytest.raises(SystemExit) as error:
        command("inventory")
    assert error.value.code == 2
    with psycopg.connect(dsn) as conn:
        conn.execute("UPDATE auth_core.users SET display_name='private-marker'")
    assert command("compare") == 0
    with psycopg.connect(dsn) as conn:
        conn.execute("GRANT DELETE ON auth_core.users TO bi_exec_role")
    with pytest.raises(SystemExit) as error:
        command("compare")
    assert error.value.code == 2
    with psycopg.connect(dsn) as conn:
        conn.execute("REVOKE DELETE ON auth_core.users FROM bi_exec_role")
        conn.execute("ALTER TABLE auth_core.users ADD COLUMN private_marker text")
    with pytest.raises(SystemExit):
        command("compare")
    assert path.read_bytes() == original
    out, err = capsys.readouterr()
    assert err.count("Inventory differs") == 2
    for value in (recovery._local(dsn)["password"], "private-marker", "private_marker", "user1@example.test"):
        assert value not in out + err + original.decode()


@pytest.mark.db
def test_inventory_external_dependencies_and_migration_mismatch(source):
    from app.db.migrate import MigrationError

    _, dsn = source
    baseline = recovery.inventory(dsn)
    with psycopg.connect(dsn) as conn:
        conn.execute("CREATE TABLE public.unarchived_dependency(id int)")
    assert recovery.inventory(dsn)["ddl"] != baseline["ddl"]
    with psycopg.connect(dsn) as conn:
        conn.execute("DROP TABLE public.unarchived_dependency")
        conn.execute("ALTER DEFAULT PRIVILEGES GRANT SELECT ON TABLES TO bi_exec_role")
    assert recovery.inventory(dsn)["ddl"] != baseline["ddl"]
    with psycopg.connect(dsn) as conn:
        conn.execute("UPDATE vaultbi_migrations.history SET checksum=repeat('0',64) WHERE version=1")
    with pytest.raises(MigrationError, match="history mismatch"):
        recovery.inventory(dsn)


@pytest.mark.db
def test_role_drift_blocks_restore_before_creation(source, tmp_path):
    operator, dsn = source
    path = tmp_path / "snapshot.vbi"
    key = Fernet.generate_key()
    recovery.backup(dsn, path, key)
    before = operator.execute("SELECT datname FROM pg_database ORDER BY 1").fetchall()
    role = sql.Identifier("drill_" + uuid.uuid4().hex)
    operator.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(role))
    try:
        with pytest.raises(recovery.RecoveryError, match="role inventory"):
            recovery.restore(dsn, path, key)
        assert operator.execute("SELECT datname FROM pg_database ORDER BY 1").fetchall() == before
    finally:
        operator.execute(sql.SQL("DROP ROLE {}").format(role))
    for change in ("ALTER ROLE bi_exec_role LOGIN", "ALTER ROLE bi_exec_role BYPASSRLS",
                   "ALTER ROLE bi_exec_role RENAME TO missing_group",
                   "REVOKE bi_exec_role FROM vaultbi_api",
                   "GRANT ledger_owner TO vaultbi_api"):
        with psycopg.connect(dsn) as conn:
            conn.execute(change)
            with pytest.raises(recovery.RecoveryError, match="role"):
                recovery._role_digest(conn)
            conn.rollback()


@pytest.mark.db
def test_recovery_roundtrip(source, tmp_path):
    operator, dsn = source
    key = Fernet.generate_key()
    path = tmp_path / "snapshot.vbi"
    start = time.monotonic()
    recovery.backup(dsn, path, key)
    elapsed = time.monotonic() - start
    original = path.read_bytes()
    assert b"user1@example.test" not in original
    with pytest.raises(recovery.RecoveryError, match="new"):
        recovery.backup(dsn, path, key)
    assert path.read_bytes() == original
    with pytest.raises(recovery.RecoveryError):
        recovery.restore(dsn, path, Fernet.generate_key())
    broken = tmp_path / "bad.vbi"
    for content in [original[:len(original)//2], original[:100] + (b"a" if original[100:101] != b"a" else b"b") + original[101:]]:
        broken.write_bytes(content)
        with pytest.raises(recovery.RecoveryError):
            recovery.restore(dsn, broken, key)
    with psycopg.connect(dsn) as db:
        db.execute("UPDATE auth_core.users SET display_name='Later' WHERE username='user1'")
    start = time.monotonic()
    name = recovery.restore(dsn, path, key)
    try:
        print(f"Backup {elapsed:.2f}s, verified restore {time.monotonic()-start:.2f}s, {len(original)} bytes")
        with psycopg.connect(dsn, dbname=name) as db:
            assert db.execute("SELECT count(*) FROM auth_core.users").fetchone() == (4,)
            assert db.execute("SELECT display_name FROM auth_core.users WHERE username='user1'").fetchone() == (None,)
            assert db.execute("SELECT membership FROM auth_core.users WHERE username='user2'").fetchone() == ("suspended",)
            assert db.execute("SELECT count(*) FROM auth_core.google_identities").fetchone() == (1,)
            for table in ("refresh_sessions", "membership_events", "workspace_invitations"):
                assert db.execute(sql.SQL("SELECT count(*) FROM auth_core.{}").format(
                    sql.Identifier(table))).fetchone() == (1,)
            assert db.execute("SELECT count(*) FROM vaultbi_migrations.history").fetchone()[0] >= 17
            for table in ("transactions", "ledger_entries", "ledger_postings"):
                n = db.execute(sql.SQL("SELECT count(*) FROM fintech_core.{}").format(sql.Identifier(table))).fetchone()[0]
                print(table, n)
                assert n > 0
            assert db.execute("""SELECT has_table_privilege('bi_finance_role','bi_views.v_bi_txn_summary','SELECT'),
                                  has_table_privilege('bi_exec_role','auth_core.users','SELECT'),
                                  has_schema_privilege('vaultbi_api','vaultbi_migrations','USAGE')""").fetchone() == (
                True, False, False)
        with psycopg.connect(dsn) as db:
            assert db.execute("SELECT display_name FROM auth_core.users WHERE username='user1'").fetchone() == ("Later",)
    finally:
        operator.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


@pytest.mark.db
def test_failed_restore_removes_only_new_target(source, tmp_path, monkeypatch):
    operator, dsn = source
    key = Fernet.generate_key()
    path = tmp_path / "snapshot.vbi"
    recovery.backup(dsn, path, key)
    before = operator.execute("SELECT datname FROM pg_database ORDER BY 1").fetchall()
    inventory = recovery._inventory

    def changed_permission(db):
        db.execute("REVOKE SELECT ON bi_views.v_bi_txn_summary FROM bi_finance_role")
        return inventory(db)

    monkeypatch.setattr(recovery, "_inventory", changed_permission)
    with pytest.raises(recovery.RecoveryError, match="differ"):
        recovery.restore(dsn, path, key)
    assert operator.execute("SELECT datname FROM pg_database ORDER BY 1").fetchall() == before


@pytest.mark.db
def test_dump_failure_publishes_nothing(source, tmp_path, monkeypatch):
    _, dsn = source
    path = tmp_path / "partial.vbi"

    def fail_dump(name, *args, **kwargs):
        assert name == "pg_dump"
        raise subprocess.TimeoutExpired("pg_dump", 120)

    monkeypatch.setattr(recovery, "_tool", fail_dump)
    with pytest.raises(subprocess.TimeoutExpired):
        recovery.backup(dsn, path, Fernet.generate_key())
    assert list(tmp_path.iterdir()) == []
    with psycopg.connect(dsn) as db:
        assert db.execute("SELECT count(*) FROM auth_core.users").fetchone() == (4,)


@pytest.mark.db
def test_incomplete_dump_rolls_back_and_cluster_mismatch_stops_before_creation(source, tmp_path):
    operator, dsn = source
    key = Fernet.generate_key()
    path = tmp_path / "input.vbi"
    recovery.backup(dsn, path, key)
    cipher = Fernet(key)
    body = cipher.decrypt(path.read_bytes())
    manifest, _, dump = body[len(recovery.FORMAT):].partition(b"\n")
    before = operator.execute("SELECT datname FROM pg_database ORDER BY 1").fetchall()
    legacy = json.loads(manifest)
    del legacy["roles"]
    path.write_bytes(cipher.encrypt(recovery.FORMAT + json.dumps(legacy).encode() + b"\n" + dump))
    assert recovery._read(path, key)[0] == legacy
    with pytest.raises(recovery.RecoveryError, match="role inventory"):
        recovery.restore(dsn, path, key)
    assert operator.execute("SELECT datname FROM pg_database ORDER BY 1").fetchall() == before
    # Authenticated container, but the embedded custom-format dump ends prematurely.
    path.write_bytes(cipher.encrypt(recovery.FORMAT + manifest + b"\n" + dump[:64]))
    with pytest.raises(recovery.RecoveryError, match="pg_restore failed"):
        recovery.restore(dsn, path, key)
    assert operator.execute("SELECT datname FROM pg_database ORDER BY 1").fetchall() == before
    path.write_bytes(cipher.encrypt(recovery.FORMAT + b'{"cluster":0}\n' + dump))
    with pytest.raises(recovery.RecoveryError, match="original disposable cluster"):
        recovery.restore(dsn, path, key)
    assert operator.execute("SELECT datname FROM pg_database ORDER BY 1").fetchall() == before
