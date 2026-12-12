"""Static security and PostgreSQL 18 migration audits (no live DB required)."""

from __future__ import annotations

import re
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "db" / "migrations"


def _read_migration(name: str) -> str:
    return (MIGRATIONS_DIR / name).read_text(encoding="utf-8")


def test_migration_001_pg18_createrole_and_vault_isolation() -> None:
    sql = _read_migration("001_roles_and_vault.sql")
    sql_no_comments = re.sub(r"--[^\n]*", "", sql)
    assert "ON SCHEMA public" not in sql_no_comments
    assert "GRANT ledger_owner, bi_view_owner, bi_readonly_role, bi_exec_role" in sql
    assert "WITH INHERIT TRUE, SET TRUE" in sql
    assert "default_transaction_read_only = on" in sql
    assert "CREATE SCHEMA IF NOT EXISTS fintech_core AUTHORIZATION ledger_owner" in sql
    assert "ALTER SCHEMA fintech_core OWNER TO ledger_owner" in sql
    assert "CREATE SCHEMA IF NOT EXISTS bi_views AUTHORIZATION bi_view_owner" in sql
    assert "ALTER SCHEMA bi_views OWNER TO bi_view_owner" in sql
    assert "CREATE SCHEMA IF NOT EXISTS secure_vault" in sql
    assert "CREATE SCHEMA IF NOT EXISTS raw_staging" in sql
    assert "REVOKE ALL ON SCHEMA fintech_core FROM PUBLIC, bi_readonly_role, bi_exec_role" in sql
    assert "GRANT USAGE ON SCHEMA fintech_core TO bi_view_owner" in sql
    assert "REVOKE ALL ON SCHEMA bi_views FROM PUBLIC, bi_readonly_role, bi_exec_role" in sql
    assert "GRANT USAGE ON SCHEMA bi_views TO bi_readonly_role, bi_exec_role" in sql
    assert "REVOKE ALL ON SCHEMA secure_vault FROM PUBLIC, bi_view_owner, bi_readonly_role, bi_exec_role" in sql
    assert "REVOKE ALL ON SCHEMA raw_staging FROM PUBLIC, bi_view_owner, bi_readonly_role, bi_exec_role" in sql
    assert "SET search_path =" in sql


def test_migration_002_no_float_money_and_force_rls_policies() -> None:
    sql = _read_migration("002_core_tables_and_rls.sql")
    # All core tables must live in dedicated fintech_core schema (never schema public)
    assert "CREATE TABLE IF NOT EXISTS fintech_core." in sql
    assert "CREATE OR REPLACE FUNCTION fintech_core." in sql
    assert "ON SCHEMA public" not in sql
    # Ensure no floating-point columns anywhere in core tables
    assert not re.search(r"\b(?:FLOAT|REAL|DOUBLE\s+PRECISION)\b", sql, re.IGNORECASE)
    # Double-entry balance + immutability triggers
    assert "DEFERRABLE INITIALLY DEFERRED" in sql
    assert "enforce_balanced_ledger_entry" in sql
    assert "v_total_visible < 2" in sql
    assert "reject_ledger_mutation" in sql
    # FORCE RLS + InitPlan + FOR INSERT writer policy
    assert "FORCE ROW LEVEL SECURITY" in sql
    assert "SELECT NULLIF(current_setting(''app.tenant_id'', true), '''')::uuid" in sql
    assert "FOR INSERT TO ledger_owner WITH CHECK" in sql


def test_migration_003_views_owned_by_bi_view_owner_and_k_anonymity() -> None:
    sql = _read_migration("003_bi_views_and_exec_kpis.sql")
    # Never rely on CREATE ON SCHEMA public
    assert "GRANT CREATE ON SCHEMA public" not in sql
    assert "REVOKE CREATE ON SCHEMA public" not in sql
    assert "CREATE SCHEMA IF NOT EXISTS bi_views AUTHORIZATION bi_view_owner;" in sql
    assert "SET ROLE bi_view_owner;" in sql
    assert "CREATE VIEW bi_views.v_bi_exec_kpis" in sql
    assert "security_invoker = false, security_barrier = true" in sql
    assert "HAVING COUNT(DISTINCT t.merchant_id) >= 5" in sql
    assert "GRANT SELECT ON bi_views.v_bi_exec_kpis TO bi_exec_role;" in sql
    # Ensure pan_token_ref is never projected in any view SQL (ignoring comments)
    view_section = sql.split("SET ROLE bi_view_owner;")[1].split("RESET ROLE;")[0]
    view_sql_only = re.sub(r"--[^\n]*", "", view_section)
    assert "pan_token_ref" not in view_sql_only
    assert "secure_vault" not in view_sql_only
    assert "raw_staging" not in view_sql_only


def test_migrations_parse_with_pglast_and_have_no_public_objects() -> None:
    import pglast

    stmts_001 = pglast.parse_sql(_read_migration("001_roles_and_vault.sql"))
    stmts_002 = pglast.parse_sql(_read_migration("002_core_tables_and_rls.sql"))
    stmts_003 = pglast.parse_sql(_read_migration("003_bi_views_and_exec_kpis.sql"))
    stmts_004 = pglast.parse_sql(_read_migration("004_auth_and_otp.sql"))
    stmts_005 = pglast.parse_sql(_read_migration("005_chat_agent_memory.sql"))
    stmts_006 = pglast.parse_sql(_read_migration("006_runtime_and_reporting.sql"))
    stmts_007 = pglast.parse_sql(_read_migration("007_pilot_model_context.sql"))

    for raw_stmt in stmts_001:
        stmt = raw_stmt.stmt
        if isinstance(stmt, pglast.ast.CreateStmt):
            assert stmt.relation.schemaname in ("secure_vault", "raw_staging")

    for raw_stmt in stmts_002:
        stmt = raw_stmt.stmt
        if isinstance(stmt, pglast.ast.CreateStmt):
            assert stmt.relation.schemaname == "fintech_core"
        elif isinstance(stmt, pglast.ast.CreateFunctionStmt):
            assert len(stmt.funcname) == 2 and stmt.funcname[0].sval == "fintech_core"

    for raw_stmt in stmts_003:
        stmt = raw_stmt.stmt
        if isinstance(stmt, pglast.ast.ViewStmt):
            assert stmt.view.schemaname == "bi_views"

    for raw_stmt in stmts_004:
        stmt = raw_stmt.stmt
        if isinstance(stmt, pglast.ast.CreateStmt):
            assert stmt.relation.schemaname == "auth_core"

    for raw_stmt in stmts_005:
        stmt = raw_stmt.stmt
        if isinstance(stmt, pglast.ast.CreateStmt):
            assert stmt.relation.schemaname == "agent_core"

    for raw_stmt in stmts_006:
        stmt = raw_stmt.stmt
        if isinstance(stmt, pglast.ast.CreateFunctionStmt):
            assert len(stmt.funcname) == 2 and stmt.funcname[0].sval == "agent_core"
        elif isinstance(stmt, pglast.ast.ViewStmt):
            assert stmt.view.schemaname == "bi_views"

    for raw_stmt in stmts_007:
        stmt = raw_stmt.stmt
        if isinstance(stmt, pglast.ast.CreateStmt):
            assert stmt.relation.schemaname == "agent_core"


def test_migration_005_agent_core_isolated_and_tsvector_present() -> None:
    sql = _read_migration("005_chat_agent_memory.sql")
    sql_no_comments = re.sub(r"--[^\n]*", "", sql)
    assert "ON SCHEMA public" not in sql_no_comments
    assert not re.search(r"\b(?:FLOAT|REAL|DOUBLE\s+PRECISION)\b", sql_no_comments, re.IGNORECASE)
    assert "CREATE SCHEMA IF NOT EXISTS agent_core AUTHORIZATION ledger_owner;" in sql
    assert "REVOKE ALL ON SCHEMA agent_core FROM PUBLIC, bi_view_owner, bi_readonly_role, bi_exec_role;" in sql
    assert "USING GIN (search_tsv)" in sql
    assert "TSVECTOR GENERATED ALWAYS AS" in sql
