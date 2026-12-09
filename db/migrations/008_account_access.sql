-- Bind admin access to an explicit account and preserve existing verified admins.
ALTER TABLE auth_core.users
    ADD COLUMN IF NOT EXISTS display_name text CHECK (char_length(display_name) BETWEEN 1 AND 80);
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'auth_core' AND table_name = 'users' AND column_name = 'admin_allowed'
    ) THEN
        ALTER TABLE auth_core.users ADD COLUMN admin_allowed boolean NOT NULL DEFAULT false;
        UPDATE auth_core.users SET admin_allowed = true WHERE role = 'admin' AND is_verified AND is_active;
    END IF;
END $$;
GRANT UPDATE (display_name, admin_allowed) ON auth_core.users TO vaultbi_api;

ALTER TABLE auth_core.refresh_sessions
    ADD COLUMN IF NOT EXISTS previous_token_hmac char(64),
    ADD COLUMN IF NOT EXISTS previous_token_until timestamptz,
    ADD COLUMN IF NOT EXISTS browser_binding char(64);
CREATE INDEX IF NOT EXISTS idx_refresh_previous_token
    ON auth_core.refresh_sessions (previous_token_hmac) WHERE previous_token_hmac IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_refresh_browser_binding
    ON auth_core.refresh_sessions (browser_binding) WHERE revoked_at IS NULL AND browser_binding IS NOT NULL;
GRANT UPDATE (expires_at, previous_token_hmac, previous_token_until, browser_binding)
    ON auth_core.refresh_sessions TO vaultbi_api;

CREATE TABLE IF NOT EXISTS auth_core.admin_invitations (
    invitation_id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    target_user_id uuid REFERENCES auth_core.users(user_id),
    email text NOT NULL,
    display_name text CHECK (char_length(display_name) BETWEEN 1 AND 80),
    issued_by uuid NOT NULL REFERENCES auth_core.users(user_id),
    reason text NOT NULL CHECK (char_length(reason) BETWEEN 1 AND 280),
    secret_hmac char(64) NOT NULL UNIQUE,
    issued_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    failed_attempts smallint NOT NULL DEFAULT 0,
    revoked_at timestamptz,
    accepted_at timestamptz
);
ALTER TABLE auth_core.admin_invitations OWNER TO ledger_owner;
CREATE INDEX IF NOT EXISTS idx_admin_invitations_tenant
    ON auth_core.admin_invitations (tenant_id, issued_at DESC);
CREATE TABLE IF NOT EXISTS auth_core.admin_access_events (
    event_id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    invitation_id uuid REFERENCES auth_core.admin_invitations(invitation_id),
    actor_id uuid NOT NULL REFERENCES auth_core.users(user_id),
    event text NOT NULL CHECK (event IN ('issued', 'revoked', 'accepted', 'admin_removed')),
    occurred_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE auth_core.admin_access_events OWNER TO ledger_owner;
REVOKE ALL ON auth_core.admin_invitations, auth_core.admin_access_events FROM PUBLIC;
GRANT SELECT, INSERT ON auth_core.admin_invitations TO vaultbi_api;
GRANT UPDATE (failed_attempts, revoked_at, accepted_at) ON auth_core.admin_invitations TO vaultbi_api;
GRANT INSERT ON auth_core.admin_access_events TO vaultbi_api;
