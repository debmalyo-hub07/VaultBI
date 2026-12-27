"""Encrypted logical backups for disposable VaultBI PostgreSQL 18 test clusters."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import uuid

import psycopg
from cryptography.fernet import Fernet, InvalidToken
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict


# Small synthetic archives only. Fernet authenticates the manifest and dump together.
MAX_ARCHIVE = 64 * 1024 * 1024
FORMAT = b"VaultBI synthetic backup v1\n"
SCHEMAS = ["agent_core", "auth_core", "bi_views", "fintech_core", "raw_staging",
           "secure_vault", "vaultbi_migrations"]


class RecoveryError(RuntimeError):
    """A safety condition or recovery check failed."""


def _local(dsn: str) -> dict[str, str]:
    try:
        params = conninfo_to_dict(dsn)
    except psycopg.ProgrammingError:
        raise RecoveryError("Invalid test database configuration.") from None
    if (set(params) != {"host", "port", "user", "password", "dbname"}
            or params["host"] != "127.0.0.1"
            or not re.fullmatch(r"[0-9]{1,5}", params["port"])
            or not re.fullmatch(r"vaultbi_test(?:_[a-z0-9]+)*", params["dbname"])):
        raise RecoveryError("Use an explicit loopback test database, port and operator credentials only.")
    return dict(params, hostaddr="127.0.0.1", sslmode="disable", connect_timeout="5")


def _tool(name: str, params: dict, *args: str, data: bytes | None = None) -> bytes:
    binary = shutil.which(name)
    if not binary:
        raise RecoveryError(f"Install PostgreSQL 18 client tool {name}.")
    env = {k: v for k, v in os.environ.items()
           if k.upper() in {"PATH", "SYSTEMROOT", "TEMP", "TMP", "WINDIR", "LANG", "LC_ALL"}}
    env.update(PGPASSWORD=params["password"], PGHOSTADDR="127.0.0.1", PGSSLMODE="disable",
               PGCONNECT_TIMEOUT="5")
    try:
        version = subprocess.run([binary, "--version"], env=env, capture_output=True,
                                 check=True, timeout=10).stdout
        if b"(PostgreSQL) 18." not in version:
            raise RecoveryError(f"PostgreSQL 18 {name} required.")
        result = subprocess.run(
            [binary, "--no-password", "--host=127.0.0.1", "--port", params["port"],
             "--username", params["user"], "--dbname", params["dbname"], *args],
            env=env, input=data, capture_output=True, check=True, timeout=120,
        )
    except (subprocess.SubprocessError, OSError):
        raise RecoveryError(f"{name} failed. Check the client version, permissions and cluster.") from None
    return result.stdout


def _cluster(conn) -> int:
    if conn.info.server_version // 10000 != 18:
        raise RecoveryError("PostgreSQL 18 is required.")
    return conn.execute("SELECT system_identifier FROM pg_control_system()").fetchone()[0]


def _inventory(conn) -> dict:
    from app.db.migrate import apply_migrations

    # Use deterministic text output on both connections and never return raw rows.
    conn.execute("SET LOCAL search_path = pg_catalog")
    conn.execute("SET LOCAL TIME ZONE 'UTC'")
    conn.execute("SET LOCAL DateStyle = 'ISO, YMD'")
    conn.execute("SET LOCAL row_security = off")
    if apply_migrations(conn, preview=True):
        raise RecoveryError("Pending migrations. Use the matching fully migrated release.")
    relations = conn.execute("""
        SELECT n.nspname, c.relname, c.relkind, pg_get_userbyid(c.relowner),
               c.relrowsecurity, c.relforcerowsecurity,
               ARRAY(SELECT a::text FROM unnest(coalesce(c.relacl,
                   acldefault(CASE WHEN c.relkind='S' THEN 's'::"char" ELSE 'r'::"char" END,
                              c.relowner))) a ORDER BY 1)
        FROM pg_class c JOIN pg_namespace n ON c.relnamespace=n.oid
        WHERE n.nspname=ANY(%s) AND c.relkind IN ('r','v','S')
        ORDER BY 1,2
    """, (SCHEMAS,)).fetchall()
    policies = conn.execute("""
        SELECT schemaname,tablename,policyname,permissive,roles,cmd,qual,with_check
        FROM pg_policies WHERE schemaname=ANY(%s) ORDER BY 1,2,3
    """, (SCHEMAS,)).fetchall()
    # pg_restore can represent explicit owner-only privileges as a NULL (default) ACL.
    grants = conn.execute("""
        SELECT n.nspname, c.relname, a.attname, privilege::text
        FROM pg_namespace n JOIN pg_class c ON c.relnamespace=n.oid
        JOIN pg_attribute a ON a.attrelid=c.oid
        CROSS JOIN LATERAL unnest(a.attacl) AS privilege
        WHERE n.nspname=ANY(%s)
        UNION ALL
        SELECT n.nspname, '', pg_get_userbyid(n.nspowner), privilege::text
        FROM pg_namespace n CROSS JOIN LATERAL unnest(coalesce(n.nspacl, acldefault('n',n.nspowner))) AS privilege
        WHERE n.nspname=ANY(%s)
        ORDER BY 1,2,3,4
    """, (SCHEMAS, SCHEMAS)).fetchall()
    permissions = hashlib.sha256(json.dumps([relations, policies, grants]).encode()).hexdigest()
    tables = {}
    for schema, name, kind, *_ in relations:
        if kind == "v":
            continue
        if kind == "S":
            state = conn.execute(sql.SQL("SELECT last_value,is_called FROM {}").format(
                sql.Identifier(schema, name))).fetchone()
            tables[f"{schema}.{name}"] = list(state)
            continue
        query = sql.SQL("SELECT to_jsonb(t)::text COLLATE \"C\" FROM {} t ORDER BY 1").format(
            sql.Identifier(schema, name))
        digest = hashlib.sha256()
        count = 0
        with conn.cursor(name="vaultbi_verify") as cursor:
            cursor.execute(query)
            for (row,) in cursor:
                digest.update(row.encode() + b"\n")
                count += 1
        tables[f"{schema}.{name}"] = [count, digest.hexdigest()]
    if conn.execute("""
        SELECT EXISTS (
            SELECT FROM fintech_core.ledger_entries e
            LEFT JOIN fintech_core.ledger_postings p USING (tenant_id, entry_id)
            GROUP BY e.tenant_id,e.entry_id,p.currency
            HAVING count(p.posting_id)=0 OR sum(p.direction*p.amount_minor)<>0
        )
    """).fetchone()[0]:
        raise RecoveryError("Ledger reconciliation failed.")
    return {"relations": tables, "permissions": permissions}


def _read(path: Path, key: bytes) -> tuple[dict, bytes]:
    with path.open("rb") as stream:
        token = stream.read(MAX_ARCHIVE + 1)
    if len(token) > MAX_ARCHIVE or len(token) % 4 or not re.fullmatch(rb"[A-Za-z0-9_-]+={0,2}", token):
        raise RecoveryError("Invalid or oversized backup.")
    try:
        payload = Fernet(key).decrypt(token)
    except InvalidToken:
        raise RecoveryError("Backup authentication failed.") from None
    header, _, dump = payload.removeprefix(FORMAT).partition(b"\n")
    if not payload.startswith(FORMAT) or not dump.startswith(b"PGDMP"):
        raise RecoveryError("Invalid backup format.")
    return json.loads(header), dump


def backup(dsn: str, path: Path, key: bytes) -> None:
    params = _local(dsn)
    cipher = Fernet(key)
    if path.suffix != ".vbi" or path.exists():
        raise RecoveryError("Choose a new .vbi file.")
    with psycopg.connect(**params) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        manifest = {"cluster": _cluster(conn), "inventory": _inventory(conn)}
        snapshot = conn.execute("SELECT pg_export_snapshot()").fetchone()[0]
        dump = _tool("pg_dump", params, "--format=custom", "--snapshot", snapshot,
                     *(f"--schema={schema}" for schema in SCHEMAS))
    content = cipher.encrypt(FORMAT + json.dumps(manifest).encode() + b"\n" + dump)
    if len(content) > MAX_ARCHIVE:
        raise RecoveryError("Backup exceeds the synthetic archive size limit.")
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, suffix=".vbi", delete=False)
    temp = Path(tmp.name)
    try:
        with tmp as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        _read(temp, key)
        # Windows rename fails on an existing destination. POSIX rename would overwrite it.
        if os.name == "nt":
            temp.rename(path)
        else:
            os.link(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def restore(dsn: str, path: Path, key: bytes) -> str:
    params = _local(dsn)
    manifest, dump = _read(path, key)
    name = "vaultbi_test_restore_" + uuid.uuid4().hex
    ident = sql.Identifier(name)
    target = dict(params, dbname=name)
    with psycopg.connect(**params, autocommit=True) as admin:
        if _cluster(admin) != manifest["cluster"]:
            raise RecoveryError("Restore requires the original disposable cluster with its roles.")
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(ident))
        try:
            admin.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(ident))
            _tool("pg_restore", target, "--single-transaction", "--exit-on-error", data=dump)
            with psycopg.connect(**target) as conn:
                if _inventory(conn) != manifest["inventory"]:
                    raise RecoveryError("Restored records or permissions differ from the snapshot.")
        except BaseException:
            admin.execute(sql.SQL("DROP DATABASE {}").format(ident))
            raise
    return name


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["backup", "verify", "restore"])
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    try:
        key = os.environ["VAULTBI_BACKUP_KEY"].encode()
        if args.action == "verify":
            _read(args.path, key)
            print("Archive authenticated. Run a restore to verify database contents.")
        else:
            dsn = os.environ["VAULTBI_TEST_DATABASE_URL"]
            if args.action == "backup":
                backup(dsn, args.path, key)
                print("Encrypted snapshot saved.")
            else:
                print("Verified restored database", restore(dsn, args.path, key))
    except RecoveryError as exc:
        parser.error(str(exc))
    except (KeyError, ValueError, OSError, psycopg.Error, RuntimeError):
        parser.error("Recovery stopped. Check test settings, archive, migration history and permissions.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
