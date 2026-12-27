-- Backfill only once. Replaying migrations must never approve newer signups.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                   WHERE table_schema='auth_core' AND table_name='users' AND column_name='membership') THEN
        ALTER TABLE auth_core.users ADD COLUMN membership text NOT NULL DEFAULT 'pending'
            CHECK (membership IN ('pending', 'approved', 'suspended', 'removed'));
        UPDATE auth_core.users SET membership='approved' WHERE is_verified;
    END IF;
END $$;

ALTER TABLE auth_core.users ADD COLUMN IF NOT EXISTS membership_revision integer NOT NULL DEFAULT 0;
GRANT UPDATE (membership, membership_revision) ON auth_core.users TO vaultbi_api;

-- Bind role approvals to the membership that existed when the code was issued.
ALTER TABLE auth_core.role_change_approvals ADD COLUMN IF NOT EXISTS membership_revision integer NOT NULL DEFAULT 0;
GRANT UPDATE (membership_revision) ON auth_core.role_change_approvals TO vaultbi_api;

CREATE TABLE IF NOT EXISTS auth_core.membership_events (
    event_id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    target_user_id uuid NOT NULL REFERENCES auth_core.users(user_id),
    actor_id uuid NOT NULL REFERENCES auth_core.users(user_id),
    previous_state text NOT NULL,
    new_state text NOT NULL,
    revision integer NOT NULL,
    reason text NOT NULL CHECK (char_length(reason) BETWEEN 1 AND 280),
    occurred_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (target_user_id, revision),
    CHECK (actor_id <> target_user_id AND previous_state <> new_state)
);
ALTER TABLE auth_core.membership_events OWNER TO ledger_owner;
ALTER TABLE auth_core.membership_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE auth_core.membership_events FORCE ROW LEVEL SECURITY;
REVOKE ALL ON auth_core.membership_events FROM PUBLIC;
GRANT INSERT ON auth_core.membership_events TO vaultbi_api;
DROP POLICY IF EXISTS membership_event_writer ON auth_core.membership_events;
CREATE POLICY membership_event_writer ON auth_core.membership_events FOR INSERT TO vaultbi_api
WITH CHECK (tenant_id = (SELECT agent_core.actor_tenant()) AND actor_id = (SELECT agent_core.actor_user())
    AND (SELECT agent_core.actor_role()) = 'admin');
