-- Migration 005: BI Agent Memory, Golden SQL (tsvector), HITL Approvals & CSV Export Audit
-- Schema `agent_core` is owned by `ledger_owner` and completely blocked from BI roles.

CREATE SCHEMA IF NOT EXISTS agent_core AUTHORIZATION ledger_owner;
ALTER SCHEMA agent_core OWNER TO ledger_owner;
REVOKE ALL ON SCHEMA agent_core FROM PUBLIC, bi_view_owner, bi_readonly_role, bi_exec_role;

CREATE TABLE IF NOT EXISTS agent_core.chat_threads (
    thread_id       UUID PRIMARY KEY,
    tenant_id       UUID NOT NULL,
    user_id         UUID NOT NULL REFERENCES auth_core.users(user_id) ON DELETE CASCADE,
    title           TEXT NOT NULL CHECK (char_length(title) BETWEEN 1 AND 200),
    active_artifact JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE agent_core.chat_threads OWNER TO ledger_owner;
CREATE INDEX IF NOT EXISTS idx_agent_threads_user_updated
    ON agent_core.chat_threads (tenant_id, user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS agent_core.chat_messages (
    message_id       UUID PRIMARY KEY,
    thread_id        UUID NOT NULL REFERENCES agent_core.chat_threads(thread_id) ON DELETE CASCADE,
    tenant_id        UUID NOT NULL,
    role             TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
    content_redacted TEXT NOT NULL,
    status           TEXT NOT NULL DEFAULT 'completed' CHECK (
        status IN ('completed', 'clarification_required', 'hitl_pending', 'blocked', 'error')
    ),
    artifact_json    JSONB NOT NULL DEFAULT '{}'::jsonb,
    audit_id         UUID,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE agent_core.chat_messages OWNER TO ledger_owner;
CREATE INDEX IF NOT EXISTS idx_agent_messages_thread_created
    ON agent_core.chat_messages (thread_id, created_at ASC);

CREATE TABLE IF NOT EXISTS agent_core.golden_sql_examples (
    example_id       UUID PRIMARY KEY,
    slug             TEXT NOT NULL UNIQUE CHECK (char_length(slug) BETWEEN 2 AND 100),
    title            TEXT NOT NULL,
    question_pattern TEXT NOT NULL,
    target_view      TEXT NOT NULL,
    allowed_roles    TEXT[] NOT NULL,
    sql_template     TEXT NOT NULL,
    tags_text        TEXT NOT NULL DEFAULT '',
    search_tsv       TSVECTOR GENERATED ALWAYS AS (
        to_tsvector(
            'english',
            title || ' ' || question_pattern || ' ' || target_view || ' ' || tags_text
        )
    ) STORED,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE agent_core.golden_sql_examples OWNER TO ledger_owner;
CREATE INDEX IF NOT EXISTS idx_golden_sql_search_tsv
    ON agent_core.golden_sql_examples USING GIN (search_tsv);

CREATE TABLE IF NOT EXISTS agent_core.hitl_approvals (
    approval_id          UUID PRIMARY KEY,
    thread_id            UUID NOT NULL REFERENCES agent_core.chat_threads(thread_id) ON DELETE CASCADE,
    tenant_id            UUID NOT NULL,
    requested_by_user_id UUID NOT NULL REFERENCES auth_core.users(user_id) ON DELETE CASCADE,
    requested_by_role    TEXT NOT NULL,
    question_redacted    TEXT NOT NULL,
    proposed_sql         TEXT NOT NULL,
    sql_hash_sha256      CHAR(64) NOT NULL CHECK (sql_hash_sha256 ~ '^[0-9a-f]{64}$'),
    explain_total_cost   NUMERIC(14, 2) NOT NULL CHECK (explain_total_cost >= 0),
    explain_plan_rows    BIGINT NOT NULL CHECK (explain_plan_rows >= 0),
    trigger_reason       TEXT NOT NULL,
    status               TEXT NOT NULL DEFAULT 'pending' CHECK (
        status IN ('pending', 'approved', 'rejected', 'executed', 'expired')
    ),
    decided_by_user_id   UUID REFERENCES auth_core.users(user_id),
    decided_by_role      TEXT,
    decision_reason      TEXT,
    result_audit_id      UUID,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_at           TIMESTAMPTZ
);
ALTER TABLE agent_core.hitl_approvals OWNER TO ledger_owner;
CREATE INDEX IF NOT EXISTS idx_hitl_approvals_tenant_status
    ON agent_core.hitl_approvals (tenant_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS agent_core.csv_export_audit (
    export_id   UUID PRIMARY KEY,
    audit_id    UUID NOT NULL,
    tenant_id   UUID NOT NULL,
    user_id     UUID NOT NULL REFERENCES auth_core.users(user_id) ON DELETE CASCADE,
    user_role   TEXT NOT NULL,
    row_count   INTEGER NOT NULL CHECK (row_count >= 0),
    file_sha256 CHAR(64) NOT NULL CHECK (file_sha256 ~ '^[0-9a-f]{64}$'),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE agent_core.csv_export_audit OWNER TO ledger_owner;
CREATE INDEX IF NOT EXISTS idx_csv_export_audit_user_created
    ON agent_core.csv_export_audit (tenant_id, user_id, created_at DESC);

REVOKE ALL ON ALL TABLES IN SCHEMA agent_core FROM PUBLIC, bi_view_owner, bi_readonly_role, bi_exec_role;
