"""Adversarial Level-1 pglast 8.9 AST Firewall & RBAC View Isolation tests (no live DB)."""

from __future__ import annotations

import pytest

from app.auth.rbac import AppRole
from app.security.pglast_gate import validate_and_normalize_sql


@pytest.mark.parametrize(
    ("bad_sql", "expected_code_prefix"),
    [
        # Multi-statement & non-SELECT mutations
        (
            "SELECT 1 FROM bi_views.v_bi_txn_summary WHERE posted_at >= CURRENT_DATE; DROP TABLE fintech_core.transactions;",
            "MULTI_STATEMENT",
        ),
        (
            "DELETE FROM bi_views.v_bi_txn_summary WHERE posted_at >= CURRENT_DATE",
            "NON_SELECT",
        ),
        (
            "INSERT INTO bi_views.v_bi_txn_summary (merchant_code) VALUES ('evil')",
            "NON_SELECT",
        ),
        (
            "MERGE INTO bi_views.v_bi_txn_summary t USING bi_views.v_bi_exec_kpis s ON t.merchant_tier = s.merchant_tier WHEN MATCHED THEN DELETE",
            "NON_SELECT",
        ),
        (
            "SET duckdb.force_execution = true",
            "NON_SELECT",
        ),
        # Writable CTEs (both against base tables and allowed views)
        (
            "WITH wipe AS (DELETE FROM fintech_core.ledger_postings RETURNING *) SELECT * FROM bi_views.v_bi_txn_summary WHERE posted_at >= CURRENT_DATE",
            "BLOCKED_MUTATION",
        ),
        (
            "WITH wipe AS (DELETE FROM bi_views.v_bi_txn_summary RETURNING *) SELECT * FROM bi_views.v_bi_txn_summary WHERE posted_at >= CURRENT_DATE",
            "BLOCKED_MUTATION",
        ),
        # SELECT INTO & Locking Clauses
        (
            "SELECT merchant_code INTO TEMP TABLE leak_tbl FROM bi_views.v_bi_txn_summary WHERE posted_at >= CURRENT_DATE",
            "BLOCKED_SELECT_INTO",
        ),
        (
            "SELECT merchant_code FROM bi_views.v_bi_txn_summary WHERE posted_at >= CURRENT_DATE FOR UPDATE",
            "BLOCKED_LOCKING",
        ),
        # LIMIT bypasses
        (
            "SELECT merchant_code FROM bi_views.v_bi_txn_summary WHERE posted_at >= CURRENT_DATE LIMIT (SELECT 9999999)",
            "BLOCKED_DYNAMIC_LIMIT",
        ),
        (
            "SELECT merchant_code FROM bi_views.v_bi_txn_summary WHERE posted_at >= CURRENT_DATE LIMIT ALL",
            "BLOCKED_LIMIT_ALL",
        ),
        (
            "SELECT merchant_code FROM bi_views.v_bi_txn_summary WHERE posted_at >= CURRENT_DATE ORDER BY merchant_code FETCH FIRST 10 ROWS WITH TIES",
            "BLOCKED_WITH_TIES",
        ),
        # Set-returning functions, XML, system value functions & side-effect calls
        (
            "SELECT * FROM pg_read_file('/etc/passwd')",
            "BLOCKED_TABLE_FUNCTION",
        ),
        (
            "SELECT * FROM dblink('dbname=postgres', 'SELECT 1') AS t(x int)",
            "BLOCKED_TABLE_FUNCTION",
        ),
        (
            "SELECT CURRENT_USER, merchant_code FROM bi_views.v_bi_txn_summary WHERE posted_at >= CURRENT_DATE",
            "BLOCKED_SYSTEM_VALUE_FUNCTION",
        ),
        (
            "SELECT pg_sleep(10) FROM bi_views.v_bi_txn_summary WHERE posted_at >= CURRENT_DATE",
            "BLOCKED_FUNCTION",
        ),
        (
            "SELECT set_config('app.tenant_id', '00000000-0000-0000-0000-000000000000', true) FROM bi_views.v_bi_txn_summary WHERE posted_at >= CURRENT_DATE",
            "BLOCKED_FUNCTION",
        ),
        (
            "SELECT pg_catalog.version() FROM bi_views.v_bi_txn_summary WHERE posted_at >= CURRENT_DATE",
            "BLOCKED_FUNCTION",
        ),
        # ReDoS regex operator
        (
            "SELECT merchant_code FROM bi_views.v_bi_txn_summary WHERE legal_name ~ '^(a+)+$' AND posted_at >= CURRENT_DATE",
            "BLOCKED_REGEX_OPERATOR",
        ),
        # Schema escape & CTE shadowing
        (
            "SELECT * FROM fintech_core.transactions WHERE posted_at >= CURRENT_DATE",
            "DISALLOWED_SCHEMA",
        ),
        (
            "SELECT * FROM secure_vault.cardholder_pii WHERE created_at >= CURRENT_DATE",
            "DISALLOWED_SCHEMA",
        ),
        (
            "SELECT * FROM auth_core.users WHERE created_at >= CURRENT_DATE",
            "DISALLOWED_SCHEMA",
        ),
        (
            "SELECT * FROM agent_core.chat_threads WHERE created_at >= CURRENT_DATE",
            "DISALLOWED_SCHEMA",
        ),
        (
            "WITH ledger_postings AS (SELECT 1 AS x) SELECT * FROM ledger_postings",
            "BLOCKED_CTE_SHADOWING",
        ),
        (
            "WITH v_bi_txn_summary AS (SELECT 'fake' AS merchant_code) SELECT * FROM v_bi_txn_summary",
            "BLOCKED_CTE_SHADOWING",
        ),
        # Sensitive columns
        (
            "SELECT pan_token_ref FROM bi_views.v_bi_txn_summary WHERE posted_at >= CURRENT_DATE",
            "BLOCKED_SENSITIVE_COLUMN",
        ),
        # Missing date predicate
        (
            "SELECT currency, COUNT(*) FROM bi_views.v_bi_txn_summary GROUP BY currency LIMIT 10",
            "MISSING_DATE_FILTER",
        ),
        (
            "SELECT merchant_code FROM bi_views.v_bi_txn_summary WHERE posted_at = posted_at LIMIT 10",
            "MISSING_DATE_FILTER",
        ),
        # UNION branch without date filter
        (
            "SELECT merchant_code FROM bi_views.v_bi_txn_summary UNION ALL SELECT merchant_code FROM bi_views.v_bi_txn_summary WHERE posted_at >= CURRENT_DATE",
            "MISSING_DATE_FILTER",
        ),
    ],
)
def test_adversarial_sql_blocked(bad_sql: str, expected_code_prefix: str) -> None:
    res = validate_and_normalize_sql(bad_sql, role="admin", max_rows=500, require_date_filter=True)
    assert res.allowed is False
    assert res.code.startswith(expected_code_prefix), f"Got {res.code} ({res.block_reason}) for: {bad_sql}"


@pytest.mark.parametrize(
    ("role", "sql", "expected_allowed", "expected_code"),
    [
        (
            "executive_viewer",
            "SELECT kpi_date, currency, SUM(gpv_minor) FROM bi_views.v_bi_exec_kpis WHERE posted_at >= CURRENT_DATE - INTERVAL '30 days' GROUP BY kpi_date, currency",
            True,
            "OK",
        ),
        (
            "executive_viewer",
            "SELECT merchant_code FROM bi_views.v_bi_txn_summary WHERE posted_at >= CURRENT_DATE - INTERVAL '7 days'",
            False,
            "ROLE_VIEW_FORBIDDEN",
        ),
        (
            "finance_analyst",
            "SELECT merchant_code FROM bi_views.v_bi_compliance_risk WHERE posted_at >= CURRENT_DATE - INTERVAL '7 days'",
            False,
            "ROLE_VIEW_FORBIDDEN",
        ),
        (
            "finance_analyst",
            "SELECT merchant_code, net_payout_minor FROM bi_views.v_bi_settlement_batches WHERE posted_at >= CURRENT_DATE - INTERVAL '30 days'",
            True,
            "OK",
        ),
        (
            "compliance_officer",
            "SELECT merchant_code, aml_typology FROM bi_views.v_bi_compliance_risk WHERE posted_at >= CURRENT_DATE - INTERVAL '30 days'",
            True,
            "OK",
        ),
        (
            "compliance_officer",
            "SELECT batch_id FROM bi_views.v_bi_settlement_batches WHERE posted_at >= CURRENT_DATE - INTERVAL '30 days'",
            False,
            "ROLE_VIEW_FORBIDDEN",
        ),
    ],
)
def test_role_scoped_view_allowlist(
    role: AppRole, sql: str, expected_allowed: bool, expected_code: str
) -> None:
    res = validate_and_normalize_sql(sql, role=role, max_rows=500, require_date_filter=True)
    assert res.allowed is expected_allowed
    assert res.code == expected_code


def test_limit_injection_and_clamping() -> None:
    # No LIMIT provided -> injects LIMIT 500
    no_limit = (
        "SELECT currency, SUM(gpv_minor) AS gpv "
        "FROM bi_views.v_bi_exec_kpis "
        "WHERE posted_at >= CURRENT_DATE - INTERVAL '7 days' GROUP BY currency"
    )
    res1 = validate_and_normalize_sql(no_limit, role="executive_viewer", max_rows=500)
    assert res1.allowed is True
    assert res1.limit_applied == 500
    assert "LIMIT 500" in res1.normalized_sql
    assert len(res1.sha256_hash) == 64

    # Excessive LIMIT -> clamped down to 500
    over_limit = no_limit + " LIMIT 25000"
    res2 = validate_and_normalize_sql(over_limit, role="executive_viewer", max_rows=500)
    assert res2.allowed is True
    assert res2.limit_applied == 500
    assert "LIMIT 500" in res2.normalized_sql
    assert "25000" not in res2.normalized_sql
