-- Migration 001: Roles, Neon PG 18 CREATEROLE membership fix, isolated schemas & vault/staging tables.
-- Target: Neon Free (PostgreSQL 18)

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ledger_owner') THEN
        CREATE ROLE ledger_owner NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'bi_view_owner') THEN
        CREATE ROLE bi_view_owner NOINHERIT NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'bi_readonly_role') THEN
        CREATE ROLE bi_readonly_role NOINHERIT NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'bi_exec_role') THEN
        CREATE ROLE bi_exec_role NOINHERIT NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
    END IF;
END
$$;

-- PG 16/17/18 CREATEROLE membership fix for Neon non-superuser project owner (e.g. neondb_owner)
GRANT ledger_owner, bi_view_owner, bi_readonly_role, bi_exec_role
    TO CURRENT_USER WITH INHERIT TRUE, SET TRUE;

-- Hardened session safety defaults for BI roles (applied when connecting directly as role)
ALTER ROLE bi_readonly_role SET default_transaction_read_only = on;
ALTER ROLE bi_readonly_role SET statement_timeout = '8s';
ALTER ROLE bi_readonly_role SET lock_timeout = '1s';
ALTER ROLE bi_readonly_role SET idle_in_transaction_session_timeout = '10s';

ALTER ROLE bi_exec_role SET default_transaction_read_only = on;
ALTER ROLE bi_exec_role SET statement_timeout = '8s';
ALTER ROLE bi_exec_role SET lock_timeout = '1s';
ALTER ROLE bi_exec_role SET idle_in_transaction_session_timeout = '10s';

-- Dedicated Core Ledger Schema (created by CURRENT_USER, owned by ledger_owner; never relies on CREATE ON SCHEMA public)
CREATE SCHEMA IF NOT EXISTS fintech_core AUTHORIZATION ledger_owner;
ALTER SCHEMA fintech_core OWNER TO ledger_owner;
REVOKE ALL ON SCHEMA fintech_core FROM PUBLIC, bi_readonly_role, bi_exec_role;
GRANT USAGE ON SCHEMA fintech_core TO bi_view_owner;

-- Dedicated Curated BI Views Schema (created by CURRENT_USER, owned by bi_view_owner)
CREATE SCHEMA IF NOT EXISTS bi_views AUTHORIZATION bi_view_owner;
ALTER SCHEMA bi_views OWNER TO bi_view_owner;
REVOKE ALL ON SCHEMA bi_views FROM PUBLIC, bi_readonly_role, bi_exec_role;
GRANT USAGE ON SCHEMA bi_views TO bi_readonly_role, bi_exec_role;

-- Role-level search_path defaults (works across direct and PgBouncer -pooler connections)
DO $$
BEGIN
    EXECUTE format('ALTER ROLE %I SET search_path = bi_views, fintech_core, public', current_user);
END
$$;
ALTER ROLE ledger_owner SET search_path = fintech_core, bi_views, public;
ALTER ROLE bi_view_owner SET search_path = bi_views, fintech_core, public;
ALTER ROLE bi_readonly_role SET search_path = bi_views, public;
ALTER ROLE bi_exec_role SET search_path = bi_views, public;

-- Isolated Vault Schema (zero access for BI roles or view owner)
CREATE SCHEMA IF NOT EXISTS secure_vault AUTHORIZATION ledger_owner;
ALTER SCHEMA secure_vault OWNER TO ledger_owner;
REVOKE ALL ON SCHEMA secure_vault FROM PUBLIC, bi_view_owner, bi_readonly_role, bi_exec_role;

CREATE TABLE IF NOT EXISTS secure_vault.cardholder_pii (
    vault_id                  UUID PRIMARY KEY,
    tenant_id                 UUID NOT NULL,
    pan_token_ref             TEXT NOT NULL UNIQUE,
    card_last4                CHAR(4) NOT NULL CHECK (card_last4 ~ '^[0-9]{4}$'),
    encrypted_cardholder_name BYTEA,
    encrypted_email           BYTEA,
    billing_address_enc       BYTEA,
    created_at                TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE secure_vault.cardholder_pii OWNER TO ledger_owner;
REVOKE ALL ON secure_vault.cardholder_pii FROM PUBLIC, bi_view_owner, bi_readonly_role, bi_exec_role;

ALTER TABLE secure_vault.cardholder_pii ENABLE ROW LEVEL SECURITY;
ALTER TABLE secure_vault.cardholder_pii FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS tenant_iso_select_vault ON secure_vault.cardholder_pii;
CREATE POLICY tenant_iso_select_vault ON secure_vault.cardholder_pii
    FOR SELECT
    TO ledger_owner
    USING (tenant_id = (SELECT NULLIF(current_setting('app.tenant_id', true), '')::uuid));

DROP POLICY IF EXISTS tenant_iso_insert_vault ON secure_vault.cardholder_pii;
CREATE POLICY tenant_iso_insert_vault ON secure_vault.cardholder_pii
    FOR INSERT
    TO ledger_owner
    WITH CHECK (tenant_id = (SELECT NULLIF(current_setting('app.tenant_id', true), '')::uuid));

-- Quarantine Raw Staging Schema (Stage 2 ingestion boundary; zero BI access)
CREATE SCHEMA IF NOT EXISTS raw_staging AUTHORIZATION ledger_owner;
ALTER SCHEMA raw_staging OWNER TO ledger_owner;
REVOKE ALL ON SCHEMA raw_staging FROM PUBLIC, bi_view_owner, bi_readonly_role, bi_exec_role;

CREATE TABLE IF NOT EXISTS raw_staging.fx_rates_stage (
    stage_id       BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id         UUID NOT NULL,
    raw_payload    JSONB NOT NULL,
    quarantined    BOOLEAN NOT NULL DEFAULT false,
    reject_reason  TEXT,
    staged_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS raw_staging.mcc_stage (
    stage_id       BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id         UUID NOT NULL,
    raw_payload    JSONB NOT NULL,
    quarantined    BOOLEAN NOT NULL DEFAULT false,
    reject_reason  TEXT,
    staged_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS raw_staging.sanctions_stage (
    stage_id       BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id         UUID NOT NULL,
    raw_payload    JSONB NOT NULL,
    quarantined    BOOLEAN NOT NULL DEFAULT false,
    reject_reason  TEXT,
    staged_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS raw_staging.synthetic_events_stage (
    stage_id       BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id         UUID NOT NULL,
    tenant_id      UUID NOT NULL,
    event_kind     TEXT NOT NULL,
    raw_payload    JSONB NOT NULL,
    quarantined    BOOLEAN NOT NULL DEFAULT false,
    reject_reason  TEXT,
    staged_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE raw_staging.fx_rates_stage         OWNER TO ledger_owner;
ALTER TABLE raw_staging.mcc_stage              OWNER TO ledger_owner;
ALTER TABLE raw_staging.sanctions_stage        OWNER TO ledger_owner;
ALTER TABLE raw_staging.synthetic_events_stage OWNER TO ledger_owner;

REVOKE ALL ON ALL TABLES IN SCHEMA raw_staging FROM PUBLIC, bi_view_owner, bi_readonly_role, bi_exec_role;
