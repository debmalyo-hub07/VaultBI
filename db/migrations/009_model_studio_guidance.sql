CREATE TABLE IF NOT EXISTS agent_core.studio_sources (
    tenant_id uuid NOT NULL,
    source_id uuid NOT NULL,
    title text NOT NULL,
    publisher text NOT NULL,
    source_url text NOT NULL,
    edition text NOT NULL,
    permitted_use text NOT NULL,
    verified_on date NOT NULL,
    supports text NOT NULL,
    recorded_by uuid NOT NULL REFERENCES auth_core.users(user_id),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, source_id),
    UNIQUE (tenant_id, source_url, edition)
);
ALTER TABLE agent_core.studio_sources OWNER TO ledger_owner;
ALTER TABLE agent_core.studio_sources ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_core.studio_sources FORCE ROW LEVEL SECURITY;
REVOKE ALL ON agent_core.studio_sources FROM PUBLIC;
GRANT SELECT, INSERT ON agent_core.studio_sources TO vaultbi_api;
DROP POLICY IF EXISTS studio_sources_admin ON agent_core.studio_sources;
CREATE POLICY studio_sources_admin ON agent_core.studio_sources TO vaultbi_api
USING (tenant_id = (SELECT agent_core.actor_tenant()) AND (SELECT agent_core.actor_role()) = 'admin')
WITH CHECK (tenant_id = (SELECT agent_core.actor_tenant()) AND (SELECT agent_core.actor_role()) = 'admin'
            AND recorded_by = (SELECT agent_core.actor_user()));

CREATE TABLE IF NOT EXISTS agent_core.studio_guidance (
    tenant_id uuid NOT NULL,
    guidance_id uuid NOT NULL,
    revision integer NOT NULL DEFAULT 1 CHECK (revision > 0),
    state text NOT NULL DEFAULT 'draft' CHECK (state IN ('draft', 'evaluated', 'published', 'retired')),
    title text NOT NULL,
    question_pattern text NOT NULL,
    instruction text NOT NULL,
    feedback text NOT NULL DEFAULT '',
    fixture_id text NOT NULL,
    sql_template text NOT NULL,
    allowed_roles text[] NOT NULL CHECK (cardinality(allowed_roles) BETWEEN 1 AND 4),
    source_id uuid,
    evaluation jsonb,
    evaluated_at timestamptz,
    evaluated_by uuid REFERENCES auth_core.users(user_id),
    published_at timestamptz,
    published_by uuid REFERENCES auth_core.users(user_id),
    created_by uuid NOT NULL REFERENCES auth_core.users(user_id),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, guidance_id),
    FOREIGN KEY (tenant_id, source_id) REFERENCES agent_core.studio_sources(tenant_id, source_id),
    CHECK (state NOT IN ('published', 'retired') OR (published_at IS NOT NULL AND published_by IS NOT NULL))
);
ALTER TABLE agent_core.studio_guidance OWNER TO ledger_owner;
ALTER TABLE agent_core.studio_guidance ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_core.studio_guidance FORCE ROW LEVEL SECURITY;
REVOKE ALL ON agent_core.studio_guidance FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE ON agent_core.studio_guidance TO vaultbi_api;
DROP POLICY IF EXISTS studio_guidance_admin ON agent_core.studio_guidance;
CREATE POLICY studio_guidance_admin ON agent_core.studio_guidance TO vaultbi_api
USING (tenant_id = (SELECT agent_core.actor_tenant()) AND (SELECT agent_core.actor_role()) = 'admin')
WITH CHECK (tenant_id = (SELECT agent_core.actor_tenant()) AND (SELECT agent_core.actor_role()) = 'admin');

-- Keep private evaluation details and feedback out of planner-readable records.
CREATE TABLE IF NOT EXISTS agent_core.studio_published_guidance (
    tenant_id uuid NOT NULL,
    guidance_id uuid NOT NULL,
    question_pattern text NOT NULL,
    instruction text NOT NULL,
    target_view text NOT NULL,
    allowed_roles text[] NOT NULL,
    published_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, guidance_id),
    FOREIGN KEY (tenant_id, guidance_id) REFERENCES agent_core.studio_guidance(tenant_id, guidance_id)
);
ALTER TABLE agent_core.studio_published_guidance OWNER TO ledger_owner;
ALTER TABLE agent_core.studio_published_guidance ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_core.studio_published_guidance FORCE ROW LEVEL SECURITY;
REVOKE ALL ON agent_core.studio_published_guidance FROM PUBLIC;
GRANT SELECT, INSERT, DELETE ON agent_core.studio_published_guidance TO vaultbi_api;
DROP POLICY IF EXISTS studio_published_read ON agent_core.studio_published_guidance;
CREATE POLICY studio_published_read ON agent_core.studio_published_guidance FOR SELECT TO vaultbi_api
USING (tenant_id = (SELECT agent_core.actor_tenant()) AND (SELECT agent_core.actor_role()) = ANY(allowed_roles));
DROP POLICY IF EXISTS studio_published_admin ON agent_core.studio_published_guidance;
CREATE POLICY studio_published_admin ON agent_core.studio_published_guidance TO vaultbi_api
USING (tenant_id = (SELECT agent_core.actor_tenant()) AND (SELECT agent_core.actor_role()) = 'admin')
WITH CHECK (tenant_id = (SELECT agent_core.actor_tenant()) AND (SELECT agent_core.actor_role()) = 'admin');
