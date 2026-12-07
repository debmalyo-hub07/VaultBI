-- Separate API table privileges from owner/DDL credentials and from BI readers.
DO $$
DECLARE
    role_name text;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['vaultbi_api', 'bi_admin_role', 'bi_finance_role', 'bi_compliance_role'] LOOP
        IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('CREATE ROLE %I NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE', role_name);
        END IF;
    END LOOP;
END
$$;

GRANT vaultbi_api, bi_admin_role, bi_finance_role, bi_compliance_role TO CURRENT_USER WITH INHERIT FALSE, SET TRUE;
GRANT bi_admin_role, bi_finance_role, bi_compliance_role, bi_exec_role TO vaultbi_api WITH INHERIT FALSE, SET TRUE;
GRANT USAGE ON SCHEMA bi_views TO bi_admin_role, bi_finance_role, bi_compliance_role;
GRANT SELECT ON bi_views.v_bi_txn_summary, bi_views.v_bi_ledger_postings,
    bi_views.v_bi_settlement_batches, bi_views.v_bi_vamp_disputes,
    bi_views.v_bi_compliance_risk, bi_views.v_bi_exec_kpis TO bi_admin_role;
GRANT SELECT ON bi_views.v_bi_txn_summary, bi_views.v_bi_ledger_postings, bi_views.v_bi_settlement_batches TO bi_finance_role;
GRANT SELECT ON bi_views.v_bi_txn_summary, bi_views.v_bi_vamp_disputes, bi_views.v_bi_compliance_risk TO bi_compliance_role;

ALTER TABLE auth_core.refresh_sessions ADD COLUMN IF NOT EXISTS last_seen_at timestamptz NOT NULL DEFAULT now();
ALTER TABLE auth_core.refresh_sessions ADD COLUMN IF NOT EXISTS portal text CHECK (portal IN ('user', 'admin'));
-- Expire legacy sessions, whose portal and absolute session history were not tracked.
UPDATE auth_core.refresh_sessions SET revoked_at = now() WHERE portal IS NULL AND revoked_at IS NULL;

GRANT USAGE ON SCHEMA auth_core, agent_core, fintech_core TO vaultbi_api;
GRANT SELECT ON auth_core.users, auth_core.email_otp_tokens, auth_core.refresh_sessions TO vaultbi_api;
REVOKE INSERT ON auth_core.users FROM vaultbi_api;
GRANT INSERT (user_id, tenant_id, username, email, password_hash) ON auth_core.users TO vaultbi_api;
GRANT INSERT ON auth_core.email_otp_tokens, auth_core.refresh_sessions, auth_core.role_change_audit TO vaultbi_api;
GRANT UPDATE (is_verified, verified_at, role) ON auth_core.users TO vaultbi_api;
GRANT UPDATE (attempt_count, consumed_at) ON auth_core.email_otp_tokens TO vaultbi_api;
GRANT UPDATE (revoked_at, last_seen_at, token_hmac) ON auth_core.refresh_sessions TO vaultbi_api;

ALTER TABLE fintech_core.bi_query_audit_log ADD COLUMN IF NOT EXISTS result_csv bytea;
ALTER TABLE fintech_core.bi_query_audit_log ADD COLUMN IF NOT EXISTS result_sha256 text;
GRANT SELECT, INSERT ON fintech_core.bi_query_audit_log TO vaultbi_api;
GRANT SELECT ON fintech_core.ingestion_runs TO vaultbi_api;

CREATE OR REPLACE FUNCTION agent_core.actor_tenant() RETURNS uuid
LANGUAGE sql STABLE AS $$ SELECT NULLIF(current_setting('app.tenant_id', true), '')::uuid $$;
CREATE OR REPLACE FUNCTION agent_core.actor_user() RETURNS uuid
LANGUAGE sql STABLE AS $$ SELECT NULLIF(current_setting('app.user_id', true), '')::uuid $$;
CREATE OR REPLACE FUNCTION agent_core.actor_role() RETURNS text
LANGUAGE sql STABLE AS $$ SELECT NULLIF(current_setting('app.user_role', true), '') $$;
REVOKE ALL ON FUNCTION agent_core.actor_tenant(), agent_core.actor_user(), agent_core.actor_role() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION agent_core.actor_tenant(), agent_core.actor_user(), agent_core.actor_role() TO vaultbi_api;

DROP POLICY IF EXISTS audit_api_owner ON fintech_core.bi_query_audit_log;
CREATE POLICY audit_api_owner ON fintech_core.bi_query_audit_log AS RESTRICTIVE FOR SELECT TO vaultbi_api
USING ((user_id = (SELECT agent_core.actor_user()) AND user_role = (SELECT agent_core.actor_role()))
    OR (SELECT agent_core.actor_role()) = 'admin');
DROP POLICY IF EXISTS audit_api_insert ON fintech_core.bi_query_audit_log;
CREATE POLICY audit_api_insert ON fintech_core.bi_query_audit_log FOR INSERT TO vaultbi_api
WITH CHECK (tenant_id = (SELECT agent_core.actor_tenant()) AND user_id = (SELECT agent_core.actor_user())
    AND user_role = (SELECT agent_core.actor_role()));

GRANT SELECT, INSERT ON agent_core.chat_threads, agent_core.chat_messages,
    agent_core.hitl_approvals, agent_core.csv_export_audit TO vaultbi_api;
ALTER TABLE agent_core.chat_threads ADD COLUMN IF NOT EXISTS access_role text
    CHECK (access_role IN ('admin', 'finance_analyst', 'compliance_officer', 'executive_viewer'));
GRANT UPDATE (active_artifact, updated_at) ON agent_core.chat_threads TO vaultbi_api;
GRANT UPDATE (status, decided_by_user_id, decided_by_role, decision_reason, decided_at, result_audit_id)
    ON agent_core.hitl_approvals TO vaultbi_api;
GRANT SELECT, INSERT, UPDATE, DELETE ON agent_core.golden_sql_examples TO vaultbi_api;
ALTER TABLE agent_core.golden_sql_examples ADD COLUMN IF NOT EXISTS tenant_id uuid;
ALTER TABLE agent_core.golden_sql_examples ADD COLUMN IF NOT EXISTS is_builtin boolean NOT NULL DEFAULT false;
ALTER TABLE agent_core.golden_sql_examples DROP CONSTRAINT IF EXISTS golden_sql_examples_slug_key;
CREATE UNIQUE INDEX IF NOT EXISTS idx_golden_sql_tenant_slug ON agent_core.golden_sql_examples (tenant_id, slug);
ALTER TABLE agent_core.golden_sql_examples ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_core.golden_sql_examples FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS golden_read ON agent_core.golden_sql_examples;
CREATE POLICY golden_read ON agent_core.golden_sql_examples FOR SELECT TO vaultbi_api USING (
    tenant_id = (SELECT agent_core.actor_tenant())
    AND ((SELECT agent_core.actor_role()) = 'admin' OR (SELECT agent_core.actor_role()) = ANY(allowed_roles))
);
DROP POLICY IF EXISTS golden_insert ON agent_core.golden_sql_examples;
CREATE POLICY golden_insert ON agent_core.golden_sql_examples FOR INSERT TO vaultbi_api WITH CHECK (
    tenant_id = (SELECT agent_core.actor_tenant()) AND (SELECT agent_core.actor_role()) = 'admin'
);
DROP POLICY IF EXISTS golden_edit ON agent_core.golden_sql_examples;
CREATE POLICY golden_edit ON agent_core.golden_sql_examples FOR UPDATE TO vaultbi_api USING (
    tenant_id = (SELECT agent_core.actor_tenant()) AND (SELECT agent_core.actor_role()) = 'admin'
) WITH CHECK (tenant_id = (SELECT agent_core.actor_tenant()) AND (SELECT agent_core.actor_role()) = 'admin');
DROP POLICY IF EXISTS golden_delete ON agent_core.golden_sql_examples;
CREATE POLICY golden_delete ON agent_core.golden_sql_examples FOR DELETE TO vaultbi_api USING (
    tenant_id = (SELECT agent_core.actor_tenant()) AND (SELECT agent_core.actor_role()) = 'admin' AND NOT is_builtin
);

ALTER TABLE agent_core.chat_threads ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_core.chat_threads FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS threads_read ON agent_core.chat_threads;
CREATE POLICY threads_read ON agent_core.chat_threads FOR SELECT TO vaultbi_api USING (
    tenant_id = (SELECT agent_core.actor_tenant())
    AND ((user_id = (SELECT agent_core.actor_user()) AND access_role = (SELECT agent_core.actor_role()))
        OR (SELECT agent_core.actor_role()) = 'admin')
);
DROP POLICY IF EXISTS threads_write ON agent_core.chat_threads;
CREATE POLICY threads_write ON agent_core.chat_threads FOR INSERT TO vaultbi_api WITH CHECK (
    tenant_id = (SELECT agent_core.actor_tenant()) AND user_id = (SELECT agent_core.actor_user())
    AND access_role = (SELECT agent_core.actor_role())
);
DROP POLICY IF EXISTS threads_update ON agent_core.chat_threads;
CREATE POLICY threads_update ON agent_core.chat_threads FOR UPDATE TO vaultbi_api
USING (tenant_id = (SELECT agent_core.actor_tenant()) AND user_id = (SELECT agent_core.actor_user())
    AND access_role = (SELECT agent_core.actor_role()))
WITH CHECK (tenant_id = (SELECT agent_core.actor_tenant()) AND user_id = (SELECT agent_core.actor_user())
    AND access_role = (SELECT agent_core.actor_role()));

ALTER TABLE agent_core.chat_messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_core.chat_messages FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS messages_read ON agent_core.chat_messages;
CREATE POLICY messages_read ON agent_core.chat_messages FOR SELECT TO vaultbi_api USING (
    tenant_id = (SELECT agent_core.actor_tenant()) AND EXISTS (
        SELECT FROM agent_core.chat_threads t WHERE t.thread_id = chat_messages.thread_id AND t.tenant_id = chat_messages.tenant_id
    )
);
DROP POLICY IF EXISTS messages_write ON agent_core.chat_messages;
CREATE POLICY messages_write ON agent_core.chat_messages FOR INSERT TO vaultbi_api WITH CHECK (
    tenant_id = (SELECT agent_core.actor_tenant()) AND EXISTS (
        SELECT FROM agent_core.chat_threads t WHERE t.thread_id = chat_messages.thread_id
        AND t.tenant_id = chat_messages.tenant_id AND t.user_id = (SELECT agent_core.actor_user())
        AND t.access_role = (SELECT agent_core.actor_role())
    )
);

ALTER TABLE agent_core.hitl_approvals ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_core.hitl_approvals FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS approvals_read ON agent_core.hitl_approvals;
CREATE POLICY approvals_read ON agent_core.hitl_approvals FOR SELECT TO vaultbi_api USING (
    tenant_id = (SELECT agent_core.actor_tenant()) AND (
        requested_by_user_id = (SELECT agent_core.actor_user())
        OR (SELECT agent_core.actor_role()) IN ('admin', 'compliance_officer')
    )
);
DROP POLICY IF EXISTS approvals_write ON agent_core.hitl_approvals;
CREATE POLICY approvals_write ON agent_core.hitl_approvals FOR INSERT TO vaultbi_api WITH CHECK (
    tenant_id = (SELECT agent_core.actor_tenant()) AND requested_by_user_id = (SELECT agent_core.actor_user())
    AND EXISTS (SELECT FROM agent_core.chat_threads t WHERE t.thread_id = hitl_approvals.thread_id
        AND t.tenant_id = hitl_approvals.tenant_id AND t.user_id = hitl_approvals.requested_by_user_id
        AND t.access_role = (SELECT agent_core.actor_role()))
);
DROP POLICY IF EXISTS approvals_update ON agent_core.hitl_approvals;
CREATE POLICY approvals_update ON agent_core.hitl_approvals FOR UPDATE TO vaultbi_api USING (
    tenant_id = (SELECT agent_core.actor_tenant()) AND (SELECT agent_core.actor_role()) IN ('admin', 'compliance_officer')
) WITH CHECK (
    tenant_id = (SELECT agent_core.actor_tenant()) AND decided_by_user_id = (SELECT agent_core.actor_user())
    AND (SELECT agent_core.actor_role()) IN ('admin', 'compliance_officer')
);

ALTER TABLE agent_core.csv_export_audit ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_core.csv_export_audit FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS exports_read ON agent_core.csv_export_audit;
CREATE POLICY exports_read ON agent_core.csv_export_audit FOR SELECT TO vaultbi_api USING (
    tenant_id = (SELECT agent_core.actor_tenant())
    AND (user_id = (SELECT agent_core.actor_user()) OR (SELECT agent_core.actor_role()) = 'admin')
);
DROP POLICY IF EXISTS exports_write ON agent_core.csv_export_audit;
CREATE POLICY exports_write ON agent_core.csv_export_audit FOR INSERT TO vaultbi_api WITH CHECK (
    tenant_id = (SELECT agent_core.actor_tenant()) AND user_id = (SELECT agent_core.actor_user())
);

SET ROLE bi_view_owner;
CREATE OR REPLACE VIEW bi_views.v_bi_exec_kpis
WITH (security_invoker = false, security_barrier = true) AS
SELECT t.tenant_id, t.effective_date AS kpi_date, t.effective_date::timestamptz AS posted_at,
       t.currency, m.merchant_tier, COUNT(DISTINCT t.merchant_id) AS distinct_merchants,
       COUNT(*) FILTER (WHERE t.txn_type IN ('capture', 'sale') AND t.status = 'settled') AS settled_txn_count,
       COALESCE(SUM(t.gross_amount_minor) FILTER (WHERE t.txn_type IN ('capture', 'sale') AND t.status = 'settled'), 0) AS gpv_minor,
       COALESCE(SUM(t.acquirer_markup_minor) FILTER (WHERE t.txn_type IN ('capture', 'sale') AND t.status = 'settled'), 0) AS net_revenue_minor,
       COALESCE(SUM(t.gross_amount_minor) FILTER (WHERE t.txn_type = 'refund' AND t.status = 'settled'), 0) AS refund_minor,
       COUNT(DISTINCT pi.intent_id) FILTER (WHERE pi.auth_status = 'approved') AS approved_auth_count,
       COUNT(DISTINCT pi.intent_id) AS total_auth_count,
       MAX(c.minor_unit_exponent) AS minor_unit_exponent
FROM fintech_core.transactions t
JOIN fintech_core.payment_intents pi ON pi.intent_id = t.intent_id AND pi.tenant_id = t.tenant_id
JOIN fintech_core.merchants m ON m.merchant_id = t.merchant_id AND m.tenant_id = t.tenant_id
JOIN fintech_core.currencies c ON c.currency_code = t.currency
GROUP BY t.tenant_id, t.effective_date, t.currency, m.merchant_tier
HAVING COUNT(DISTINCT t.merchant_id) >= 5;
RESET ROLE;
