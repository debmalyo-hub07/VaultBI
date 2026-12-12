"""Phase 1 live Neon PostgreSQL 18 tests: double-entry triggers, immutability, 4-role isolation & InitPlan RLS."""

from __future__ import annotations

import uuid
from datetime import date

import psycopg
import pytest

from app.db.connection import (
    BI_SEARCH_PATH,
    clear_tenant_context,
    connect_direct,
    connect_pooler,
    set_search_path,
    set_tenant_context,
)
from app.db.migrate import apply_migrations
from app.ingestion.verified_importer import (
    deterministic_uuid,
    run_reference_ingestion,
    seed_synthetic_acquiring_ledger,
)

def _plan_has_initplan(node: object) -> bool:
    if isinstance(node, dict):
        if node.get("Parent Relationship") == "InitPlan":
            return True
        return any(_plan_has_initplan(v) for v in node.values())
    if isinstance(node, list):
        return any(_plan_has_initplan(item) for item in node)
    return False


@pytest.mark.db
def test_double_entry_balance_and_immutability_triggers() -> None:
    tenant_id = uuid.UUID("11111111-1111-4111-8111-111111111111")
    with connect_direct() as conn:
        apply_migrations(conn)
        run_reference_ingestion(conn, offline=True)
        seed_synthetic_acquiring_ledger(conn, tenant_id=tenant_id)

        # Grab valid account_id and entry_id for negative tests
        with conn.transaction():
            set_tenant_context(conn, tenant_id)
            acct_row = conn.execute("SELECT account_id FROM accounts LIMIT 1").fetchone()
            entry_row = conn.execute("SELECT entry_id FROM ledger_entries LIMIT 1").fetchone()
            posting_row = conn.execute("SELECT posting_id FROM ledger_postings LIMIT 1").fetchone()
            assert acct_row and entry_row and posting_row
            account_id = acct_row[0]
            existing_entry_id = entry_row[0]
            existing_posting_id = posting_row[0]

        # 1. Unbalanced ledger_postings commit must fail via DEFERRABLE trigger
        bad_entry_id = uuid.uuid4()
        with pytest.raises(psycopg.errors.CheckViolation):
            with conn.transaction():
                set_tenant_context(conn, tenant_id)
                conn.execute(
                    """
                    INSERT INTO ledger_entries (entry_id, tenant_id, idempotency_key, entry_type)
                    VALUES (%s, %s, %s, 'adjustment')
                    """,
                    (bad_entry_id, tenant_id, f"unbalanced-{bad_entry_id}"),
                )
                conn.execute(
                    """
                    INSERT INTO ledger_postings (tenant_id, entry_id, account_id, currency, direction, amount_minor)
                    VALUES (%s, %s, %s, 'USD', 1, 5000),
                           (%s, %s, %s, 'USD', -1, 4900)
                    """,
                    (tenant_id, bad_entry_id, account_id, tenant_id, bad_entry_id, account_id),
                )

        # 2. UPDATE and DELETE on ledger_entries / ledger_postings must raise immutability error
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
            with conn.transaction():
                set_tenant_context(conn, tenant_id)
                conn.execute(
                    "UPDATE ledger_postings SET amount_minor = amount_minor + 1 WHERE posting_id = %s",
                    (existing_posting_id,),
                )

        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
            with conn.transaction():
                set_tenant_context(conn, tenant_id)
                conn.execute(
                    "DELETE FROM ledger_entries WHERE entry_id = %s",
                    (existing_entry_id,),
                )


@pytest.mark.db
def test_role_isolation_views_exec_kpis_and_cross_tenant_rls() -> None:
    tenant_a = uuid.UUID("11111111-1111-4111-8111-111111111111")
    tenant_b = uuid.UUID("22222222-2222-4222-8222-222222222222")

    with connect_direct() as conn:
        apply_migrations(conn)
        run_reference_ingestion(conn, offline=True)
        seed_synthetic_acquiring_ledger(conn, tenant_id=tenant_a)
        seed_synthetic_acquiring_ledger(conn, tenant_id=tenant_b, seed=20260402)

        # 1. bi_readonly_role can query all 5 v_bi_* views with InitPlan RLS
        bi_views = (
            "v_bi_txn_summary",
            "v_bi_ledger_postings",
            "v_bi_settlement_batches",
            "v_bi_vamp_disputes",
            "v_bi_compliance_risk",
        )
        with conn.transaction():
            conn.execute("SET LOCAL ROLE bi_readonly_role")
            set_tenant_context(conn, tenant_a)
            for view_name in bi_views:
                tenants = conn.execute(f"SELECT DISTINCT tenant_id FROM {view_name}").fetchall()
                assert tenants == [(tenant_a,)], f"Expected only tenant A in {view_name}"

            # Verify EXPLAIN uses InitPlan for RLS scalar subselect
            explain_row = conn.execute(
                "EXPLAIN (FORMAT JSON) SELECT * FROM v_bi_ledger_postings LIMIT 10"
            ).fetchone()
            assert explain_row is not None
            assert _plan_has_initplan(explain_row[0][0]["Plan"])

            # Verify pan_token_ref is absent from views in dedicated bi_views schema
            cols = {
                r[0]
                for r in conn.execute(
                    """
                    SELECT column_name
                    FROM information_schema.columns
                    WHERE table_schema = 'bi_views'
                      AND table_name IN ('v_bi_txn_summary', 'v_bi_ledger_postings')
                    """
                ).fetchall()
            }
            assert "pan_token_ref" not in cols

        # 2. bi_readonly_role gets permission denied on base tables, secure_vault, and raw_staging
        for forbidden in (
            "SELECT 1 FROM fintech_core.ledger_postings LIMIT 1",
            "SELECT 1 FROM secure_vault.cardholder_pii LIMIT 1",
            "SELECT 1 FROM raw_staging.synthetic_events_stage LIMIT 1",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():
                    conn.execute("SET LOCAL ROLE bi_readonly_role")
                    set_tenant_context(conn, tenant_a)
                    conn.execute(forbidden)

        # Unqualified base-table lookup also fails for BI role (fintech_core not accessible)
        with pytest.raises(psycopg.errors.Error):
            with conn.transaction():
                conn.execute("SET LOCAL ROLE bi_readonly_role")
                set_tenant_context(conn, tenant_a)
                conn.execute("SELECT 1 FROM ledger_postings LIMIT 1")

        # 3. bi_exec_role succeeds on v_bi_exec_kpis (>=5 merchants/bucket) and hides <5 merchant JPY bucket
        with conn.transaction():
            conn.execute("SET LOCAL ROLE bi_exec_role")
            set_tenant_context(conn, tenant_a)
            exec_rows = conn.execute(
                "SELECT currency, merchant_tier, distinct_merchants FROM v_bi_exec_kpis"
            ).fetchall()
            assert len(exec_rows) >= 3
            assert all(r[2] >= 5 for r in exec_rows)
            assert all(r[0] == "USD" for r in exec_rows)

        # 4. bi_exec_role gets permission denied on row-level v_bi_* views
        for forbidden_view in bi_views:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():
                    conn.execute("SET LOCAL ROLE bi_exec_role")
                    set_tenant_context(conn, tenant_a)
                    conn.execute(f"SELECT 1 FROM {forbidden_view} LIMIT 1")

        # 5. Switching tenant reveals only its own rows. Unset context returns zero.
        with conn.transaction():
            conn.execute("SET LOCAL ROLE bi_readonly_role")
            set_tenant_context(conn, tenant_b)
            for view_name in bi_views:
                tenants = conn.execute(f"SELECT DISTINCT tenant_id FROM {view_name}").fetchall()
                assert tenants == [(tenant_b,)], f"Expected only tenant B in {view_name}"

            clear_tenant_context(conn)
            for view_name in bi_views:
                assert conn.execute(f"SELECT COUNT(*) FROM {view_name}").fetchone()[0] == 0


@pytest.mark.db
def test_pooler_search_path_and_set_local_role() -> None:
    tenant_a = uuid.UUID("11111111-1111-4111-8111-111111111111")
    with connect_direct() as direct_conn:
        apply_migrations(direct_conn)
        run_reference_ingestion(direct_conn, offline=True)
        seed_synthetic_acquiring_ledger(direct_conn, tenant_id=tenant_a)

    with connect_pooler() as pooler_conn:
        # 1. Session-initialized search_path + SET LOCAL ROLE bi_readonly_role
        with pooler_conn.transaction():
            pooler_conn.execute("SET LOCAL ROLE bi_readonly_role")
            set_tenant_context(pooler_conn, tenant_a)
            cnt = pooler_conn.execute("SELECT COUNT(*) FROM v_bi_txn_summary").fetchone()[0]
            assert cnt > 0

        # 2. Explicit transaction-local search_path + SET LOCAL ROLE bi_exec_role (PgBouncer-safe)
        with pooler_conn.transaction():
            set_search_path(pooler_conn, BI_SEARCH_PATH, local=True)
            pooler_conn.execute("SET LOCAL ROLE bi_exec_role")
            set_tenant_context(pooler_conn, tenant_a)
            exec_rows = pooler_conn.execute(
                "SELECT currency, merchant_tier, distinct_merchants FROM v_bi_exec_kpis"
            ).fetchall()
            assert len(exec_rows) >= 3
            assert all(r[2] >= 5 for r in exec_rows)

        # 3. Base table access still denied over -pooler under bi_readonly_role
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with pooler_conn.transaction():
                set_search_path(pooler_conn, BI_SEARCH_PATH, local=True)
                pooler_conn.execute("SET LOCAL ROLE bi_readonly_role")
                set_tenant_context(pooler_conn, tenant_a)
                pooler_conn.execute("SELECT 1 FROM fintech_core.ledger_postings LIMIT 1")

        # 4. Unqualified base-table lookup also fails over -pooler under bi_readonly_role
        with pytest.raises(psycopg.errors.Error):
            with pooler_conn.transaction():
                set_search_path(pooler_conn, BI_SEARCH_PATH, local=True)
                pooler_conn.execute("SET LOCAL ROLE bi_readonly_role")
                set_tenant_context(pooler_conn, tenant_a)
                pooler_conn.execute("SELECT 1 FROM ledger_postings LIMIT 1")

        # 5. SET LOCAL ROLE + local search_path do not leak into subsequent transactions
        with pooler_conn.transaction():
            set_tenant_context(pooler_conn, tenant_a)
            cnt_direct_role = pooler_conn.execute(
                "SELECT COUNT(*) FROM ledger_entries"
            ).fetchone()[0]
            assert cnt_direct_role > 0
