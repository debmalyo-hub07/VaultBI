-- Migration 002: Canonical 10-table Payment Acquiring & Double-Entry Ledger schema,
-- reference tables, audit/ingestion tables, triggers, and FORCE RLS (SELECT + INSERT).
-- All core tables, functions, and triggers live in dedicated schema `fintech_core`.

SELECT set_config('search_path', 'fintech_core, public', true);

-- ============================================================================
-- 1. Operational & Reference Tables (Non-tenant-scoped)
-- ============================================================================

CREATE TABLE IF NOT EXISTS fintech_core.ingestion_runs (
    run_id          UUID PRIMARY KEY,
    source_name     TEXT NOT NULL,
    source_url      TEXT,
    payload_sha256  CHAR(64) NOT NULL CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
    record_count    INTEGER NOT NULL DEFAULT 0 CHECK (record_count >= 0),
    rejected_count  INTEGER NOT NULL DEFAULT 0 CHECK (rejected_count >= 0),
    status          TEXT NOT NULL CHECK (status IN ('started', 'staged', 'validated', 'committed', 'failed')),
    error_summary   TEXT,
    started_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at    TIMESTAMPTZ
);
ALTER TABLE fintech_core.ingestion_runs OWNER TO ledger_owner;
CREATE INDEX IF NOT EXISTS idx_ingestion_runs_source_started
    ON fintech_core.ingestion_runs (source_name, started_at DESC);

CREATE TABLE IF NOT EXISTS fintech_core.currencies (
    currency_code       CHAR(3) PRIMARY KEY CHECK (currency_code ~ '^[A-Z]{3}$'),
    currency_name       TEXT NOT NULL,
    minor_unit_exponent SMALLINT NOT NULL CHECK (minor_unit_exponent BETWEEN 0 AND 4),
    is_active           BOOLEAN NOT NULL DEFAULT true,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE fintech_core.currencies OWNER TO ledger_owner;

CREATE TABLE IF NOT EXISTS fintech_core.mcc_reference (
    mcc            CHAR(4) PRIMARY KEY CHECK (mcc ~ '^[0-9]{4}$'),
    description    TEXT NOT NULL,
    category_group TEXT NOT NULL,
    is_high_risk   BOOLEAN NOT NULL DEFAULT false,
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE fintech_core.mcc_reference OWNER TO ledger_owner;

CREATE TABLE IF NOT EXISTS fintech_core.sanctions_watchlist (
    watchlist_id    UUID PRIMARY KEY,
    source          TEXT NOT NULL,
    sdn_uid         TEXT NOT NULL,
    entity_name     TEXT NOT NULL,
    entity_type     TEXT NOT NULL,
    program         TEXT,
    country_code    CHAR(2),
    normalized_name TEXT NOT NULL,
    loaded_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (source, sdn_uid)
);
ALTER TABLE fintech_core.sanctions_watchlist OWNER TO ledger_owner;
CREATE INDEX IF NOT EXISTS idx_sanctions_norm_name ON fintech_core.sanctions_watchlist (normalized_name);

CREATE TABLE IF NOT EXISTS fintech_core.fx_rates_daily (
    base_currency  CHAR(3) NOT NULL REFERENCES fintech_core.currencies(currency_code),
    quote_currency CHAR(3) NOT NULL REFERENCES fintech_core.currencies(currency_code),
    rate_date      DATE NOT NULL,
    mid_rate       NUMERIC(18, 8) NOT NULL CHECK (mid_rate > 0),
    source         TEXT NOT NULL,
    loaded_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (base_currency, quote_currency, rate_date)
);
ALTER TABLE fintech_core.fx_rates_daily OWNER TO ledger_owner;
CREATE INDEX IF NOT EXISTS idx_fx_rates_date ON fintech_core.fx_rates_daily (rate_date DESC, base_currency, quote_currency);
CREATE INDEX IF NOT EXISTS idx_fx_rates_pair_date_desc ON fintech_core.fx_rates_daily (base_currency, quote_currency, rate_date DESC);

-- ============================================================================
-- 2. Tenant-Scoped Audit Log & Canonical Acquiring / Double-Entry Tables
-- ============================================================================

CREATE TABLE IF NOT EXISTS fintech_core.bi_query_audit_log (
    audit_id          UUID PRIMARY KEY,
    tenant_id         UUID NOT NULL,
    user_id           UUID,
    user_role         TEXT NOT NULL,
    question_redacted TEXT,
    sql_hash_sha256   CHAR(64) NOT NULL CHECK (sql_hash_sha256 ~ '^[0-9a-f]{64}$'),
    executed_sql      TEXT NOT NULL,
    row_count         INTEGER NOT NULL DEFAULT 0 CHECK (row_count >= 0),
    db_execution_ms   NUMERIC(10, 2),
    gate_decision     TEXT NOT NULL CHECK (gate_decision IN ('allowed', 'blocked', 'hitl_pending', 'hitl_approved', 'error')),
    block_reason      TEXT,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE fintech_core.bi_query_audit_log OWNER TO ledger_owner;
CREATE INDEX IF NOT EXISTS idx_bi_audit_tenant_created ON fintech_core.bi_query_audit_log (tenant_id, created_at DESC);

CREATE TABLE IF NOT EXISTS fintech_core.merchants (
    merchant_id       UUID PRIMARY KEY,
    tenant_id         UUID NOT NULL,
    merchant_code     TEXT NOT NULL,
    legal_name        TEXT NOT NULL,
    mcc               CHAR(4) NOT NULL REFERENCES fintech_core.mcc_reference(mcc),
    merchant_tier     TEXT NOT NULL CHECK (merchant_tier IN ('enterprise', 'growth', 'smb')),
    country_code      CHAR(2) NOT NULL CHECK (country_code ~ '^[A-Z]{2}$'),
    risk_tier         TEXT NOT NULL CHECK (risk_tier IN ('low', 'medium', 'high')),
    onboarding_status TEXT NOT NULL CHECK (onboarding_status IN ('active', 'review', 'suspended', 'closed')),
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, merchant_code)
);
ALTER TABLE fintech_core.merchants OWNER TO ledger_owner;
CREATE INDEX IF NOT EXISTS idx_merchants_tenant_created ON fintech_core.merchants (tenant_id, created_at DESC);

CREATE TABLE IF NOT EXISTS fintech_core.accounts (
    account_id   UUID PRIMARY KEY,
    tenant_id    UUID NOT NULL,
    merchant_id  UUID REFERENCES fintech_core.merchants(merchant_id),
    account_type TEXT NOT NULL CHECK (account_type IN (
        'merchant_payable',
        'merchant_reserve',
        'platform_fee_revenue',
        'scheme_clearing',
        'chargeback_receivable',
        'fx_clearing'
    )),
    currency     CHAR(3) NOT NULL REFERENCES fintech_core.currencies(currency_code),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, merchant_id, account_type, currency)
);
ALTER TABLE fintech_core.accounts OWNER TO ledger_owner;
CREATE INDEX IF NOT EXISTS idx_accounts_tenant_created ON fintech_core.accounts (tenant_id, created_at DESC);

CREATE TABLE IF NOT EXISTS fintech_core.payment_intents (
    intent_id           UUID PRIMARY KEY,
    tenant_id           UUID NOT NULL,
    merchant_id         UUID NOT NULL REFERENCES fintech_core.merchants(merchant_id),
    customer_ref_hash   TEXT NOT NULL,
    payment_method      TEXT NOT NULL CHECK (payment_method IN ('card', 'ach', 'sepa', 'upi', 'wire')),
    card_brand          TEXT CHECK (card_brand IN ('visa', 'mastercard', 'amex', 'discover') OR card_brand IS NULL),
    funding_type        TEXT CHECK (funding_type IN ('credit', 'debit', 'prepaid') OR funding_type IS NULL),
    is_cnp              BOOLEAN NOT NULL,
    auth_amount_minor   BIGINT NOT NULL CHECK (auth_amount_minor > 0),
    currency            CHAR(3) NOT NULL REFERENCES fintech_core.currencies(currency_code),
    auth_status         TEXT NOT NULL CHECK (auth_status IN ('approved', 'declined', 'expired', 'voided')),
    decline_reason_code TEXT,
    three_ds_status     TEXT CHECK (three_ds_status IN ('authenticated', 'attempted', 'not_enrolled', 'failed') OR three_ds_status IS NULL),
    authorized_at       TIMESTAMPTZ NOT NULL
);
ALTER TABLE fintech_core.payment_intents OWNER TO ledger_owner;
CREATE INDEX IF NOT EXISTS idx_intents_tenant_authorized ON fintech_core.payment_intents (tenant_id, authorized_at DESC);
CREATE INDEX IF NOT EXISTS idx_intents_tenant_merchant_auth ON fintech_core.payment_intents (tenant_id, merchant_id, authorized_at DESC);

CREATE TABLE IF NOT EXISTS fintech_core.transactions (
    txn_id                UUID PRIMARY KEY,
    tenant_id             UUID NOT NULL,
    intent_id             UUID NOT NULL REFERENCES fintech_core.payment_intents(intent_id),
    merchant_id           UUID NOT NULL REFERENCES fintech_core.merchants(merchant_id),
    txn_type              TEXT NOT NULL CHECK (txn_type IN ('capture', 'sale', 'refund', 'reversal')),
    gross_amount_minor    BIGINT NOT NULL CHECK (gross_amount_minor > 0),
    currency              CHAR(3) NOT NULL REFERENCES fintech_core.currencies(currency_code),
    interchange_fee_minor BIGINT NOT NULL DEFAULT 0 CHECK (interchange_fee_minor >= 0),
    scheme_fee_minor      BIGINT NOT NULL DEFAULT 0 CHECK (scheme_fee_minor >= 0),
    acquirer_markup_minor BIGINT NOT NULL DEFAULT 0 CHECK (acquirer_markup_minor >= 0),
    settlement_currency   CHAR(3) NOT NULL REFERENCES fintech_core.currencies(currency_code),
    fx_rate_applied       NUMERIC(18, 8) NOT NULL DEFAULT 1.0 CHECK (fx_rate_applied > 0),
    net_settled_minor     BIGINT NOT NULL CHECK (net_settled_minor >= 0),
    status                TEXT NOT NULL CHECK (status IN ('pending', 'captured', 'settled', 'failed')),
    captured_at           TIMESTAMPTZ NOT NULL,
    settled_at            TIMESTAMPTZ,
    effective_date        DATE NOT NULL
);
ALTER TABLE fintech_core.transactions OWNER TO ledger_owner;
CREATE INDEX IF NOT EXISTS idx_txns_tenant_settled ON fintech_core.transactions (tenant_id, settled_at DESC);
CREATE INDEX IF NOT EXISTS idx_txns_tenant_captured ON fintech_core.transactions (tenant_id, captured_at DESC);
CREATE INDEX IF NOT EXISTS idx_txns_tenant_merchant_eff ON fintech_core.transactions (tenant_id, merchant_id, effective_date DESC);

CREATE TABLE IF NOT EXISTS fintech_core.settlement_batches (
    batch_id           UUID PRIMARY KEY,
    tenant_id          UUID NOT NULL,
    merchant_id        UUID NOT NULL REFERENCES fintech_core.merchants(merchant_id),
    payout_currency    CHAR(3) NOT NULL REFERENCES fintech_core.currencies(currency_code),
    gross_minor        BIGINT NOT NULL CHECK (gross_minor >= 0),
    fees_minor         BIGINT NOT NULL CHECK (fees_minor >= 0),
    refunds_minor      BIGINT NOT NULL CHECK (refunds_minor >= 0),
    chargebacks_minor  BIGINT NOT NULL CHECK (chargebacks_minor >= 0),
    reserve_hold_minor BIGINT NOT NULL CHECK (reserve_hold_minor >= 0),
    net_payout_minor   BIGINT NOT NULL,
    payout_status      TEXT NOT NULL CHECK (payout_status IN ('scheduled', 'in_transit', 'paid', 'held', 'failed')),
    settlement_date    DATE NOT NULL,
    paid_at            TIMESTAMPTZ
);
ALTER TABLE fintech_core.settlement_batches OWNER TO ledger_owner;
CREATE INDEX IF NOT EXISTS idx_batches_tenant_date ON fintech_core.settlement_batches (tenant_id, settlement_date DESC);

CREATE TABLE IF NOT EXISTS fintech_core.ledger_entries (
    entry_id        UUID PRIMARY KEY,
    tenant_id       UUID NOT NULL,
    idempotency_key TEXT NOT NULL,
    entry_type      TEXT NOT NULL CHECK (entry_type IN (
        'settlement', 'refund', 'payout', 'fee', 'adjustment', 'reserve_hold', 'chargeback'
    )),
    posted_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, idempotency_key)
);
ALTER TABLE fintech_core.ledger_entries OWNER TO ledger_owner;
CREATE INDEX IF NOT EXISTS idx_entries_tenant_posted ON fintech_core.ledger_entries (tenant_id, posted_at DESC);

CREATE TABLE IF NOT EXISTS fintech_core.ledger_postings (
    posting_id    BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id     UUID NOT NULL,
    entry_id      UUID NOT NULL REFERENCES fintech_core.ledger_entries(entry_id),
    account_id    UUID NOT NULL REFERENCES fintech_core.accounts(account_id),
    merchant_id   UUID REFERENCES fintech_core.merchants(merchant_id),
    currency      CHAR(3) NOT NULL REFERENCES fintech_core.currencies(currency_code),
    direction     SMALLINT NOT NULL CHECK (direction IN (-1, 1)),
    amount_minor  BIGINT NOT NULL CHECK (amount_minor > 0),
    pan_token_ref TEXT,
    posted_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE fintech_core.ledger_postings OWNER TO ledger_owner;
CREATE INDEX IF NOT EXISTS idx_postings_tenant_posted ON fintech_core.ledger_postings (tenant_id, posted_at DESC);
CREATE INDEX IF NOT EXISTS idx_postings_tenant_entry  ON fintech_core.ledger_postings (tenant_id, entry_id);
CREATE INDEX IF NOT EXISTS idx_postings_tenant_acct   ON fintech_core.ledger_postings (tenant_id, account_id, posted_at DESC);

CREATE TABLE IF NOT EXISTS fintech_core.disputes_chargebacks (
    dispute_id            UUID PRIMARY KEY,
    tenant_id             UUID NOT NULL,
    txn_id                UUID NOT NULL REFERENCES fintech_core.transactions(txn_id),
    merchant_id           UUID NOT NULL REFERENCES fintech_core.merchants(merchant_id),
    record_type           TEXT NOT NULL CHECK (record_type IN ('tc15_dispute', 'tc40_fraud_report', 'pre_dispute_rdr')),
    reason_code           TEXT NOT NULL,
    disputed_amount_minor BIGINT NOT NULL CHECK (disputed_amount_minor > 0),
    currency              CHAR(3) NOT NULL REFERENCES fintech_core.currencies(currency_code),
    status                TEXT NOT NULL CHECK (status IN ('open', 'under_review', 'won', 'lost', 'pre_dispute_resolved')),
    ce3_eligible          BOOLEAN NOT NULL DEFAULT false,
    opened_at             TIMESTAMPTZ NOT NULL,
    resolved_at           TIMESTAMPTZ
);
ALTER TABLE fintech_core.disputes_chargebacks OWNER TO ledger_owner;
CREATE INDEX IF NOT EXISTS idx_disputes_tenant_opened ON fintech_core.disputes_chargebacks (tenant_id, opened_at DESC);

CREATE TABLE IF NOT EXISTS fintech_core.risk_signals (
    signal_id            UUID PRIMARY KEY,
    tenant_id            UUID NOT NULL,
    intent_id            UUID NOT NULL REFERENCES fintech_core.payment_intents(intent_id),
    risk_score           SMALLINT NOT NULL CHECK (risk_score BETWEEN 0 AND 100),
    device_type          TEXT CHECK (device_type IN ('desktop', 'mobile', 'tablet', 'pos_terminal', 'unknown')),
    ip_country           CHAR(2) CHECK (ip_country ~ '^[A-Z]{2}$'),
    card_bin_country     CHAR(2) CHECK (card_bin_country ~ '^[A-Z]{2}$' OR card_bin_country IS NULL),
    velocity_1h_count    INTEGER NOT NULL DEFAULT 1 CHECK (velocity_1h_count >= 0),
    aml_alert_flag       BOOLEAN NOT NULL DEFAULT false,
    aml_typology         TEXT NOT NULL DEFAULT 'none' CHECK (aml_typology IN ('structuring', 'fan_out', 'cycle', 'velocity_burst', 'none')),
    sanctions_match_flag BOOLEAN NOT NULL DEFAULT false,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE fintech_core.risk_signals OWNER TO ledger_owner;
CREATE INDEX IF NOT EXISTS idx_risk_tenant_created ON fintech_core.risk_signals (tenant_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_risk_tenant_intent  ON fintech_core.risk_signals (tenant_id, intent_id);

-- ============================================================================
-- 3. Double-Entry Balance & Immutability Triggers
-- ============================================================================

CREATE OR REPLACE FUNCTION fintech_core.enforce_balanced_ledger_entry()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
DECLARE
    v_total_visible BIGINT;
    v_imbalance RECORD;
BEGIN
    SELECT COUNT(*)
    INTO v_total_visible
    FROM fintech_core.ledger_postings
    WHERE tenant_id = NEW.tenant_id
      AND entry_id = NEW.entry_id;

    IF v_total_visible < 2 THEN
        RAISE EXCEPTION
            'Unbalanced or invisible double-entry ledger entry % (tenant %, visible postings %)',
            NEW.entry_id, NEW.tenant_id, v_total_visible
            USING ERRCODE = '23514';
    END IF;

    SELECT currency,
           COUNT(*) AS posting_count,
           SUM(direction * amount_minor) AS net_minor
    INTO v_imbalance
    FROM fintech_core.ledger_postings
    WHERE tenant_id = NEW.tenant_id
      AND entry_id = NEW.entry_id
    GROUP BY currency
    HAVING COUNT(*) < 2 OR SUM(direction * amount_minor) <> 0
    LIMIT 1;

    IF FOUND THEN
        RAISE EXCEPTION
            'Unbalanced double-entry ledger entry % (tenant %, currency %, postings %, net_minor %)',
            NEW.entry_id, NEW.tenant_id, v_imbalance.currency,
            v_imbalance.posting_count, v_imbalance.net_minor
            USING ERRCODE = '23514';
    END IF;

    RETURN NULL;
END;
$$;
ALTER FUNCTION fintech_core.enforce_balanced_ledger_entry() OWNER TO ledger_owner;

CREATE OR REPLACE FUNCTION fintech_core.enforce_ledger_entry_has_postings()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM fintech_core.ledger_postings
        WHERE tenant_id = NEW.tenant_id
          AND entry_id = NEW.entry_id
    ) THEN
        RAISE EXCEPTION
            'Ledger entry % (tenant %) committed with zero postings',
            NEW.entry_id, NEW.tenant_id
            USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;
ALTER FUNCTION fintech_core.enforce_ledger_entry_has_postings() OWNER TO ledger_owner;

CREATE OR REPLACE FUNCTION fintech_core.reject_ledger_mutation()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION
        'Immutable ledger table % cannot be %d; append compensating adjustment entries instead',
        TG_TABLE_NAME, lower(TG_OP)
        USING ERRCODE = '55000';
END;
$$;
ALTER FUNCTION fintech_core.reject_ledger_mutation() OWNER TO ledger_owner;

DROP TRIGGER IF EXISTS trg_balanced_ledger_posting ON fintech_core.ledger_postings;
CREATE CONSTRAINT TRIGGER trg_balanced_ledger_posting
    AFTER INSERT ON fintech_core.ledger_postings
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW
    EXECUTE FUNCTION fintech_core.enforce_balanced_ledger_entry();

DROP TRIGGER IF EXISTS trg_entry_requires_postings ON fintech_core.ledger_entries;
CREATE CONSTRAINT TRIGGER trg_entry_requires_postings
    AFTER INSERT ON fintech_core.ledger_entries
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW
    EXECUTE FUNCTION fintech_core.enforce_ledger_entry_has_postings();

DROP TRIGGER IF EXISTS trg_immutable_ledger_entries ON fintech_core.ledger_entries;
CREATE TRIGGER trg_immutable_ledger_entries
    BEFORE UPDATE OR DELETE ON fintech_core.ledger_entries
    FOR EACH ROW
    EXECUTE FUNCTION fintech_core.reject_ledger_mutation();

DROP TRIGGER IF EXISTS trg_immutable_ledger_postings ON fintech_core.ledger_postings;
CREATE TRIGGER trg_immutable_ledger_postings
    BEFORE UPDATE OR DELETE ON fintech_core.ledger_postings
    FOR EACH ROW
    EXECUTE FUNCTION fintech_core.reject_ledger_mutation();

-- ============================================================================
-- 4. FORCE ROW LEVEL SECURITY + InitPlan SELECT + Explicit INSERT/Writer Policies
-- ============================================================================

DO $$
DECLARE
    tbl TEXT;
    tenant_tables TEXT[] := ARRAY[
        'bi_query_audit_log',
        'merchants',
        'accounts',
        'payment_intents',
        'transactions',
        'settlement_batches',
        'ledger_entries',
        'ledger_postings',
        'disputes_chargebacks',
        'risk_signals'
    ];
    upsert_tables TEXT[] := ARRAY[
        'merchants',
        'accounts',
        'payment_intents',
        'transactions',
        'settlement_batches',
        'disputes_chargebacks',
        'risk_signals'
    ];
BEGIN
    FOREACH tbl IN ARRAY tenant_tables LOOP
        EXECUTE format('ALTER TABLE fintech_core.%I ENABLE ROW LEVEL SECURITY', tbl);
        EXECUTE format('ALTER TABLE fintech_core.%I FORCE ROW LEVEL SECURITY', tbl);

        EXECUTE format('DROP POLICY IF EXISTS tenant_iso_select ON fintech_core.%I', tbl);
        EXECUTE format(
            'CREATE POLICY tenant_iso_select ON fintech_core.%I FOR SELECT USING (tenant_id = (SELECT NULLIF(current_setting(''app.tenant_id'', true), '''')::uuid))',
            tbl
        );

        EXECUTE format('DROP POLICY IF EXISTS tenant_iso_insert ON fintech_core.%I', tbl);
        EXECUTE format(
            'CREATE POLICY tenant_iso_insert ON fintech_core.%I FOR INSERT TO ledger_owner WITH CHECK (tenant_id = (SELECT NULLIF(current_setting(''app.tenant_id'', true), '''')::uuid))',
            tbl
        );
    END LOOP;

    FOREACH tbl IN ARRAY upsert_tables LOOP
        EXECUTE format('DROP POLICY IF EXISTS tenant_iso_update ON fintech_core.%I', tbl);
        EXECUTE format(
            'CREATE POLICY tenant_iso_update ON fintech_core.%I FOR UPDATE TO ledger_owner USING (tenant_id = (SELECT NULLIF(current_setting(''app.tenant_id'', true), '''')::uuid)) WITH CHECK (tenant_id = (SELECT NULLIF(current_setting(''app.tenant_id'', true), '''')::uuid))',
            tbl
        );
    END LOOP;
END
$$;

REVOKE ALL ON ALL TABLES IN SCHEMA fintech_core FROM PUBLIC, bi_readonly_role, bi_exec_role;
