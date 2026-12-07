ALTER TABLE agent_core.chat_threads
    ADD COLUMN IF NOT EXISTS context_generation bigint NOT NULL DEFAULT 0;
ALTER TABLE agent_core.chat_messages
    ADD COLUMN IF NOT EXISTS context_generation bigint NOT NULL DEFAULT 0;
ALTER TABLE agent_core.hitl_approvals
    ADD COLUMN IF NOT EXISTS context_generation bigint NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS analysis_context jsonb NOT NULL DEFAULT '{}'::jsonb;
GRANT UPDATE (context_generation) ON agent_core.chat_threads TO vaultbi_api;
CREATE INDEX IF NOT EXISTS idx_chat_messages_context
    ON agent_core.chat_messages (thread_id, context_generation, created_at DESC, message_id DESC);

CREATE TABLE IF NOT EXISTS agent_core.provider_checks (
    tenant_id uuid PRIMARY KEY,
    model text NOT NULL,
    checked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    latency_ms integer NOT NULL CHECK (latency_ms >= 0),
    failure_code text CHECK (failure_code IN ('credentials', 'invalid_plan', 'rate_limited', 'timeout', 'unavailable', 'sensitive_context'))
);
ALTER TABLE agent_core.provider_checks OWNER TO ledger_owner;
ALTER TABLE agent_core.provider_checks ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_core.provider_checks FORCE ROW LEVEL SECURITY;
REVOKE ALL ON agent_core.provider_checks FROM PUBLIC, bi_readonly_role, bi_exec_role;
GRANT SELECT, INSERT, UPDATE ON agent_core.provider_checks TO vaultbi_api;
DROP POLICY IF EXISTS provider_checks_select ON agent_core.provider_checks;
CREATE POLICY provider_checks_select ON agent_core.provider_checks FOR SELECT TO vaultbi_api
USING (tenant_id = (SELECT agent_core.actor_tenant()) AND (SELECT agent_core.actor_role()) = 'admin');
DROP POLICY IF EXISTS provider_checks_insert ON agent_core.provider_checks;
CREATE POLICY provider_checks_insert ON agent_core.provider_checks FOR INSERT TO vaultbi_api
WITH CHECK (tenant_id = (SELECT agent_core.actor_tenant()) AND (SELECT agent_core.actor_role()) = 'admin');
DROP POLICY IF EXISTS provider_checks_update ON agent_core.provider_checks;
CREATE POLICY provider_checks_update ON agent_core.provider_checks FOR UPDATE TO vaultbi_api
USING (tenant_id = (SELECT agent_core.actor_tenant()) AND (SELECT agent_core.actor_role()) = 'admin')
WITH CHECK (tenant_id = (SELECT agent_core.actor_tenant()) AND (SELECT agent_core.actor_role()) = 'admin');
