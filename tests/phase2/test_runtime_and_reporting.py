"""Integration coverage for the API login, tenant memory, receipts, and KPIs."""

import hashlib
import os
import uuid
from decimal import Decimal

import psycopg
import pytest

from app.agent.formatter import build_query_result_snapshot, write_query_audit_log
from app.agent.golden_seed import seed_golden_examples
from app.agent.overview import build_overview_payload
from app.auth.bootstrap import upsert_verified_user
from app.auth.rbac import ROLE_CAPABILITIES
from app.db.connection import ActorPermissionChanged, actor_transaction, connect_direct, connect_runtime, runtime_pool
from app.db.migrate import apply_migrations
from app.db.query import execute_readonly_sql
from app.ingestion.verified_importer import run_reference_ingestion, seed_synthetic_acquiring_ledger

pytestmark = [pytest.mark.db, pytest.mark.runtime]


def test_runtime_rejects_the_migration_login(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL_RUNTIME", os.environ["DATABASE_URL_DIRECT"])
    with pytest.raises(RuntimeError, match="missing its runtime role or has owner privileges"), connect_runtime():
        pytest.fail("The migration account must never be usable as the API login")
    with runtime_pool(os.environ["DATABASE_URL_RUNTIME"]) as pool:
        with pytest.raises(RuntimeError, match="missing its runtime role or has owner privileges"), connect_runtime(pool):
            pytest.fail("Pooling must not bypass runtime privilege checks")


def test_runtime_pool_clears_session_state_and_rolls_back():
    with runtime_pool(os.environ["DATABASE_URL_RUNTIME"]) as pool:
        pool.resize(0, 1)
        with connect_runtime(pool) as conn:
            pid = conn.info.backend_pid
            conn.execute("SELECT set_config('app.tenant_id', %s, false)", (str(uuid.uuid4()),))
            conn.execute("CREATE TEMP TABLE pool_probe (id integer)")
        with pytest.raises(ValueError, match="rollback"), connect_runtime(pool) as conn:
            assert conn.info.backend_pid == pid
            assert not conn.execute("SELECT current_setting('app.tenant_id', true)").fetchone()[0]
            assert conn.execute("SELECT to_regclass('pg_temp.pool_probe')").fetchone()[0] is None
            conn.execute("SELECT set_config('app.user_role', 'admin', true)")
            raise ValueError("rollback")
        with connect_runtime(pool) as conn:
            assert conn.info.backend_pid == pid
            assert not conn.execute("SELECT current_setting('app.user_role', true)").fetchone()[0]
    assert pool.closed


def test_runtime_actor_boundaries_and_immutable_snapshot() -> None:
    tenant, other_tenant, thread = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    users = {}
    with connect_direct() as operator:
        apply_migrations(operator)
        for label, scope, role in (
            ("owner", tenant, "finance_analyst"),
            ("reviewer", tenant, "compliance_officer"),
            ("admin", tenant, "admin"),
            ("neighbor", other_tenant, "admin"),
        ):
            username = f"{label}_{uuid.uuid4().hex}"
            users[label] = upsert_verified_user(
                operator, username=username, email=f"{username}@example.com", password="synthetic-only",
                role=role, tenant_id=scope,
            )

    snapshot = build_query_result_snapshot(
        ["merchant", "contact", "amount_minor"],
        [("=example", "contact@example.com", Decimal("-100"))],
    )
    assert snapshot
    assert b"'=example" in snapshot.csv_bytes
    assert b"contact@example.com" not in snapshot.csv_bytes
    assert b",-100\r\n" in snapshot.csv_bytes
    assert hashlib.sha256(snapshot.csv_bytes).hexdigest() == snapshot.sha256

    with connect_runtime() as conn:
        assert conn.execute("SELECT count(*) FROM agent_core.chat_threads").fetchone()[0] == 0
        conn.rollback()
        with actor_transaction(conn, tenant, users["owner"], "finance_analyst"):
            conn.execute(
                """
                INSERT INTO agent_core.chat_threads (thread_id, tenant_id, user_id, title, access_role)
                VALUES (%s, %s, %s, 'Synthetic finance analysis', 'finance_analyst')
                """,
                (thread, tenant, users["owner"]),
            )
            conn.execute(
                """
                INSERT INTO agent_core.chat_messages (message_id, thread_id, tenant_id, role, content_redacted)
                VALUES (%s, %s, %s, 'assistant', 'Synthetic result')
                """,
                (uuid.uuid4(), thread, tenant),
            )
            audit = write_query_audit_log(
                conn, tenant_id=tenant, user_id=users["owner"], user_role="finance_analyst",
                question_redacted="Synthetic result", sql_hash_sha256="a" * 64, executed_sql="SELECT 1",
                row_count=1, db_execution_ms=1, gate_decision="allowed", snapshot=snapshot,
            )
            assert conn.execute(
                "SELECT result_csv, result_sha256 FROM fintech_core.bi_query_audit_log WHERE audit_id = %s",
                (audit,),
            ).fetchone() == (snapshot.csv_bytes, snapshot.sha256)
            with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
                conn.execute("UPDATE fintech_core.bi_query_audit_log SET result_csv = NULL WHERE audit_id = %s", (audit,))

        with actor_transaction(conn, tenant, users["admin"], "admin"):
            assert seed_golden_examples(conn, tenant_id=tenant) > 0
            assert conn.execute("SELECT count(*) FROM agent_core.chat_threads").fetchone()[0] == 1
            assert conn.execute("SELECT count(*) FROM agent_core.golden_sql_examples").fetchone()[0] > 0
        with actor_transaction(conn, tenant, users["reviewer"], "compliance_officer"):
            assert conn.execute("SELECT count(*) FROM agent_core.chat_messages").fetchone()[0] == 0
        with actor_transaction(conn, other_tenant, users["neighbor"], "admin"):
            assert conn.execute("SELECT count(*) FROM agent_core.chat_threads").fetchone()[0] == 0
            assert conn.execute("SELECT count(*) FROM agent_core.golden_sql_examples").fetchone()[0] == 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            conn.execute("SELECT * FROM secure_vault.cardholder_pii")

        with connect_direct() as operator, operator.transaction():
            operator.execute("UPDATE auth_core.users SET role = 'executive_viewer' WHERE user_id = %s", (users["owner"],))
        with pytest.raises(ActorPermissionChanged), actor_transaction(conn, tenant, users["owner"], "finance_analyst"):
            pytest.fail("The former role must be rejected before any scoped operation")
        with actor_transaction(conn, tenant, users["owner"], "executive_viewer"):
            assert conn.execute("SELECT count(*) FROM agent_core.chat_threads").fetchone()[0] == 0
            assert conn.execute(
                "SELECT count(*) FROM fintech_core.bi_query_audit_log WHERE audit_id = %s", (audit,),
            ).fetchone()[0] == 0


def test_dashboard_reconciles_settled_usd_and_database_roles() -> None:
    tenant = uuid.uuid4()
    with connect_direct() as operator:
        apply_migrations(operator)
        run_reference_ingestion(operator, offline=True)
        seed_synthetic_acquiring_ledger(operator, tenant_id=tenant)
        with operator.transaction():
            operator.execute(
                """
                UPDATE fintech_core.transactions SET status = 'captured'
                WHERE txn_id = (
                    SELECT txn_id FROM fintech_core.transactions
                    WHERE tenant_id = %s AND currency = 'USD' AND status = 'settled' LIMIT 1
                )
                """,
                (tenant,),
            )
            expected = operator.execute(
                """
                SELECT sum(gross_amount_minor) FROM fintech_core.transactions
                WHERE tenant_id = %s AND currency = 'USD' AND effective_date BETWEEN CURRENT_DATE - 29 AND CURRENT_DATE
                  AND txn_type IN ('sale', 'capture') AND status = 'settled'
                """,
                (tenant,),
            ).fetchone()[0]
    assert expected is not None

    with connect_runtime() as conn:
        for role, cap in ROLE_CAPABILITIES.items():
            dashboard = build_overview_payload(conn, role=role, tenant_id=tenant, statement_timeout_ms=8000)
            assert dashboard["currency_totals"]["USD"]["gpv_minor"] == str(expected)
            if role in ("finance_analyst", "executive_viewer"):
                assert all("Visa VAMP" not in prompt for prompt in dashboard["starter_prompts"])

            actual_grants = conn.execute(
                """
                SELECT ns.nspname || '.' || view.relname
                FROM pg_class view JOIN pg_namespace ns ON ns.oid = view.relnamespace
                WHERE ns.nspname = 'bi_views' AND view.relkind = 'v'
                  AND has_table_privilege(%s, view.oid, 'SELECT')
                """,
                (cap.db_role,),
            ).fetchall()
            assert {row[0] for row in actual_grants} == set(cap.allowed_views)
            conn.rollback()
        assert execute_readonly_sql(
            conn, normalized_sql="SELECT count(*) FROM bi_views.v_bi_exec_kpis",
            db_role="bi_admin_role", tenant_id=tenant, statement_timeout_ms=8000,
        )[1][0][0] > 0
