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


def _client(name: str) -> tuple[str, dict, str]:
    binary = shutil.which(name)
    if not binary:
        raise RecoveryError(f"Install PostgreSQL 18 client tool {name}.")
    env = {k: v for k, v in os.environ.items()
           if k.upper() in {"PATH", "SYSTEMROOT", "TEMP", "TMP", "WINDIR", "LANG", "LC_ALL"}}
    try:
        version = subprocess.run([binary, "--version"], env=env, capture_output=True,
                                 check=True, timeout=10).stdout
        match = re.match(rb"\w+ \(PostgreSQL\) (18\.\d+)\b", version)
        if not match:
            raise RecoveryError(f"PostgreSQL 18 {name} required.")
        return binary, env, match[1].decode()
    except (subprocess.SubprocessError, OSError):
        raise RecoveryError(f"Cannot verify {name} version.") from None


def _tool(name: str, params: dict, *args: str, data: bytes | None = None) -> bytes:
    binary, env, _ = _client(name)
    env.update(PGPASSWORD=params["password"], PGHOSTADDR="127.0.0.1", PGSSLMODE="disable",
               PGCONNECT_TIMEOUT="5")
    try:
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


def _prepare(conn) -> None:
    from app.db.migrate import apply_migrations

    # Use deterministic text output on both connections and never return raw rows.
    conn.execute("SET LOCAL search_path = pg_catalog")
    conn.execute("SET LOCAL TIME ZONE 'UTC'")
    conn.execute("SET LOCAL DateStyle = 'ISO, YMD'")
    conn.execute("SET LOCAL row_security = off")
    if apply_migrations(conn, preview=True):
        raise RecoveryError("Pending migrations. Use the matching fully migrated release.")


GROUPS = {"ledger_owner", "bi_view_owner", "bi_readonly_role", "bi_exec_role",
          "vaultbi_api", "bi_admin_role", "bi_finance_role", "bi_compliance_role"}


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _role_digest(conn) -> str:
    # Include indirect membership paths on the disposable cluster. Never query passwords.
    roles = conn.execute("""
        SELECT rolname, rolsuper, rolcreaterole, rolcreatedb, rolcanlogin, rolreplication,
               rolbypassrls, rolinherit, rolconnlimit, rolconfig, extract(epoch from rolvaliduntil)::text
        FROM pg_catalog.pg_roles WHERE rolname !~ '^pg_' ORDER BY rolname COLLATE "C"
    """).fetchall()
    groups = [row for row in roles if row[0] in GROUPS]
    if len(groups) != len(GROUPS) or any(any(row[1:7]) for row in groups):
        raise RecoveryError("Missing or privileged VaultBI group role.")
    memberships = conn.execute("""
        SELECT parent.rolname, child.rolname, grantor.rolname,
               m.admin_option, m.inherit_option, m.set_option
        FROM pg_catalog.pg_auth_members m
        JOIN pg_catalog.pg_roles parent ON parent.oid=m.roleid
        JOIN pg_catalog.pg_roles child ON child.oid=m.member
        JOIN pg_catalog.pg_roles grantor ON grantor.oid=m.grantor
        ORDER BY 1,2,3
    """).fetchall()
    expected = {"bi_admin_role", "bi_finance_role", "bi_compliance_role", "bi_exec_role"}
    actual = {parent for parent, child, _, admin, inherit, can_set in memberships
              if child == "vaultbi_api" and not admin and not inherit and can_set}
    edges = [(parent, child, admin, inherit, can_set)
             for parent, child, _, admin, inherit, can_set in memberships if child in GROUPS]
    if actual != expected or len(edges) != len(expected):
        raise RecoveryError("Unexpected VaultBI role membership.")
    return _digest([roles, memberships])


def _backend_digest() -> str:
    root = Path(__file__).resolve().parents[1]
    return _digest({path.relative_to(root).as_posix():
                    hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
                    for path in root.rglob("*.py")})


def inventory(dsn: str) -> dict:
    """Compare against a separately provisioned, reviewed synthetic reference."""
    params = _local(dsn)
    clients = {name: _client(name)[2] for name in ("pg_dump", "pg_restore")}
    with psycopg.connect(**params) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        _cluster(conn)
        _prepare(conn)
        roles = _role_digest(conn)
        history = conn.execute("""
            SELECT version, filename, checksum FROM vaultbi_migrations.history ORDER BY version
        """).fetchall()
        database = conn.execute("""
            SELECT pg_encoding_to_char(encoding), datlocprovider, datcollate, datctype,
                   datlocale, datcollversion, pg_get_userbyid(datdba), datacl::text
            FROM pg_database WHERE datname=current_database()
        """).fetchone()
        settings = conn.execute("""
            SELECT pg_get_userbyid(setrole), setconfig FROM pg_db_role_setting
            WHERE setdatabase=(SELECT oid FROM pg_database WHERE datname=current_database())
            ORDER BY 1
        """).fetchall()
        extensions = conn.execute("""
            SELECT extname, extversion, nspname FROM pg_extension
            JOIN pg_namespace ON extnamespace=pg_namespace.oid ORDER BY 1
        """).fetchall()
        snapshot = conn.execute("SELECT pg_export_snapshot()").fetchone()[0]
        # Compare the entire disposable database, including global default grants
        # and dependencies outside the archive. Never persist the SQL text.
        ddl = _tool("pg_dump", params, "--schema-only", "--snapshot", snapshot)
        ddl = ddl.replace(b"\r\n", b"\n")
        guards = re.findall(rb"^\\(un)?restrict ([A-Za-z0-9]+)$", ddl, re.M)
        if len(guards) != 2 or guards[0][0] or guards[1] != (b"un", guards[0][1]):
            raise RecoveryError("Incomplete schema inventory.")
        ddl = re.sub(rb"^\\(?:un)?restrict [A-Za-z0-9]+$", b"", ddl, flags=re.M)
        return {"format": 1, "backend": _backend_digest(),
                "server": conn.info.server_version, "clients": clients,
                "schemas": sorted(SCHEMAS), "groups": sorted(GROUPS),
                "migrations": [list(row) for row in history], "roles": roles,
                "database": _digest([database, settings]), "extensions": _digest(extensions),
                "ddl": hashlib.sha256(ddl).hexdigest()}


def _inventory(conn) -> dict:
    _prepare(conn)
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
    try:
        manifest = json.loads(header)
    except (ValueError, RecursionError):
        raise RecoveryError("Invalid backup manifest.") from None
    if not isinstance(manifest, dict) or type(manifest.get("cluster")) is not int:
        raise RecoveryError("Invalid backup manifest.")
    return manifest, dump


def backup(dsn: str, path: Path, key: bytes) -> None:
    params = _local(dsn)
    cipher = Fernet(key)
    if path.suffix != ".vbi" or path.exists():
        raise RecoveryError("Choose a new .vbi file.")
    with psycopg.connect(**params) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        manifest = {"cluster": _cluster(conn), "inventory": _inventory(conn),
                    "roles": _role_digest(conn)}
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
        if not isinstance(manifest.get("inventory"), dict):
            raise RecoveryError("Invalid backup inventory.")
        if manifest.get("roles") != _role_digest(admin):
            raise RecoveryError("Missing or changed cluster role inventory. Review the backup release.")
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(ident))
        try:
            admin.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(ident))
            _tool("pg_restore", target, "--single-transaction", "--exit-on-error", data=dump)
            with psycopg.connect(**target) as conn:
                if _inventory(conn) != manifest["inventory"] or _role_digest(conn) != manifest["roles"]:
                    raise RecoveryError("Restored records or permissions differ from the snapshot.")
        except BaseException:
            admin.execute(sql.SQL("DROP DATABASE {}").format(ident))
            raise
    return name


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["backup", "verify", "restore", "inventory", "compare"])
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    try:
        if args.action in ("inventory", "compare"):
            current = inventory(os.environ["VAULTBI_TEST_DATABASE_URL"])
            if args.action == "inventory":
                with args.path.open("x", encoding="utf-8") as stream:
                    json.dump(current, stream, indent=2, sort_keys=True)
                print("Synthetic inventory saved. Review independently before using as a baseline.")
            else:
                reference = json.loads(args.path.read_text(encoding="utf-8"))
                if not isinstance(reference, dict) or _digest(reference) != _digest(current):
                    raise RecoveryError("Inventory differs from the reviewed baseline.")
                print("Synthetic inventory matches the reference.")
            return 0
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
