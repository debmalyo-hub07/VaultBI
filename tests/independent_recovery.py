"""Offline recovery rehearsal. No caller-supplied servers, archives or credentials."""

from contextlib import contextmanager
from dataclasses import dataclass, field
import errno
import hashlib
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import time
import uuid

from cryptography.fernet import Fernet
import psycopg
from psycopg import sql

from app.db import recovery as rec
from app.db.migrate import apply_migrations


def check(ok, reason):
    if not ok:
        raise rec.RecoveryError(reason)


@dataclass
class Cluster:
    directory: Path
    port: int
    password: str = field(default_factory=lambda: secrets.token_hex(24), repr=False)
    runtime_password: str = field(default_factory=lambda: secrets.token_hex(24), repr=False)
    identity: int = 0
    stopped: bool = False

    def dsn(self, name="vaultbi_test_bootstrap"):
        return psycopg.conninfo.make_conninfo(host="127.0.0.1", port=self.port,
                                             user="postgres", password=self.password, dbname=name)

    def connect(self, name="vaultbi_test_bootstrap"):
        return psycopg.connect(**rec._local(self.dsn(name)), autocommit=True)

    def run(self, tool, *args):
        binary, env, _ = rec._client(tool)
        result = subprocess.run([binary, "-D", self.directory / "data", *args],
                                env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=90)
        check(result.returncode == 0, f"Disposable {tool} failed.")

    def stop(self):
        self.run("pg_ctl", "-m", "fast", "-w", "stop")
        self.stopped = True
        self.require_offline()

    def start(self):
        self.run("pg_ctl", "-l", self.directory / "server.log", "-o",
                 f"-h 127.0.0.1 -p {self.port}", "-w", "start")
        self.stopped = False

    def require_offline(self):
        with socket.socket() as sock:
            sock.settimeout(5)
            check(self.stopped and not (self.directory / "data/postmaster.pid").exists()
                  and sock.connect_ex(("127.0.0.1", self.port)) == errno.ECONNREFUSED,
                  "Source is not fenced.")


@contextmanager
def fresh_cluster(directory, exclude_port=None):
    directory.mkdir(mode=0o700)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    check(port != exclude_port, "Port collision.")
    cluster = Cluster(directory, port)
    pw = directory / "init-password"
    try:
        pw.write_text(cluster.password, encoding="ascii")
        cluster.run("initdb", "-U", "postgres", "-A", "scram-sha-256", "--pwfile", pw,
                    "-E", "UTF8", "--locale=C")
    finally:
        pw.unlink(missing_ok=True)
    try:
        with (directory / "data/postgresql.conf").open("a", encoding="ascii") as config:
            config.write("\nunix_socket_directories = ''\n")
        cluster.start()
        with psycopg.connect(cluster.dsn("postgres"), autocommit=True, hostaddr="127.0.0.1",
                             sslmode="disable", connect_timeout=5) as conn:
            cluster.identity = rec._cluster(conn)
            check(Path(conn.execute("SHOW data_directory").fetchone()[0]).samefile(directory / "data"),
                  "Unexpected database directory.")
            conn.execute("CREATE DATABASE vaultbi_test_bootstrap TEMPLATE template0")
        with cluster.connect() as conn:
            apply_migrations(conn)
            conn.execute(sql.SQL("CREATE ROLE drill_runtime LOGIN PASSWORD {}").format(
                sql.Literal(cluster.runtime_password)))
            conn.execute("GRANT vaultbi_api TO drill_runtime WITH INHERIT TRUE, SET TRUE")
        yield cluster
    finally:
        if not cluster.stopped and (directory / "data/postmaster.pid").exists():
            cluster.stop()


def seed(conn):
    from app.ingestion.verified_importer import run_reference_ingestion, seed_synthetic_acquiring_ledger

    run_reference_ingestion(conn, offline=True)
    tenants = [uuid.uuid4(), uuid.uuid4()]
    for index, tenant in enumerate(tenants):
        seed_synthetic_acquiring_ledger(conn, tenant_id=tenant)
        for number, role in enumerate(("admin", "finance_analyst", "compliance_officer", "executive_viewer")):
            user = uuid.uuid4()
            alias = f"fixture{index}{number}"
            conn.execute("""INSERT INTO auth_core.users
                (user_id,tenant_id,username,email,password_hash,role,admin_allowed,is_verified,membership)
                VALUES (%s,%s,%s,%s,'fixture',%s,%s,true,'approved')""",
                         (user, tenant, alias, alias + "@example.test", role, number == 0))
            conn.execute("""INSERT INTO auth_core.refresh_sessions
                (session_id,user_id,token_hmac,portal,expires_at)
                VALUES (%s,%s,%s,%s,now()+interval '1 day')""",
                         (uuid.uuid4(), user, secrets.token_hex(32), "admin" if number == 0 else "user"))
            if number == 0:
                conn.execute("""INSERT INTO auth_core.workspace_invitations(tenant_id,email,issued_by)
                              VALUES (%s,%s,%s)""", (tenant, f"invite{index}@example.test", user))
    return tenants


def marker(conn, tenants, phase, amount):
    with conn.transaction():
        for tenant in tenants:
            entry = uuid.uuid4()
            conn.execute("""INSERT INTO fintech_core.ledger_entries
                (entry_id,tenant_id,idempotency_key,entry_type) VALUES (%s,%s,%s,'adjustment')""",
                         (entry, tenant, "drill-" + phase))
            accounts = conn.execute("""SELECT account_id FROM fintech_core.accounts
                WHERE tenant_id=%s AND currency='USD' ORDER BY account_id LIMIT 2""", (tenant,)).fetchall()
            check(len(accounts) == 2, "Missing marker accounts.")
            for (account,), sign in zip(accounts, (-1, 1)):
                conn.execute("""INSERT INTO fintech_core.ledger_postings
                    (entry_id,tenant_id,account_id,currency,direction,amount_minor)
                    VALUES (%s,%s,%s,'USD',%s,%s)""", (entry, tenant, account, sign, amount))


def ledger(conn):
    return conn.execute("""SELECT tenant_id, currency, count(*), sum(amount_minor)
        FROM fintech_core.ledger_postings WHERE direction=1
        GROUP BY 1,2 ORDER BY 1,2""").fetchall()


@dataclass(frozen=True)
class Snapshot:
    source_id: int
    copy: Path
    digest: str
    key: bytes = field(repr=False)
    reference: dict = field(repr=False)
    totals: list = field(repr=False)
    loss_minor: int
    start: float
    outage: float


def capture(source, root, scenario=None):
    with source.connect() as conn:
        tenants = seed(conn)
        marker(conn, tenants, "before", 1301)
        if scenario:
            scenario.prepare(conn, tenants)
        totals = ledger(conn)
    reference = rec.inventory(source.dsn())
    archive = source.directory / "original.vbi"
    key = Fernet.generate_key()
    start = time.monotonic()
    rec.backup(source.dsn(), archive, key)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    with source.connect() as conn:
        marker(conn, tenants, "after", 1703)
        latest = ledger(conn)
        if scenario:
            scenario.record(conn, digest)
    expected = [(t, c, n + (c == "USD"), v + (1703 if c == "USD" else 0)) for t, c, n, v in totals]
    check(latest == expected, "Unexpected post-snapshot ledger.")
    copy = root / "isolated.vbi"
    shutil.copyfile(archive, copy)
    check(hashlib.sha256(copy.read_bytes()).hexdigest() == digest, "Copy mismatch.")
    outage = time.monotonic()
    source.stop()
    return Snapshot(source.identity, copy, digest, key, reference, totals, 1703 * len(tenants), start, outage)


@contextmanager
def operation(first, second):
    """Serialize cooperating operators across both clusters, even during restarts."""
    root = first.directory.parent.resolve()
    check(second.directory.parent.resolve() == root and first.identity != second.identity,
          "Invalid cluster pairing.")
    lock = root / "operator.lock"
    try:
        lock.mkdir()
    except FileExistsError:
        raise rec.RecoveryError("Another recovery operator is active.") from None
    try:
        yield
    finally:
        lock.rmdir()


def restore_offline(source, destination, snapshot):
    with operation(source, destination):
        return _restore(source, destination, snapshot)


def _restore(source, destination, snapshot):
    source.require_offline()
    check(source.identity == snapshot.source_id != destination.identity
          and source.port != destination.port, "Invalid cluster pairing.")
    check(hashlib.sha256(snapshot.copy.read_bytes()).hexdigest() == snapshot.digest, "Copy mismatch.")
    manifest, dump = rec._read(snapshot.copy, snapshot.key)
    check(manifest["cluster"] == snapshot.source_id, "Wrong source archive.")
    with destination.connect() as admin:
        check(rec._cluster(admin) == destination.identity, "Wrong destination.")
        check(rec._role_digest(admin) == manifest["roles"], "Role mismatch.")
        current = rec.inventory(destination.dsn())
        differences = [key for key in current if current[key] != snapshot.reference.get(key)]
        check(current == snapshot.reference, "Incompatible bootstrap. Review " +
              (", ".join(differences) or "reference format") + ".")
        name = "vaultbi_test_drill_" + uuid.uuid4().hex
        ident = sql.Identifier(name)
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0 CONNECTION LIMIT 0").format(ident))
        try:
            admin.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(ident))
            rec._tool("pg_restore", rec._local(destination.dsn(name)),
                      "--single-transaction", "--exit-on-error", data=dump)
            with destination.connect(name) as conn, conn.transaction():
                check(rec._cluster(conn) == destination.identity, "Destination changed.")
                check(rec._inventory(conn) == manifest["inventory"], "Snapshot mismatch.")
                check(rec._role_digest(conn) == manifest["roles"], "Restored role mismatch.")
                check(ledger(conn) == snapshot.totals, "Recovered ledger mismatch.")
                check(conn.execute("""SELECT count(*) FILTER (WHERE idempotency_key='drill-before'),
                    count(*) FILTER (WHERE idempotency_key='drill-after')
                    FROM fintech_core.ledger_entries""").fetchone() == (2, 0), "Wrong recovery point.")
                check(not conn.execute("""SELECT has_database_privilege(
                    'drill_runtime',current_database(),'CONNECT')""").fetchone()[0], "Target exposed.")
            source.require_offline()
        except BaseException:
            admin.execute(sql.SQL("DROP DATABASE {}").format(ident))
            raise
    return name
