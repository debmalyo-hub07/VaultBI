CREATE TABLE IF NOT EXISTS auth_core.role_change_approvals (
    tenant_id uuid NOT NULL,
    actor_id uuid NOT NULL REFERENCES auth_core.users(user_id),
    challenge_id uuid NOT NULL UNIQUE,
    session_id uuid NOT NULL REFERENCES auth_core.refresh_sessions(session_id) ON DELETE CASCADE,
    target_user_id uuid NOT NULL REFERENCES auth_core.users(user_id),
    expected_role text NOT NULL CHECK (expected_role IN ('executive_viewer', 'finance_analyst', 'compliance_officer')),
    new_role text NOT NULL CHECK (new_role IN ('executive_viewer', 'finance_analyst', 'compliance_officer')),
    code_hmac char(64) NOT NULL,
    issued_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    attempts smallint NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 5),
    consumed_at timestamptz,
    PRIMARY KEY (tenant_id, actor_id),
    CHECK (actor_id <> target_user_id AND expected_role <> new_role AND expires_at > issued_at)
);
ALTER TABLE auth_core.role_change_approvals OWNER TO ledger_owner;
ALTER TABLE auth_core.role_change_approvals ENABLE ROW LEVEL SECURITY;
ALTER TABLE auth_core.role_change_approvals FORCE ROW LEVEL SECURITY;
REVOKE ALL ON auth_core.role_change_approvals FROM PUBLIC;
GRANT SELECT, INSERT ON auth_core.role_change_approvals TO vaultbi_api;
GRANT UPDATE (challenge_id, session_id, target_user_id, expected_role, new_role,
              code_hmac, issued_at, expires_at, attempts, consumed_at)
    ON auth_core.role_change_approvals TO vaultbi_api;
CREATE INDEX IF NOT EXISTS idx_role_change_approvals_session
    ON auth_core.role_change_approvals (session_id);
DROP POLICY IF EXISTS role_change_approval_owner ON auth_core.role_change_approvals;
CREATE POLICY role_change_approval_owner ON auth_core.role_change_approvals TO vaultbi_api
USING (tenant_id = (SELECT agent_core.actor_tenant()) AND actor_id = (SELECT agent_core.actor_user())
       AND (SELECT agent_core.actor_role()) = 'admin')
WITH CHECK (tenant_id = (SELECT agent_core.actor_tenant()) AND actor_id = (SELECT agent_core.actor_user())
            AND (SELECT agent_core.actor_role()) = 'admin');
