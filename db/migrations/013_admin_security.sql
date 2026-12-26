CREATE TABLE IF NOT EXISTS auth_core.request_budgets (
    key_hash text PRIMARY KEY,
    attempts timestamptz[] NOT NULL DEFAULT '{}',
    expires_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_budget_expiry ON auth_core.request_budgets(expires_at);
CREATE TABLE IF NOT EXISTS auth_core.admin_signins (
    challenge_id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES auth_core.users(user_id) ON DELETE CASCADE,
    proof text NOT NULL,
    binding text NOT NULL,
    expires_at timestamptz NOT NULL,
    remaining integer NOT NULL CHECK (remaining >= 0)
);
CREATE INDEX IF NOT EXISTS idx_admin_challenge_user ON auth_core.admin_signins(user_id);
CREATE INDEX IF NOT EXISTS idx_admin_challenge_expiry ON auth_core.admin_signins(expires_at);
CREATE TABLE IF NOT EXISTS auth_core.admin_security_events (
    event_id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES auth_core.users(user_id) ON DELETE CASCADE,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    event text NOT NULL,
    device text NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_admin_security_user ON auth_core.admin_security_events(user_id, occurred_at DESC);
CREATE INDEX IF NOT EXISTS idx_security_expiry ON auth_core.admin_security_events(occurred_at);
ALTER TABLE auth_core.refresh_sessions ADD COLUMN IF NOT EXISTS device text;
ALTER TABLE auth_core.request_budgets OWNER TO ledger_owner;
ALTER TABLE auth_core.admin_signins OWNER TO ledger_owner;
ALTER TABLE auth_core.admin_security_events OWNER TO ledger_owner;
GRANT SELECT, INSERT, UPDATE, DELETE ON auth_core.request_budgets, auth_core.admin_signins TO vaultbi_api;
GRANT SELECT, INSERT, DELETE ON auth_core.admin_security_events TO vaultbi_api;
GRANT UPDATE (device) ON auth_core.refresh_sessions TO vaultbi_api;

-- A challenge issued before an account change must not become valid again
-- when an operator restores access. Profile-only edits leave codes intact.
CREATE OR REPLACE FUNCTION auth_core.cancel_pending_signins()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    DELETE FROM auth_core.admin_signins WHERE user_id = OLD.user_id;
    RETURN NEW;
END
$$;
ALTER FUNCTION auth_core.cancel_pending_signins() OWNER TO ledger_owner;
REVOKE ALL ON FUNCTION auth_core.cancel_pending_signins() FROM PUBLIC;
CREATE OR REPLACE TRIGGER cancel_pending_signins
AFTER UPDATE ON auth_core.users FOR EACH ROW
WHEN ((OLD.tenant_id, OLD.email, OLD.password_hash, OLD.role, OLD.admin_allowed, OLD.is_active, OLD.is_verified)
      IS DISTINCT FROM
      (NEW.tenant_id, NEW.email, NEW.password_hash, NEW.role, NEW.admin_allowed, NEW.is_active, NEW.is_verified))
EXECUTE FUNCTION auth_core.cancel_pending_signins();
