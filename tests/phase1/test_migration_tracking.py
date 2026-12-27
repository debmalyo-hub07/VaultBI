"""Migration contracts. Database cases only use a newly created loopback test database."""

import os
import secrets
import shutil
import uuid

import psycopg
import pytest
from psycopg import sql

from app.db import migrate


@pytest.mark.parametrize("bad", ["003_gap.sql", "001_duplicate.sql", "1_bad.sql", "002_empty.sql"])
def test_invalid_release_files(tmp_path, bad):
    (tmp_path / "001_start.sql").write_text("SELECT 1")
    (tmp_path / bad).write_text("-- empty" if "empty" in bad else "SELECT 2")
    with pytest.raises(migrate.MigrationError):
        migrate._load(tmp_path)


def test_checksum_line_endings_and_transaction_control(tmp_path):
    path = tmp_path / "001_first.sql"
    path.write_bytes(b"SELECT 1;\r\n")
    original = migrate._load(tmp_path)[0]
    path.write_bytes(b"SELECT 1;\n")
    assert migrate._load(tmp_path)[0] == original
    path.write_bytes(b"SELECT 2;\n")
    assert migrate._load(tmp_path)[0].checksum != original.checksum
    path.write_text("SELECT 1; COMMIT;")
    with pytest.raises(migrate.MigrationError):
        migrate._load(tmp_path)


def test_adoption_refuses_changed_legacy_script(tmp_path):
    release = tmp_path / "migrations"
    shutil.copytree(migrate.DEFAULT_MIGRATIONS_DIR, release)
    (release / "001_roles_and_vault.sql").write_text("SELECT 1")
    with pytest.raises(migrate.MigrationError, match="manifest"):
        migrate.apply_migrations(migrations_dir=release, baseline=13)


@pytest.fixture
def isolated(isolate_database_connections):
    # Do not initialize or clean up any existing database. Use the disposable test cluster only.
    dsn = os.environ["DATABASE_URL_DIRECT"]
    params = psycopg.conninfo.conninfo_to_dict(dsn)
    if params.get("host") != "127.0.0.1" or params.get("hostaddr", "127.0.0.1") != "127.0.0.1":
        pytest.skip("Migration rehearsals require the loopback PostgreSQL test cluster.")
    name = "vaultbi_test_" + uuid.uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as operator:
        operator.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            yield psycopg.conninfo.make_conninfo(dsn, dbname=name)
        finally:
            operator.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


@pytest.fixture
def db(isolated):
    with psycopg.connect(isolated) as conn, conn.transaction(force_rollback=True):
        yield conn


@pytest.mark.db
def test_fresh_preview_idempotence_lock_and_access(db, isolated):
    names = [p.name for p in migrate.list_migration_files()]
    assert migrate.apply_migrations(db, preview=True) == names
    assert db.execute("SELECT to_regnamespace('vaultbi_migrations')").fetchone() == (None,)
    with pytest.raises(migrate.MigrationError, match="fresh"):
        migrate.apply_migrations(db, baseline=13)
    with psycopg.connect(isolated) as second, pytest.raises(migrate.MigrationError, match="progress"):
        migrate.apply_migrations(second)
    assert migrate.apply_migrations(db) == names
    assert migrate.apply_migrations(db) == []
    assert db.execute("SELECT has_schema_privilege('vaultbi_api','vaultbi_migrations','USAGE')").fetchone() == (False,)
    with pytest.raises(migrate.MigrationError, match="already tracked"):
        migrate.apply_migrations(db, baseline=17)


@pytest.mark.db
@pytest.mark.parametrize("version", range(13, 18))
def test_legacy_upgrade_preserves_accounts(db, version):
    files = migrate.list_migration_files()
    for path in files[:13]:
        db.execute(path.read_text(encoding="utf-8"))
    tenant = uuid.uuid4()
    for i, role in enumerate(["admin", "finance_analyst", "compliance_officer", "executive_viewer"]):
        db.execute("""
            INSERT INTO auth_core.users(user_id,tenant_id,username,email,password_hash,role,
                                        is_verified,admin_allowed,is_active)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """, (uuid.uuid4(), tenant, f"member{i}", f"member{i}@example.test", "fixture", role,
              i != 3, i == 0, i != 2))
    admin, finance, compliance, _ = [
        row[0] for row in db.execute("SELECT user_id FROM auth_core.users ORDER BY username")
    ]
    db.execute("UPDATE auth_core.users SET password_hash=NULL WHERE user_id=%s", (compliance,))
    db.execute("INSERT INTO auth_core.google_identities(user_id,google_subject) VALUES (%s,%s)",
               (compliance, str(uuid.uuid4())))
    db.execute("""
        INSERT INTO auth_core.refresh_sessions(session_id,user_id,token_hmac,portal,expires_at)
        VALUES (%s,%s,%s,'admin',now()+interval '1 day')
    """, (uuid.uuid4(), admin, secrets.token_hex(32)))
    db.execute("""
        INSERT INTO auth_core.admin_invitations
            (invitation_id,tenant_id,target_user_id,email,issued_by,reason,secret_hmac,expires_at)
        VALUES (%s,%s,%s,'member1@example.test',%s,'Synthetic review',%s,now()+interval '1 day')
    """, (uuid.uuid4(), tenant, finance, admin, secrets.token_hex(32)))
    for path in files[13:version]:
        db.execute(path.read_text(encoding="utf-8"))
    if version >= 14:
        db.execute("UPDATE auth_core.users SET membership='suspended' WHERE username='member1'")
    identity = """SELECT user_id, tenant_id, email, role, is_active, admin_allowed, password_hash
                  FROM auth_core.users ORDER BY username"""

    def snapshot():
        return [db.execute(query).fetchall() for query in (
            identity,
            "SELECT * FROM auth_core.google_identities",
            "SELECT * FROM auth_core.refresh_sessions",
            "SELECT * FROM auth_core.admin_invitations",
        )]

    before = snapshot()
    with pytest.raises(migrate.MigrationError, match="Untracked"):
        migrate.apply_migrations(db)
    with pytest.raises(migrate.MigrationError, match="incompatible"):
        migrate.apply_migrations(db, baseline=14 if version == 13 else version - 1)
    remaining = [p.name for p in files[version:]]
    assert migrate.apply_migrations(db, baseline=version, preview=True) == remaining
    assert db.execute("SELECT to_regnamespace('vaultbi_migrations')").fetchone() == (None,)
    assert migrate.apply_migrations(db, baseline=version) == []
    assert migrate.apply_migrations(db, preview=True) == remaining
    assert migrate.apply_migrations(db) == remaining
    assert migrate.apply_migrations(db) == []
    assert snapshot() == before
    assert db.execute("SELECT membership FROM auth_core.users ORDER BY username").fetchall() == [
        ("approved",), ("approved" if version == 13 else "suspended",), ("approved",), ("pending",)
    ]
    assert db.execute("SELECT count(*) FROM vaultbi_migrations.history WHERE baselined").fetchone() == (version,)


@pytest.mark.db
def test_drift_and_atomic_rollback(db, tmp_path):
    release = tmp_path / "migrations"
    shutil.copytree(migrate.DEFAULT_MIGRATIONS_DIR, release)
    names = migrate.apply_migrations(db, release)
    version = len(names) + 1
    (release / f"{version:03d}_first.sql").write_text("CREATE TABLE vaultbi_migrations.probe(id int)")
    failing = release / f"{version+1:03d}_second.sql"
    failing.write_text("SELECT 1/0")
    with pytest.raises(psycopg.errors.DivisionByZero):
        migrate.apply_migrations(db, release)
    assert db.execute("SELECT to_regclass('vaultbi_migrations.probe')").fetchone() == (None,)
    assert len(migrate.apply_migrations(db, release, preview=True)) == 2
    failing.write_text("SELECT 1")
    assert len(migrate.apply_migrations(db, release)) == 2
    failing.write_text("SELECT 2")
    with pytest.raises(migrate.MigrationError, match="mismatch"):
        migrate.apply_migrations(db, release)
    with pytest.raises(migrate.MigrationError, match="newer"):
        migrate.apply_migrations(db)
    db.execute("DELETE FROM vaultbi_migrations.history WHERE version=2")
    with pytest.raises(migrate.MigrationError, match="mismatch"):
        migrate.apply_migrations(db, release)


@pytest.mark.db
def test_partial_schema_blocks_adoption_and_tracked_plan(db):
    for path in migrate.list_migration_files()[:17]:
        db.execute(path.read_text(encoding="utf-8"))
    db.execute("ALTER TABLE auth_core.users DISABLE TRIGGER cancel_recovery")
    with pytest.raises(migrate.MigrationError, match="cancel_recovery"):
        migrate.apply_migrations(db, baseline=17)
    db.execute("ALTER TABLE auth_core.users ENABLE TRIGGER cancel_recovery")
    migrate.apply_migrations(db, baseline=17)
    db.execute("ALTER TABLE auth_core.users DISABLE TRIGGER cancel_pending_signins")
    with pytest.raises(migrate.MigrationError, match="cancel_pending_signins"):
        migrate.apply_migrations(db, preview=True)
