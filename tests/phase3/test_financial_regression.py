"""Offline financial regressions. The operator supplies independent reference values only."""

from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from uuid import uuid4

import pytest

from app.agent.formatter import build_inline_vega_lite_spec, compute_deterministic_metrics
from app.agent.golden_seed import GOLDEN_EXAMPLES
from app.agent.llm_router import SqlGenerationDecision
from app.agent.overview import build_overview_payload
from app.agent.settlements import resolve_settlements
from app.auth.rbac import VALID_ROLES, get_role_capability
from app.db.connection import connect_direct, connect_runtime
from app.db.migrate import apply_migrations
from app.db.query import execute_readonly_sql
from app.ingestion.verified_importer import run_reference_ingestion, seed_rich_bi_timeseries
from app.security.pglast_gate import validate_and_normalize_sql


def plan(role, question, context=None):
    proposed = SqlGenerationDecision(
        status="sql", sql="SELECT 1", clarification_question="", clarification_chips=(),
        reason="", target_view="", metric_focus="", date_window_label="",
        preferred_chart_type="auto", provider="mock", model="mock",
    )
    return resolve_settlements(proposed, question, context or {}, role, 500)


@pytest.mark.parametrize("role", VALID_ROLES)
@pytest.mark.parametrize("period", [
    "last fiscal year", "this financial quarter", "2025-02-29 to 2025-03-01",
    "2025-02-20 through 2025-02-19", "last 0 days",
])
def test_ambiguous_or_invalid_calendar(role, period):
    result = plan(role, f"Show settled USD payment volume for {period}")
    assert result.status == "clarify" and not result.sql


@pytest.mark.parametrize("role", VALID_ROLES)
def test_calendar_follow_up(role):
    first = plan(role, "Settled USD volume last quarter")
    context = {"metric": first.metric_focus, "sources": [first.target_view], "currency": first.currency}
    daily = plan(role, "What about daily totals from 2024-02-28 through 2024-03-01?", context)
    assert daily.preferred_chart_type == "line" and daily.currency == "USD"
    assert "BETWEEN DATE '2024-02-28' AND DATE '2024-03-01'" in daily.sql
    assert plan(role, "What about last month by merchant?", context).sql == "SELECT 1"


@pytest.mark.parametrize("role", VALID_ROLES)
def test_ranking_requires_currency_and_respects_rows(role):
    assert plan(role, "Top 3 merchant tiers by settled volume last week").status == "clarify"
    assert plan(role, "Top 3 merchant tiers by settled USD and EUR volume last month").status == "clarify"
    assert plan(role, "Top 501 merchant tiers by settled USD volume last year").status == "clarify"


def test_unknown_values_are_not_zero_and_distinct_counts_are_not_additive():
    cols = ["effective_date", "currency", "gpv_minor", "previous_gpv_minor", "distinct_merchants", "fees_usd"]
    rows = [("2024-02-28", "USD", None, None, 6, None), ("2024-02-29", "USD", 0, None, 6, None)]
    m = compute_deterministic_metrics(cols, rows)
    assert m.currency_totals == {"USD": {"gpv_minor": "0", "gpv_major": "0.00"}}
    assert not m.metrics_payload["count_totals"] and not m.metrics_payload["usd_totals"]
    spec = build_inline_vega_lite_spec(cols, rows, title="Daily GPV")
    assert [r["gpv_minor"] for r in spec["data"]["values"]] == [None, 0]
    assert not compute_deterministic_metrics(cols, []).currency_totals


def execute(conn, tenant, role, sql):
    gate = validate_and_normalize_sql(sql, role=role)
    assert gate.allowed, (gate.code, gate.block_reason)
    cols, rows, _ = execute_readonly_sql(
        conn, normalized_sql=gate.normalized_sql, db_role=get_role_capability(role).db_role,
        tenant_id=tenant, statement_timeout_ms=8000,
    )
    return [dict(zip(cols, row, strict=True)) for row in rows]


@pytest.mark.db
@pytest.mark.runtime
@pytest.mark.parametrize("role", VALID_ROLES)
def test_financial_reporting(role):
    tenant = uuid4()
    with connect_direct() as db:
        apply_migrations(db)
        run_reference_ingestion(db, offline=True)
        today = db.execute("SELECT CURRENT_DATE").fetchone()[0]
        seed_rich_bi_timeseries(db, tenant_id=tenant, as_of_date=today)
        # Two transaction rows share one intent and one alert. Never count the signal twice.
        db.execute("""INSERT INTO fintech_core.transactions
            (txn_id, tenant_id, intent_id, merchant_id, txn_type, gross_amount_minor, currency,
             settlement_currency, net_settled_minor, status, captured_at, effective_date)
            SELECT %s, t.tenant_id, t.intent_id, t.merchant_id, 'reversal', 100, t.currency,
                   t.currency, 0, 'pending', t.captured_at, t.effective_date
            FROM fintech_core.transactions t JOIN fintech_core.risk_signals s USING (tenant_id, intent_id)
            WHERE t.tenant_id=%s AND s.aml_alert_flag AND t.effective_date < CURRENT_DATE LIMIT 1""",
                   (uuid4(), tenant))
        # Nonzero deductions and a refund that must never inflate GPV.
        db.execute("""UPDATE fintech_core.settlement_batches SET refunds_minor=123,
                      chargebacks_minor=45, net_payout_minor=net_payout_minor-168 WHERE tenant_id=%s""", (tenant,))
        db.execute("""UPDATE fintech_core.transactions SET txn_type='refund' WHERE txn_id=(
                      SELECT txn_id FROM fintech_core.transactions WHERE tenant_id=%s AND currency='USD'
                      AND effective_date=CURRENT_DATE ORDER BY gross_amount_minor DESC LIMIT 1)""", (tenant,))
        reference = db.execute("""SELECT effective_date, gross_amount_minor, acquirer_markup_minor, txn_type
            FROM fintech_core.transactions WHERE tenant_id=%s AND currency='USD' AND status='settled'""", (tenant,)).fetchall()
        risk = db.execute("""SELECT COUNT(*) FROM fintech_core.risk_signals
            WHERE tenant_id=%s AND aml_alert_flag AND created_at >= CURRENT_DATE - 29
            AND created_at < CURRENT_DATE + 1""", (tenant,)).fetchone()[0]
        ranking = db.execute("""SELECT m.merchant_code, SUM(t.gross_amount_minor)
            FROM fintech_core.transactions t JOIN fintech_core.merchants m USING (tenant_id, merchant_id)
            WHERE t.tenant_id=%s AND t.currency='USD' AND t.status='settled' AND t.txn_type='sale'
            GROUP BY m.merchant_code ORDER BY 2 DESC, 1 LIMIT 3""", (tenant,)).fetchall()
        auth = db.execute("""SELECT count(*), count(*) FILTER (WHERE p.auth_status='approved')
            FROM fintech_core.payment_intents p WHERE p.tenant_id=%s AND EXISTS (
            SELECT 1 FROM fintech_core.transactions t WHERE t.intent_id=p.intent_id
            AND COALESCE(t.settled_at, t.captured_at, p.authorized_at) >= CURRENT_DATE - 29
            AND COALESCE(t.settled_at, t.captured_at, p.authorized_at) < CURRENT_DATE + 1)""", (tenant,)).fetchone()
        db.commit()

    def total(start, end):
        return sum(amount for day, amount, _, kind in reference if start <= day <= end and kind in ("capture", "sale"))

    with connect_runtime() as conn:
        overview = build_overview_payload(conn, role=role, tenant_id=tenant, statement_timeout_ms=8000)
        rows = overview["rows"]
        usd = [r for r in rows if r["currency"] == "USD"]
        assert len({r["kpi_date"] for r in usd}) == 30
        assert sum(int(r["gpv_minor"]) for r in usd) == total(today - timedelta(days=29), today)
        assert len(overview["vega_lite_spec"]["data"]["values"]) == len(rows)
        currencies = {"USD"} if role == "executive_viewer" else {"USD", "EUR", "GBP", "JPY"}
        assert {r["currency"] for r in rows} == currencies
        assert all(sum(int(r["gpv_minor"]) for r in rows if r["currency"] == code)
                   == int(overview["currency_totals"][code]["gpv_minor"]) for code in currencies)
        ranked = plan(role, "Show top 3 merchants by settled USD volume last 30 days")
        if role == "executive_viewer":
            assert ranked.status == "out_of_scope" and not ranked.sql
            tiers = plan(role, "Show top 3 merchant tiers by settled USD volume last 30 days")
            groups = execute(conn, tenant, role, tiers.sql)
            assert len(groups) == 3 and sum(r["gpv_minor"] for r in groups) == total(date.min, today)
        else:
            groups = execute(conn, tenant, role, ranked.sql)
            assert [(r["merchant_code"], r["gpv_minor"]) for r in groups] == ranking

        for example in GOLDEN_EXAMPLES:
            allowed = example.target_view in get_role_capability(role).allowed_views
            if not allowed:
                assert role not in example.allowed_roles
                assert not validate_and_normalize_sql(example.sql_template, role=role).allowed
                continue
            if role not in example.allowed_roles:
                continue
            data = execute(conn, tenant, role, example.sql_template)
            if example.slug == "settlement-net-payout-summary":
                assert data and all(r["refunds_minor"] == 123 and r["chargebacks_minor"] == 45 for r in data)
                for r in data:
                    assert r["net_payout_minor"] == r["gross_minor"] - sum(
                        r[k] for k in ("fees_minor", "refunds_minor", "chargebacks_minor", "reserve_hold_minor"))
            elif example.slug == "ledger-balance-by-account-type":
                assert data
                for currency in currencies:
                    balances = [r["net_balance_minor"] for r in data if r["currency"] == currency]
                    assert balances and sum(balances) == 0
            elif example.slug == "exec-daily-kpis-rollup":
                assert all(r["distinct_merchants"] >= 5 and r["currency"] == "USD" for r in data)
                assert sum(r["refund_minor"] for r in data) == sum(x[1] for x in reference if x[3] == "refund") > 0
                assert sum(r["net_revenue_minor"] for r in data) == sum(x[2] for x in reference if x[3] == "sale")
            elif example.slug == "auth-approval-rate-by-brand":
                assert data
                assert (sum(r["total_auths"] for r in data), sum(r["approved_auths"] for r in data)) == auth
                for r in data:
                    expected = Decimal(100 * r["approved_auths"]) / r["total_auths"]
                    assert r["approval_rate_pct"] == expected.quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
            elif example.slug == "aml-high-risk-alerts":
                assert risk > 0 and sum(r["aml_alert_count"] for r in data) == risk

        day = timedelta(days=1)
        starts = dict(week=today - day * today.weekday(), month=today.replace(day=1),
                      quarter=date(today.year, 1 + (today.month - 1) // 3 * 3, 1), year=date(today.year, 1, 1))
        for unit, start in starts.items():
            for period, lo, hi in [(f"this {unit}", start, today), (f"last {unit}", date.min, start - day)]:
                # Only 30 days of data exist. A previous week/month needs its own lower bound.
                if lo == date.min:
                    if unit == "week":
                        lo = start - 7 * day
                    elif unit == "month":
                        lo = hi.replace(day=1)
                    elif unit == "quarter":
                        lo = hi.replace(month=hi.month - 2, day=1)
                    else:
                        lo = date(hi.year, 1, 1)
                result = execute(conn, tenant, role, plan(role, f"Settled USD volume {period}").sql)
                assert [r["gpv_minor"] for r in result] == ([total(lo, hi)] if total(lo, hi) else [])

        for n in (7, 30):
            query = plan(role, f"Compare settled USD volume last {n} days vs previous period")
            row, = execute(conn, tenant, role, query.sql)
            current = total(today - (n - 1) * day, today)
            previous = total(today - (2*n - 1) * day, today - n * day)
            assert row["gpv_minor"] == current and row["previous_gpv_minor"] == (previous or None)
            expected = Decimal(100 * (current - previous)) / previous if previous else None
            assert row["growth_pct"] == (expected.quantize(Decimal(".01"), rounding=ROUND_HALF_UP) if previous else None)
            metrics = compute_deterministic_metrics(list(row), [tuple(row.values())])
            assert ("Growth: Unavailable" if previous == 0 else f"Growth: {row['growth_pct']}%") in metrics.fallback_summary
        custom = plan(role, f"Settled USD payment volume from {today - 4 * day} through {today - day}")
        assert execute(conn, tenant, role, custom.sql)[0]["gpv_minor"] == total(today - 4 * day, today - day)
        # Move yesterday's sales out of settled volume without deleting the cohort.
        # The aggregate view has a literal zero, the filtered detail view has no qualifying rows.
        with connect_direct() as db:
            db.execute("""UPDATE fintech_core.transactions SET status='captured'
                WHERE tenant_id=%s AND effective_date=CURRENT_DATE - 1""", (tenant,))
        comparison = plan(role, "Compare settled USD volume today vs previous period")
        result, = execute(conn, tenant, role, comparison.sql)
        assert result["previous_gpv_minor"] == (0 if role == "executive_viewer" else None)
        assert result["growth_pct"] is None
