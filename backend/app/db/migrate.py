"""Transactional PostgreSQL migration runner. Use a dedicated direct owner connection."""

from __future__ import annotations

import argparse
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

import psycopg
from pglast import ast, parse_sql

from app.db.connection import connect_direct

DEFAULT_MIGRATIONS_DIR = Path(__file__).resolve().parents[3] / "db" / "migrations"
LOCK_ID = 0x5641554C544249
LEGACY_VERSIONS = range(13, 18)
# Immutable filenames and normalized checksums from the last untracked release.
LEGACY_MANIFEST = "b8acbd354ff64ca09ae9e90e4cbabdfa74b55951f4330e190b6ee990400bbc53"


class MigrationError(RuntimeError):
    """The release or database needs operator review."""


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    sql: str
    checksum: str


def list_migration_files(migrations_dir: Path = DEFAULT_MIGRATIONS_DIR) -> list[Path]:
    files = sorted(p for p in migrations_dir.iterdir() if p.suffix.lower() == ".sql")
    if not files:
        raise FileNotFoundError(f"No SQL migrations in {migrations_dir}")
    for version, path in enumerate(files, 1):
        if (not path.is_file() or path.is_symlink()
                or not re.fullmatch(rf"{version:03d}_[a-z0-9_]+\.sql", path.name)):
            raise MigrationError(f"Expected a unique migration {version:03d}_name.sql, found {path.name}")
    return files


def _load(directory: Path) -> list[Migration]:
    scripts = []
    for version, path in enumerate(list_migration_files(directory), 1):
        # Snapshot once, normalizing Windows and Unix line endings before hashing and execution.
        sql = path.read_text(encoding="utf-8")
        statements = parse_sql(sql)
        if not statements or any(isinstance(s.stmt, ast.TransactionStmt) for s in statements):
            raise MigrationError(f"{path.name} must contain SQL without transaction control")
        scripts.append(Migration(version, path.name, sql, hashlib.sha256(sql.encode()).hexdigest()))
    return scripts


# Key schema landmarks, not a substitute for checking the original deployment records.
# Each group lists the first version in which the objects are required.
_LANDMARKS = {
    13: """
        secure_vault.cardholder_pii raw_staging.fx_rates_stage raw_staging.mcc_stage
        raw_staging.sanctions_stage raw_staging.synthetic_events_stage
        fintech_core.ingestion_runs fintech_core.currencies fintech_core.mcc_reference
        fintech_core.sanctions_watchlist fintech_core.fx_rates_daily fintech_core.bi_query_audit_log
        fintech_core.merchants fintech_core.accounts fintech_core.payment_intents
        fintech_core.transactions fintech_core.settlement_batches fintech_core.ledger_entries
        fintech_core.ledger_postings fintech_core.disputes_chargebacks fintech_core.risk_signals
        bi_views.v_bi_txn_summary bi_views.v_bi_ledger_postings bi_views.v_bi_settlement_batches
        bi_views.v_bi_vamp_disputes bi_views.v_bi_compliance_risk bi_views.v_bi_exec_kpis
        auth_core.users auth_core.email_otp_tokens auth_core.refresh_sessions auth_core.role_change_audit
        agent_core.chat_threads agent_core.chat_messages agent_core.golden_sql_examples
        agent_core.hitl_approvals agent_core.csv_export_audit agent_core.provider_checks
        auth_core.admin_invitations auth_core.admin_access_events agent_core.studio_sources
        agent_core.studio_guidance agent_core.studio_published_guidance auth_core.role_change_approvals
        auth_core.google_identities auth_core.request_budgets auth_core.admin_signins
        auth_core.admin_security_events auth_core.users.admin_allowed auth_core.refresh_sessions.device
        agent_core.chat_threads.turn_token agent_core.chat_threads.turn_until !cancel_pending_signins
    """,
    14: """auth_core.users.membership auth_core.users.membership_revision
           auth_core.role_change_approvals.membership_revision auth_core.membership_events""",
    15: """auth_core.password_recovery auth_core.password_events !cancel_recovery
           auth_core.rotate_password(uuid,uuid,text,text,uuid,text)""",
    16: """auth_core.workspace_invitations auth_core.match_workspace_invite(uuid,text,uuid)
           !retire_issuer_invitations""",
    17: """auth_core.admin_access_events.target_user_id auth_core.workspace_mail
           auth_core.workspace_mail_results auth_core.access_history""",
}


def _verify_schema(conn: psycopg.Connection, version: int) -> None:
    expected = {key: since <= version for since, group in _LANDMARKS.items() for key in group.split()}
    rows = conn.execute("""
        SELECT key, CASE
            WHEN left(key,1)='!' THEN EXISTS (
                SELECT FROM pg_trigger WHERE tgrelid=to_regclass('auth_core.users')
                AND tgname=substr(key,2) AND tgenabled IN ('O','A'))
            WHEN strpos(key,'(')>0 THEN to_regprocedure(key) IS NOT NULL
            WHEN split_part(key,'.',3)<>'' THEN EXISTS (
                SELECT FROM pg_attribute WHERE attrelid=to_regclass(split_part(key,'.',1)||'.'||split_part(key,'.',2))
                AND attname=split_part(key,'.',3) AND NOT attisdropped)
            ELSE to_regclass(key) IS NOT NULL END
        FROM unnest(%s::text[]) AS markers(key)
    """, (list(expected),)).fetchall()
    mismatches = [name for name, present in rows if expected[name] != present]
    if mismatches:
        raise MigrationError(f"Schema incompatible with {version:03d}. Check {', '.join(mismatches[:4])}")


def _verify_history(scripts: list[Migration], rows: list[tuple]) -> int:
    if not rows or len(rows) > len(scripts):
        raise MigrationError("Empty or newer migration history. Check the database and release.")
    for script, row in zip(scripts, rows):
        if row != (script.version, script.name, script.checksum):
            raise MigrationError(f"Migration history mismatch at {script.name}. Restore the original release files.")
    return len(rows)


def _record(conn: psycopg.Connection, script: Migration, baseline: bool) -> None:
    conn.execute("""
        INSERT INTO vaultbi_migrations.history(version, filename, checksum, baselined)
        VALUES (%s, %s, %s, %s)
    """, (script.version, script.name, script.checksum, baseline))


def _plan(conn: psycopg.Connection, scripts: list[Migration], baseline: int | None) -> int:
    tracked, existing = conn.execute("""
        SELECT to_regnamespace('vaultbi_migrations') IS NOT NULL,
               EXISTS (SELECT FROM pg_namespace WHERE nspname IN
                       ('auth_core','agent_core','fintech_core','bi_views','secure_vault','raw_staging'))
    """).fetchone()
    if tracked:
        if baseline is not None:
            raise MigrationError("Cannot baseline an already tracked database.")
        rows = conn.execute("""
            SELECT version, filename, checksum FROM vaultbi_migrations.history ORDER BY version
        """).fetchall()
        count = _verify_history(scripts, rows)
        if count < 13 and existing:
            raise MigrationError("Incomplete VaultBI migration history. Check the database and release.")
        if count >= 13:
            _verify_schema(conn, count)
        return count
    if not existing:
        if baseline is not None:
            raise MigrationError("Cannot baseline a fresh database.")
        return 0
    if baseline not in LEGACY_VERSIONS or baseline > len(scripts):
        raise MigrationError("Untracked workspace. Verify the deployed release and specify --baseline 013 through 017.")
    _verify_schema(conn, baseline)
    return baseline


def _run(conn: psycopg.Connection, scripts: list[Migration], baseline: int | None, preview: bool) -> list[str]:
    # One transaction holds the lock across validation, DDL and history writes.
    # An error rolls back the whole batch, including any new registry.
    with conn.transaction():
        if not conn.execute("SELECT pg_try_advisory_xact_lock(%s)", (LOCK_ID,)).fetchone()[0]:
            raise MigrationError("Another migration is in progress. Retry after it completes.")
        count = _plan(conn, scripts, baseline)
        pending = scripts[count:]
        if preview:
            return [s.name for s in pending]
        if not count or baseline is not None:
            conn.execute("CREATE SCHEMA vaultbi_migrations")
            conn.execute("REVOKE ALL ON SCHEMA vaultbi_migrations FROM PUBLIC")
            conn.execute("""
                CREATE TABLE vaultbi_migrations.history (
                    version integer PRIMARY KEY CHECK (version > 0),
                    filename text UNIQUE NOT NULL,
                    checksum text NOT NULL CHECK (checksum ~ '^[0-9a-f]{64}$'),
                    baselined boolean NOT NULL,
                    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
                    recorded_by name NOT NULL DEFAULT current_user
                )
            """)
            conn.execute("REVOKE ALL ON vaultbi_migrations.history FROM PUBLIC")
        if baseline is not None:
            for script in scripts[:count]:
                _record(conn, script, True)
            return []  # Adoption never executes migration SQL.
        for script in pending:
            conn.execute(script.sql)
            _record(conn, script, False)
        if pending and len(scripts) >= 13:
            _verify_schema(conn, len(scripts))
        return [s.name for s in pending]


def apply_migrations(
    conn: psycopg.Connection | None = None,
    migrations_dir: Path = DEFAULT_MIGRATIONS_DIR,
    *,
    baseline: int | None = None,
    preview: bool = False,
) -> list[str]:
    """Return filenames applied or pending. Baseline only records the approved prefix."""
    scripts = _load(migrations_dir)
    if migrations_dir == DEFAULT_MIGRATIONS_DIR or baseline is not None:
        manifest = "".join(f"{s.name} {s.checksum}\n" for s in scripts[:17])
        if hashlib.sha256(manifest.encode()).hexdigest() != LEGACY_MANIFEST:
            raise MigrationError("Release files 001 through 017 differ from the approved legacy manifest.")
    if conn is not None:
        return _run(conn, scripts, baseline, preview)
    with connect_direct() as direct_conn:
        return _run(direct_conn, scripts, baseline, preview)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", action="store_true", help="Validate and list pending SQL without writing.")
    parser.add_argument("--baseline", type=int, choices=LEGACY_VERSIONS,
                        help="Adopt a verified legacy version without applying SQL.")
    args = parser.parse_args()
    try:
        names = apply_migrations(baseline=args.baseline, preview=args.plan)
    except MigrationError as exc:
        parser.error(str(exc))
    if args.baseline is not None:
        action = "Would baseline" if args.plan else "Recorded baseline"
        print(f"{action} through {args.baseline:03d}.")
        if not args.plan:
            print("No migration SQL executed. Run --plan before upgrading.")
            return 0
    print(f"{'Pending' if args.plan else 'Applied'} migrations ({len(names)}): {', '.join(names) or 'none'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
