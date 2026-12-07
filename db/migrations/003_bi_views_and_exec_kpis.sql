-- Migration 003: Curated BI Views (bi_views.v_bi_*) owned by bi_view_owner,
-- pre-aggregated executive KPI view (bi_views.v_bi_exec_kpis with >= 5 distinct merchants),
-- and strict base-table privilege revocation (zero dependency on CREATE ON SCHEMA public).

-- Ensure dedicated bi_views schema exists and is owned by bi_view_owner
CREATE SCHEMA IF NOT EXISTS bi_views AUTHORIZATION bi_view_owner;
REVOKE ALL ON SCHEMA bi_views FROM PUBLIC, bi_readonly_role, bi_exec_role;
GRANT USAGE ON SCHEMA bi_views TO bi_readonly_role, bi_exec_role;

-- Allow bi_view_owner to read underlying tables in fintech_core (subject to FORCE RLS at query time)
GRANT USAGE ON SCHEMA fintech_core TO bi_view_owner;
GRANT SELECT ON
    fintech_core.currencies,
    fintech_core.mcc_reference,
    fintech_core.sanctions_watchlist,
    fintech_core.fx_rates_daily,
    fintech_core.merchants,
    fintech_core.accounts,
    fintech_core.payment_intents,
    fintech_core.transactions,
    fintech_core.settlement_batches,
    fintech_core.ledger_entries,
    fintech_core.ledger_postings,
    fintech_core.disputes_chargebacks,
    fintech_core.risk_signals
TO bi_view_owner;

SET ROLE bi_view_owner;
SELECT set_config('search_path', 'bi_views, fintech_core, public', true);

-- 1. Transactions & Payment Summary (excludes pan_token_ref and customer_ref_hash)
DROP VIEW IF EXISTS bi_views.v_bi_txn_summary;
CREATE VIEW bi_views.v_bi_txn_summary
WITH (security_invoker = false, security_barrier = true) AS
SELECT
    t.tenant_id,
    t.txn_id,
    t.intent_id,
    t.merchant_id,
    m.merchant_code,
    m.legal_name,
    m.mcc,
    m.merchant_tier,
    m.country_code,
    pi.payment_method,
    pi.card_brand,
    pi.funding_type,
    pi.is_cnp,
    pi.auth_status,
    pi.decline_reason_code,
    pi.three_ds_status,
    t.txn_type,
    t.status,
    t.currency,
    c.minor_unit_exponent,
    t.gross_amount_minor,
    t.interchange_fee_minor,
    t.scheme_fee_minor,
    t.acquirer_markup_minor,
    t.settlement_currency,
    t.fx_rate_applied,
    t.net_settled_minor,
    CASE
        WHEN t.currency = 'USD' THEN 1.0::numeric(18, 8)
        ELSE COALESCE(fx.mid_rate, t.fx_rate_applied)
    END AS usd_mid_rate,
    ROUND(
        (t.gross_amount_minor::numeric / POWER(10::numeric, c.minor_unit_exponent))
        * CASE
            WHEN t.currency = 'USD' THEN 1.0::numeric
            ELSE COALESCE(fx.mid_rate, t.fx_rate_applied)
          END,
        4
    ) AS gross_amount_usd,
    pi.authorized_at,
    t.captured_at,
    t.settled_at,
    t.effective_date,
    COALESCE(t.settled_at, t.captured_at, pi.authorized_at) AS posted_at
FROM fintech_core.transactions t
JOIN fintech_core.payment_intents pi
  ON pi.intent_id = t.intent_id
 AND pi.tenant_id = t.tenant_id
JOIN fintech_core.merchants m
  ON m.merchant_id = t.merchant_id
 AND m.tenant_id = t.tenant_id
JOIN fintech_core.currencies c
  ON c.currency_code = t.currency
LEFT JOIN LATERAL (
    SELECT f.mid_rate
    FROM fintech_core.fx_rates_daily f
    WHERE f.base_currency = t.currency
      AND f.quote_currency = 'USD'
      AND f.rate_date <= t.effective_date
    ORDER BY f.rate_date DESC
    LIMIT 1
) fx ON true;

-- 2. Double-Entry Ledger Postings (strictly excludes pan_token_ref)
DROP VIEW IF EXISTS bi_views.v_bi_ledger_postings;
CREATE VIEW bi_views.v_bi_ledger_postings
WITH (security_invoker = false, security_barrier = true) AS
SELECT
    p.tenant_id,
    p.posting_id,
    p.entry_id,
    e.entry_type,
    p.account_id,
    a.account_type,
    p.merchant_id,
    m.merchant_code,
    m.legal_name,
    p.currency,
    c.minor_unit_exponent,
    p.direction,
    p.amount_minor,
    (p.direction * p.amount_minor) AS signed_amount_minor,
    p.posted_at
FROM fintech_core.ledger_postings p
JOIN fintech_core.ledger_entries e
  ON e.entry_id = p.entry_id
 AND e.tenant_id = p.tenant_id
JOIN fintech_core.accounts a
  ON a.account_id = p.account_id
 AND a.tenant_id = p.tenant_id
LEFT JOIN fintech_core.merchants m
  ON m.merchant_id = p.merchant_id
 AND m.tenant_id = p.tenant_id
JOIN fintech_core.currencies c
  ON c.currency_code = p.currency;

-- 3. Settlement Batches & Payout Aging
DROP VIEW IF EXISTS bi_views.v_bi_settlement_batches;
CREATE VIEW bi_views.v_bi_settlement_batches
WITH (security_invoker = false, security_barrier = true) AS
SELECT
    sb.tenant_id,
    sb.batch_id,
    sb.merchant_id,
    m.merchant_code,
    m.legal_name,
    m.merchant_tier,
    sb.payout_currency,
    c.minor_unit_exponent,
    sb.gross_minor,
    sb.fees_minor,
    sb.refunds_minor,
    sb.chargebacks_minor,
    sb.reserve_hold_minor,
    sb.net_payout_minor,
    sb.payout_status,
    sb.settlement_date,
    sb.paid_at,
    sb.settlement_date::timestamptz AS posted_at
FROM fintech_core.settlement_batches sb
JOIN fintech_core.merchants m
  ON m.merchant_id = sb.merchant_id
 AND m.tenant_id = sb.tenant_id
JOIN fintech_core.currencies c
  ON c.currency_code = sb.payout_currency;

-- 4. Visa VAMP & Chargeback Disputes
DROP VIEW IF EXISTS bi_views.v_bi_vamp_disputes;
CREATE VIEW bi_views.v_bi_vamp_disputes
WITH (security_invoker = false, security_barrier = true) AS
SELECT
    d.tenant_id,
    d.dispute_id,
    d.txn_id,
    d.merchant_id,
    m.merchant_code,
    m.legal_name,
    m.mcc,
    m.merchant_tier,
    pi.card_brand,
    pi.is_cnp,
    d.record_type,
    d.reason_code,
    d.disputed_amount_minor,
    d.currency,
    c.minor_unit_exponent,
    d.status,
    d.ce3_eligible,
    d.opened_at,
    d.resolved_at,
    d.opened_at AS posted_at
FROM fintech_core.disputes_chargebacks d
JOIN fintech_core.transactions t
  ON t.txn_id = d.txn_id
 AND t.tenant_id = d.tenant_id
JOIN fintech_core.payment_intents pi
  ON pi.intent_id = t.intent_id
 AND pi.tenant_id = t.tenant_id
JOIN fintech_core.merchants m
  ON m.merchant_id = d.merchant_id
 AND m.tenant_id = d.tenant_id
JOIN fintech_core.currencies c
  ON c.currency_code = d.currency;

-- 5. Compliance, Fraud Velocity & AML Typology Signals
DROP VIEW IF EXISTS bi_views.v_bi_compliance_risk;
CREATE VIEW bi_views.v_bi_compliance_risk
WITH (security_invoker = false, security_barrier = true) AS
SELECT
    rs.tenant_id,
    rs.signal_id,
    rs.intent_id,
    t.txn_id,
    pi.merchant_id,
    m.merchant_code,
    m.legal_name,
    m.mcc,
    mcc.category_group AS mcc_category_group,
    mcc.is_high_risk AS mcc_is_high_risk,
    rs.risk_score,
    rs.device_type,
    rs.ip_country,
    rs.card_bin_country,
    rs.velocity_1h_count,
    rs.aml_alert_flag,
    rs.aml_typology,
    rs.sanctions_match_flag,
    pi.auth_amount_minor,
    pi.currency,
    pi.authorized_at,
    rs.created_at AS posted_at
FROM fintech_core.risk_signals rs
JOIN fintech_core.payment_intents pi
  ON pi.intent_id = rs.intent_id
 AND pi.tenant_id = rs.tenant_id
LEFT JOIN fintech_core.transactions t
  ON t.intent_id = pi.intent_id
 AND t.tenant_id = pi.tenant_id
JOIN fintech_core.merchants m
  ON m.merchant_id = pi.merchant_id
 AND m.tenant_id = pi.tenant_id
LEFT JOIN fintech_core.mcc_reference mcc
  ON mcc.mcc = m.mcc;

-- 6. Pre-Aggregated Executive KPI View (k-anonymity >= 5 distinct merchants per bucket)
DROP VIEW IF EXISTS bi_views.v_bi_exec_kpis;
CREATE VIEW bi_views.v_bi_exec_kpis
WITH (security_invoker = false, security_barrier = true) AS
SELECT
    t.tenant_id,
    t.effective_date AS kpi_date,
    t.effective_date::timestamptz AS posted_at,
    t.currency,
    m.merchant_tier,
    COUNT(DISTINCT t.merchant_id) AS distinct_merchants,
    COUNT(*) FILTER (WHERE t.txn_type IN ('capture', 'sale') AND t.status IN ('captured', 'settled')) AS settled_txn_count,
    COALESCE(SUM(t.gross_amount_minor) FILTER (WHERE t.txn_type IN ('capture', 'sale') AND t.status IN ('captured', 'settled')), 0) AS gpv_minor,
    COALESCE(SUM(t.acquirer_markup_minor) FILTER (WHERE t.txn_type IN ('capture', 'sale') AND t.status IN ('captured', 'settled')), 0) AS net_revenue_minor,
    COALESCE(SUM(t.gross_amount_minor) FILTER (WHERE t.txn_type = 'refund'), 0) AS refund_minor,
    COUNT(DISTINCT pi.intent_id) FILTER (WHERE pi.auth_status = 'approved') AS approved_auth_count,
    COUNT(DISTINCT pi.intent_id) AS total_auth_count
FROM fintech_core.transactions t
JOIN fintech_core.payment_intents pi
  ON pi.intent_id = t.intent_id
 AND pi.tenant_id = t.tenant_id
JOIN fintech_core.merchants m
  ON m.merchant_id = t.merchant_id
 AND m.tenant_id = t.tenant_id
GROUP BY
    t.tenant_id,
    t.effective_date,
    t.currency,
    m.merchant_tier
HAVING COUNT(DISTINCT t.merchant_id) >= 5;

RESET ROLE;

-- Revoke all direct base-table privileges from PUBLIC and BI roles
REVOKE ALL ON
    fintech_core.currencies,
    fintech_core.mcc_reference,
    fintech_core.sanctions_watchlist,
    fintech_core.fx_rates_daily,
    fintech_core.merchants,
    fintech_core.accounts,
    fintech_core.payment_intents,
    fintech_core.transactions,
    fintech_core.settlement_batches,
    fintech_core.ledger_entries,
    fintech_core.ledger_postings,
    fintech_core.disputes_chargebacks,
    fintech_core.risk_signals,
    fintech_core.ingestion_runs,
    fintech_core.bi_query_audit_log
FROM PUBLIC, bi_readonly_role, bi_exec_role;

-- Reset view grants, then assign least-privilege SELECT per role
REVOKE ALL ON
    bi_views.v_bi_txn_summary,
    bi_views.v_bi_ledger_postings,
    bi_views.v_bi_settlement_batches,
    bi_views.v_bi_vamp_disputes,
    bi_views.v_bi_compliance_risk,
    bi_views.v_bi_exec_kpis
FROM PUBLIC, bi_readonly_role, bi_exec_role;

GRANT SELECT ON
    bi_views.v_bi_txn_summary,
    bi_views.v_bi_ledger_postings,
    bi_views.v_bi_settlement_batches,
    bi_views.v_bi_vamp_disputes,
    bi_views.v_bi_compliance_risk
TO bi_readonly_role;

GRANT SELECT ON bi_views.v_bi_exec_kpis TO bi_exec_role;
