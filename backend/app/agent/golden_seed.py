"""Seed & tsvector-retrieve curated Golden Fintech SQL examples in agent_core."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from app.auth.rbac import AppRole, get_role_capability
from app.db.connection import actor_transaction

_NAMESPACE = uuid.UUID("77777777-7777-4777-8777-777777777777")


@dataclass(frozen=True)
class GoldenSqlExample:
    slug: str
    title: str
    question_pattern: str
    target_view: str
    allowed_roles: tuple[str, ...]
    sql_template: str
    tags_text: str


GOLDEN_EXAMPLES: tuple[GoldenSqlExample, ...] = (
    GoldenSqlExample(
        slug="gpv-by-currency-30d",
        title="Settled Gross Payment Volume (GPV) by currency over last 30 days",
        question_pattern="total settled payment volume GPV revenue breakdown by currency last 30 days",
        target_view="bi_views.v_bi_txn_summary",
        allowed_roles=("admin", "finance_analyst"),
        sql_template=(
            "SELECT currency, COUNT(*) AS settled_txns, "
            "SUM(gross_amount_minor) AS gpv_minor, MAX(minor_unit_exponent) AS minor_unit_exponent, "
            "ROUND(SUM(gross_amount_usd), 2) AS gpv_usd "
            "FROM bi_views.v_bi_txn_summary "
            "WHERE status = 'settled' AND txn_type IN ('capture', 'sale') "
            "AND effective_date BETWEEN CURRENT_DATE - 29 AND CURRENT_DATE "
            "GROUP BY currency ORDER BY gpv_usd DESC NULLS LAST LIMIT 50"
        ),
        tags_text="gpv volume revenue currency settled transactions",
    ),
    GoldenSqlExample(
        slug="auth-approval-rate-by-brand",
        title="Authorization approval rate by card brand and payment method",
        question_pattern="authorization approval decline rate by card brand visa mastercard payment method",
        target_view="bi_views.v_bi_txn_summary",
        allowed_roles=("admin", "finance_analyst", "compliance_officer"),
        sql_template=(
            "SELECT payment_method, COALESCE(card_brand, 'non_card') AS card_brand, "
            "COUNT(DISTINCT intent_id) AS total_auths, "
            "COUNT(DISTINCT intent_id) FILTER (WHERE auth_status = 'approved') AS approved_auths, "
            "ROUND(100.0 * COUNT(DISTINCT intent_id) FILTER (WHERE auth_status = 'approved') / NULLIF(COUNT(DISTINCT intent_id), 0), 2) AS approval_rate_pct "
            "FROM bi_views.v_bi_txn_summary "
            "WHERE posted_at >= CURRENT_DATE - 29 AND posted_at < CURRENT_DATE + 1 "
            "GROUP BY payment_method, COALESCE(card_brand, 'non_card') "
            "ORDER BY total_auths DESC LIMIT 50"
        ),
        tags_text="approval rate decline visa mastercard card brand auth",
    ),
    GoldenSqlExample(
        slug="settlement-net-payout-summary",
        title="Merchant net settlement payouts, fees, reserves, and chargebacks",
        question_pattern="settlement batch payouts fees refunds chargebacks reserve hold by merchant",
        target_view="bi_views.v_bi_settlement_batches",
        allowed_roles=("admin", "finance_analyst"),
        sql_template=(
            "SELECT merchant_code, legal_name, payout_currency, MAX(minor_unit_exponent) AS minor_unit_exponent, "
            "SUM(gross_minor) AS gross_minor, SUM(fees_minor) AS fees_minor, "
            "SUM(refunds_minor) AS refunds_minor, SUM(chargebacks_minor) AS chargebacks_minor, "
            "SUM(reserve_hold_minor) AS reserve_hold_minor, SUM(net_payout_minor) AS net_payout_minor "
            "FROM bi_views.v_bi_settlement_batches "
            "WHERE settlement_date BETWEEN CURRENT_DATE - 29 AND CURRENT_DATE "
            "GROUP BY merchant_code, legal_name, payout_currency "
            "ORDER BY net_payout_minor DESC LIMIT 25"
        ),
        tags_text="settlement payout fees reserve merchant batch",
    ),
    GoldenSqlExample(
        slug="vamp-dispute-ce3-exposure",
        title="Visa VAMP dispute and fraud exposure with CE3 eligibility",
        question_pattern="visa vamp disputes chargeback fraud tc40 tc15 reason code ce3 eligible merchants",
        target_view="bi_views.v_bi_vamp_disputes",
        allowed_roles=("admin", "compliance_officer"),
        sql_template=(
            "SELECT merchant_code, legal_name, record_type, reason_code, ce3_eligible, "
            "currency, MAX(minor_unit_exponent) AS minor_unit_exponent, "
            "COUNT(*) AS dispute_count, SUM(disputed_amount_minor) AS disputed_minor "
            "FROM bi_views.v_bi_vamp_disputes "
            "WHERE posted_at >= CURRENT_DATE - 89 AND posted_at < CURRENT_DATE + 1 "
            "GROUP BY merchant_code, legal_name, record_type, reason_code, ce3_eligible, currency "
            "ORDER BY dispute_count DESC LIMIT 50"
        ),
        tags_text="vamp dispute chargeback fraud ce3 reason code compliance",
    ),
    GoldenSqlExample(
        slug="aml-high-risk-alerts",
        title="AML alerts, sanctions hits, and cross-border IP/BIN mismatches",
        question_pattern="aml alert sanctions match high risk mcc cross border ip bin country mismatch velocity",
        target_view="bi_views.v_bi_compliance_risk",
        allowed_roles=("admin", "compliance_officer"),
        sql_template=(
            "SELECT merchant_code, legal_name, mcc_category_group, aml_typology, "
            "COUNT(DISTINCT signal_id) AS signal_count, MAX(risk_score) AS peak_risk_score, "
            "COUNT(DISTINCT signal_id) FILTER (WHERE aml_alert_flag) AS aml_alert_count, "
            "COUNT(DISTINCT signal_id) FILTER (WHERE sanctions_match_flag) AS sanctions_hits "
            "FROM bi_views.v_bi_compliance_risk "
            "WHERE (aml_alert_flag = true OR sanctions_match_flag = true OR mcc_is_high_risk = true) "
            "AND posted_at >= CURRENT_DATE - 29 AND posted_at < CURRENT_DATE + 1 "
            "GROUP BY merchant_code, legal_name, mcc_category_group, aml_typology "
            "ORDER BY peak_risk_score DESC, signal_count DESC LIMIT 50"
        ),
        tags_text="aml sanctions compliance risk mcc velocity typology",
    ),
    GoldenSqlExample(
        slug="exec-daily-kpis-rollup",
        title="Executive k-anonymous daily KPI summary by currency and tier",
        question_pattern="executive daily kpi gpv net revenue refunds approval rate by merchant tier currency",
        target_view="bi_views.v_bi_exec_kpis",
        allowed_roles=("admin", "executive_viewer"),
        sql_template=(
            "SELECT kpi_date, currency, merchant_tier, "
            "MAX(distinct_merchants) AS distinct_merchants, MAX(minor_unit_exponent) AS minor_unit_exponent, "
            "SUM(settled_txn_count) AS settled_txn_count, "
            "SUM(gpv_minor) AS gpv_minor, SUM(net_revenue_minor) AS net_revenue_minor, "
            "SUM(refund_minor) AS refund_minor, "
            "ROUND(100.0 * SUM(approved_auth_count) / NULLIF(SUM(total_auth_count), 0), 2) AS approval_rate_pct "
            "FROM bi_views.v_bi_exec_kpis "
            "WHERE kpi_date BETWEEN CURRENT_DATE - 29 AND CURRENT_DATE "
            "GROUP BY kpi_date, currency, merchant_tier "
            "ORDER BY kpi_date DESC, gpv_minor DESC LIMIT 100"
        ),
        tags_text="executive kpi daily gpv net revenue tier currency approval",
    ),
    GoldenSqlExample(
        slug="daily-gpv-approval-trend-30d",
        title="Daily settled payment volume and approval rate trend over 30 days",
        question_pattern="daily trendline volume gpv approval rate over time last 30 days",
        target_view="bi_views.v_bi_txn_summary",
        allowed_roles=("admin", "finance_analyst", "compliance_officer"),
        sql_template=(
            "SELECT effective_date AS kpi_date, currency, MAX(minor_unit_exponent) AS minor_unit_exponent, "
            "COUNT(*) FILTER (WHERE status = 'settled' AND txn_type IN ('capture', 'sale')) AS settled_txns, "
            "SUM(gross_amount_minor) FILTER (WHERE status = 'settled' AND txn_type IN ('capture', 'sale')) AS gpv_minor, "
            "ROUND(SUM(gross_amount_usd) FILTER (WHERE status = 'settled' AND txn_type IN ('capture', 'sale')), 2) AS gross_amount_usd, "
            "ROUND(100.0 * COUNT(DISTINCT intent_id) FILTER (WHERE auth_status = 'approved') / NULLIF(COUNT(DISTINCT intent_id), 0), 2) AS approval_rate_pct "
            "FROM bi_views.v_bi_txn_summary "
            "WHERE effective_date BETWEEN CURRENT_DATE - 29 AND CURRENT_DATE "
            "GROUP BY effective_date, currency ORDER BY effective_date ASC LIMIT 120"
        ),
        tags_text="daily trend time series chart gpv approval rate 30 days",
    ),
    GoldenSqlExample(
        slug="decline-reasons-and-3ds",
        title="Authorization decline reasons and 3DS authentication breakdown",
        question_pattern="decline reason code 3ds challenge failed authorization breakdown",
        target_view="bi_views.v_bi_txn_summary",
        allowed_roles=("admin", "finance_analyst", "compliance_officer"),
        sql_template=(
            "SELECT COALESCE(decline_reason_code, 'approved') AS outcome, three_ds_status, card_brand, "
            "COUNT(*) AS txn_count, ROUND(SUM(gross_amount_usd), 2) AS volume_usd "
            "FROM bi_views.v_bi_txn_summary "
            "WHERE posted_at >= CURRENT_DATE - 29 AND posted_at < CURRENT_DATE + 1 "
            "GROUP BY COALESCE(decline_reason_code, 'approved'), three_ds_status, card_brand "
            "ORDER BY txn_count DESC LIMIT 50"
        ),
        tags_text="decline reason 3ds authentication card brand authorization",
    ),
    GoldenSqlExample(
        slug="ledger-balance-by-account-type",
        title="Double-entry ledger balances by account type and currency",
        question_pattern="double entry ledger balance signed amount by account type merchant payable fee revenue",
        target_view="bi_views.v_bi_ledger_postings",
        allowed_roles=("admin", "finance_analyst"),
        sql_template=(
            "SELECT account_type, currency, MAX(minor_unit_exponent) AS minor_unit_exponent, "
            "COUNT(*) AS posting_count, SUM(signed_amount_minor) AS net_balance_minor "
            "FROM bi_views.v_bi_ledger_postings "
            "WHERE posted_at >= CURRENT_DATE - 29 AND posted_at < CURRENT_DATE + 1 "
            "GROUP BY account_type, currency ORDER BY account_type ASC, currency ASC LIMIT 50"
        ),
        tags_text="ledger balance double entry account type payable revenue clearing",
    ),
    GoldenSqlExample(
        slug="cross-border-ip-bin-mismatch",
        title="Cross-border IP vs card BIN country mismatches and high-velocity risk signals",
        question_pattern="cross border ip bin country mismatch velocity risk score fraud alerts",
        target_view="bi_views.v_bi_compliance_risk",
        allowed_roles=("admin", "compliance_officer"),
        sql_template=(
            "SELECT merchant_code, legal_name, ip_country, card_bin_country, "
            "COUNT(DISTINCT signal_id) AS signal_count, MAX(velocity_1h_count) AS peak_velocity_1h, "
            "MAX(risk_score) AS max_risk_score "
            "FROM bi_views.v_bi_compliance_risk "
            "WHERE posted_at >= CURRENT_DATE - 29 AND posted_at < CURRENT_DATE + 1 "
            "AND (ip_country <> card_bin_country OR velocity_1h_count >= 5) "
            "GROUP BY merchant_code, legal_name, ip_country, card_bin_country "
            "ORDER BY max_risk_score DESC, signal_count DESC LIMIT 50"
        ),
        tags_text="cross border ip bin country mismatch velocity risk",
    ),
)


def seed_golden_examples(conn: Any, *, tenant_id: uuid.UUID) -> int:
    """Idempotently upsert GOLDEN_EXAMPLES into agent_core.golden_sql_examples."""
    rows = [
        (
            uuid.uuid5(_NAMESPACE, f"{tenant_id}:{ex.slug}"),
            tenant_id,
            ex.slug,
            ex.title,
            ex.question_pattern,
            ex.target_view,
            list(ex.allowed_roles),
            ex.sql_template,
            ex.tags_text,
        )
        for ex in GOLDEN_EXAMPLES
    ]
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO agent_core.golden_sql_examples (
                example_id, tenant_id, slug, title, question_pattern, target_view,
                allowed_roles, sql_template, tags_text, is_builtin
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s::text[], %s, %s, true)
            ON CONFLICT (tenant_id, slug) DO UPDATE SET
                title = EXCLUDED.title,
                question_pattern = EXCLUDED.question_pattern,
                target_view = EXCLUDED.target_view,
                allowed_roles = EXCLUDED.allowed_roles,
                sql_template = EXCLUDED.sql_template,
                tags_text = EXCLUDED.tags_text
            WHERE agent_core.golden_sql_examples.is_builtin
            """,
            rows,
        )
    return len(rows)


def retrieve_golden_examples(
    conn: Any | None,
    *,
    question: str,
    role: AppRole,
    limit: int = 3,
    tenant_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
) -> list[GoldenSqlExample]:
    """Retrieve top role-authorized Golden SQL examples via PG tsvector (or in-memory fallback)."""
    allowed_views = set(get_role_capability(role).allowed_views)
    if conn is not None and tenant_id is not None and user_id is not None:
        with actor_transaction(conn, tenant_id, user_id, role):
            rows = conn.execute(
                """
                SELECT slug, title, question_pattern, target_view, allowed_roles, sql_template, tags_text, is_builtin
                FROM agent_core.golden_sql_examples
                WHERE %s = ANY(allowed_roles)
                  AND target_view = ANY(%s::text[])
                  AND (
                      websearch_to_tsquery('english', %s) @@ search_tsv
                      OR %s = ''
                  )
                ORDER BY ts_rank(search_tsv, websearch_to_tsquery('english', %s)) DESC, slug ASC
                LIMIT %s
                """,
                (role, list(allowed_views), question, question.strip(), question, limit),
            ).fetchall()
        if rows:
            # Existing tenants may still have an earlier revision of a built-in example.
            builtin_sql = {example.slug: example.sql_template for example in GOLDEN_EXAMPLES}
            return [
                GoldenSqlExample(
                    slug=r[0],
                    title=r[1],
                    question_pattern=r[2],
                    target_view=r[3],
                    allowed_roles=tuple(r[4]),
                    sql_template=builtin_sql.get(r[0], r[5]) if r[7] else r[5],
                    tags_text=r[6],
                )
                for r in rows
            ]

    # Deterministic keyword fallback when DB table isn't seeded or query has sparse stopwords
    tokens = {tok.lower().strip(".,?!") for tok in question.split() if len(tok) > 2}
    tokens -= {"the", "for", "and", "show", "with", "last", "days", "from", "what", "this"}
    scored: list[tuple[int, GoldenSqlExample]] = []
    for ex in GOLDEN_EXAMPLES:
        if role not in ex.allowed_roles or ex.target_view not in allowed_views:
            continue
        hay = f"{ex.title} {ex.question_pattern} {ex.tags_text}".lower()
        score = len(tokens.intersection(hay.split()))
        if score:
            scored.append((score, ex))
    scored.sort(key=lambda item: (-item[0], item[1].slug))
    return [item[1] for item in scored[:limit]]
