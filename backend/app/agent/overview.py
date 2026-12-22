"""Shared Zero-LLM-Math 30-day BI overview builder for workspace & admin inspection."""

from __future__ import annotations

import uuid
from typing import Any

from app.agent.formatter import build_inline_vega_lite_spec, compute_deterministic_metrics
from app.auth.rbac import AppRole, get_role_capability
from app.db.query import execute_readonly_sql


def build_overview_payload(
    conn: Any,
    *,
    role: AppRole,
    tenant_id: uuid.UUID,
    statement_timeout_ms: int,
) -> dict[str, Any]:
    """Compute role-scoped 30-day KPI cards, preview rows, Vega-Lite spec, and prompts."""
    cap = get_role_capability(role)
    if cap.db_role == "bi_exec_role":
        overview_sql = (
            "SELECT kpi_date, currency, merchant_tier, MAX(minor_unit_exponent) AS minor_unit_exponent, "
            "SUM(settled_txn_count) AS settled_txns, SUM(gpv_minor) AS gpv_minor, "
            "ROUND(100.0 * SUM(approved_auth_count) / NULLIF(SUM(total_auth_count), 0), 2) AS approval_rate_pct "
            "FROM bi_views.v_bi_exec_kpis "
            "WHERE kpi_date BETWEEN CURRENT_DATE - 29 AND CURRENT_DATE "
            "GROUP BY kpi_date, currency, merchant_tier "
            "ORDER BY kpi_date DESC, currency, merchant_tier"
        )
        starter_prompts = [
            "Compare 30-day gross payment volume and net revenue across merchant tiers.",
            "Show daily authorization approval rates over the last 30 days.",
            "Which day had the highest settled payment volume this month?",
        ]
    else:
        overview_sql = (
            "SELECT effective_date AS kpi_date, currency, MAX(minor_unit_exponent) AS minor_unit_exponent, "
            "COUNT(*) FILTER (WHERE txn_type IN ('capture', 'sale') AND status = 'settled') AS settled_txns, "
            "COALESCE(SUM(gross_amount_minor) FILTER (WHERE txn_type IN ('capture', 'sale') AND status = 'settled'), 0) AS gpv_minor, "
            "SUM(gross_amount_usd) FILTER (WHERE txn_type IN ('capture', 'sale') AND status = 'settled') AS gross_amount_usd, "
            "ROUND(100.0 * COUNT(DISTINCT intent_id) FILTER (WHERE auth_status = 'approved') "
            "/ NULLIF(COUNT(DISTINCT intent_id), 0), 2) AS approval_rate_pct "
            "FROM bi_views.v_bi_txn_summary "
            "WHERE effective_date BETWEEN CURRENT_DATE - 29 AND CURRENT_DATE "
            "GROUP BY effective_date, currency "
            "ORDER BY effective_date DESC, currency"
        )
        starter_prompts = [
            "Compare settled USD, EUR, and GBP payment volume over the last 30 days.",
            "Break down authorization approval rates by card brand and payment method.",
        ]
        if "bi_views.v_bi_vamp_disputes" in cap.allowed_views:
            starter_prompts.append("Summarize Visa VAMP dispute exposure and CE3 eligibility by reason code.")
        if "bi_views.v_bi_compliance_risk" in cap.allowed_views:
            starter_prompts.append(
                "List merchants with active AML alerts, high-risk MCCs, or sanctions signals."
            )

    cols, raw_rows, exec_ms = execute_readonly_sql(
        conn,
        normalized_sql=overview_sql,
        db_role=cap.db_role,
        tenant_id=tenant_id,
        statement_timeout_ms=statement_timeout_ms,
    )
    # The query already groups by day, currency and (for executives) tier.
    # Client-side filters must see the same buckets that contributed to the cards.
    math_res = compute_deterministic_metrics(cols, raw_rows, preview_limit=len(raw_rows))
    chart_rows = sorted(raw_rows, key=lambda row: row[0])
    distinct_dates = len({row[0] for row in chart_rows})
    vega_spec = build_inline_vega_lite_spec(
        cols,
        chart_rows,
        title="30-Day Payment Volume Overview",
        preferred_chart_type="line" if distinct_dates > 1 else "bar",
        preview_limit=len(chart_rows),
    )
    return {
        "kpi_cards": math_res.kpi_cards,
        "currency_totals": math_res.currency_totals,
        "columns": list(math_res.columns),
        "rows": math_res.preview_rows,
        "vega_lite_spec": vega_spec,
        "starter_prompts": starter_prompts,
        "db_execution_ms": round(exec_ms, 2),
    }
