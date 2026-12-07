-- Migration 004: Auth, 1-Time Email OTPs, Refresh Sessions & Role Change Audit
-- Schema `auth_core` is owned by `ledger_owner` and completely blocked from BI roles.

CREATE SCHEMA IF NOT EXISTS auth_core AUTHORIZATION ledger_owner;
ALTER SCHEMA auth_core OWNER TO ledger_owner;
REVOKE ALL ON SCHEMA auth_core FROM PUBLIC, bi_view_owner, bi_readonly_role, bi_exec_role;

CREATE TABLE IF NOT EXISTS auth_core.users (
    user_id        UUID PRIMARY KEY,
    tenant_id      UUID NOT NULL,
    username       TEXT NOT NULL CHECK (char_length(username) BETWEEN 3 AND 64),
    username_lower TEXT GENERATED ALWAYS AS (lower(username)) STORED UNIQUE,
    email          TEXT NOT NULL CHECK (char_length(email) BETWEEN 5 AND 254),
    email_lower    TEXT GENERATED ALWAYS AS (lower(email)) STORED UNIQUE,
    password_hash  TEXT NOT NULL,
    role           TEXT NOT NULL DEFAULT 'executive_viewer' CHECK (
        role IN ('admin', 'finance_analyst', 'compliance_officer', 'executive_viewer')
    ),
    is_verified    BOOLEAN NOT NULL DEFAULT false,
    is_active      BOOLEAN NOT NULL DEFAULT true,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    verified_at    TIMESTAMPTZ
);
ALTER TABLE auth_core.users OWNER TO ledger_owner;
CREATE INDEX IF NOT EXISTS idx_auth_users_tenant_created
    ON auth_core.users (tenant_id, created_at DESC);

CREATE TABLE IF NOT EXISTS auth_core.email_otp_tokens (
    otp_id        UUID PRIMARY KEY,
    user_id       UUID NOT NULL REFERENCES auth_core.users(user_id) ON DELETE CASCADE,
    otp_hmac      CHAR(64) NOT NULL CHECK (otp_hmac ~ '^[0-9a-f]{64}$'),
    attempt_count SMALLINT NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    expires_at    TIMESTAMPTZ NOT NULL,
    consumed_at   TIMESTAMPTZ,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE auth_core.email_otp_tokens OWNER TO ledger_owner;
CREATE INDEX IF NOT EXISTS idx_auth_otp_user_created
    ON auth_core.email_otp_tokens (user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS auth_core.refresh_sessions (
    session_id UUID PRIMARY KEY,
    user_id    UUID NOT NULL REFERENCES auth_core.users(user_id) ON DELETE CASCADE,
    token_hmac CHAR(64) NOT NULL UNIQUE CHECK (token_hmac ~ '^[0-9a-f]{64}$'),
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE auth_core.refresh_sessions OWNER TO ledger_owner;
CREATE INDEX IF NOT EXISTS idx_auth_sessions_user_created
    ON auth_core.refresh_sessions (user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS auth_core.role_change_audit (
    change_id          UUID PRIMARY KEY,
    tenant_id          UUID NOT NULL,
    target_user_id     UUID NOT NULL REFERENCES auth_core.users(user_id),
    changed_by_user_id UUID NOT NULL REFERENCES auth_core.users(user_id),
    old_role           TEXT NOT NULL CHECK (old_role IN ('admin', 'finance_analyst', 'compliance_officer', 'executive_viewer')),
    new_role           TEXT NOT NULL CHECK (new_role IN ('admin', 'finance_analyst', 'compliance_officer', 'executive_viewer')),
    changed_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE auth_core.role_change_audit OWNER TO ledger_owner;
CREATE INDEX IF NOT EXISTS idx_role_audit_tenant_changed
    ON auth_core.role_change_audit (tenant_id, changed_at DESC);

REVOKE ALL ON ALL TABLES IN SCHEMA auth_core FROM PUBLIC, bi_view_owner, bi_readonly_role, bi_exec_role;
