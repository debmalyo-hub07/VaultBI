-- The invited mailbox must still be verified and the member approved separately.
CREATE TABLE IF NOT EXISTS auth_core.workspace_invitations (
    invitation_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    email text NOT NULL CHECK (email = lower(trim(email))),
    retired boolean NOT NULL DEFAULT false,
    issued_by uuid NOT NULL REFERENCES auth_core.users(user_id),
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL DEFAULT now() + interval '48 hours',
    revoked_at timestamptz,
    revoked_by uuid REFERENCES auth_core.users(user_id),
    accepted_at timestamptz,
    accepted_by uuid REFERENCES auth_core.users(user_id),
    CHECK (accepted_at IS NULL OR revoked_at IS NULL),
    CHECK ((accepted_at IS NULL) = (accepted_by IS NULL)),
    CHECK ((revoked_at IS NULL) = (revoked_by IS NULL))
);
ALTER TABLE auth_core.workspace_invitations OWNER TO ledger_owner;
CREATE UNIQUE INDEX IF NOT EXISTS one_workspace_invitation
 ON auth_core.workspace_invitations(tenant_id,email) WHERE accepted_at IS NULL AND revoked_at IS NULL AND NOT retired;
CREATE INDEX IF NOT EXISTS workspace_invitation_history ON auth_core.workspace_invitations(tenant_id,created_at DESC);
REVOKE ALL ON auth_core.workspace_invitations FROM PUBLIC;
ALTER TABLE auth_core.workspace_invitations ENABLE ROW LEVEL SECURITY;
GRANT SELECT, INSERT (tenant_id,email,issued_by), UPDATE (revoked_at,revoked_by,retired)
 ON auth_core.workspace_invitations TO vaultbi_api;
DROP POLICY IF EXISTS manage_workspace_invites ON auth_core.workspace_invitations;
CREATE POLICY manage_workspace_invites ON auth_core.workspace_invitations TO vaultbi_api
 USING (tenant_id=agent_core.actor_tenant() AND agent_core.actor_role()='admin')
 WITH CHECK (tenant_id=agent_core.actor_tenant() AND agent_core.actor_role()='admin'
    AND (retired OR coalesce(revoked_by,issued_by)=agent_core.actor_user()));

-- Unauthenticated registration needs an eligibility check, never the invitation directory.
CREATE OR REPLACE FUNCTION auth_core.match_workspace_invite(tenant uuid, address text, member uuid)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE
    invitation uuid;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(tenant::text || lower(address), 0));
    SELECT i.invitation_id INTO invitation FROM auth_core.workspace_invitations i
      JOIN auth_core.users a ON a.user_id=i.issued_by AND a.tenant_id=i.tenant_id
      WHERE i.tenant_id=tenant AND i.email=lower(address) AND i.accepted_at IS NULL
        AND NOT i.retired AND i.revoked_at IS NULL AND i.expires_at>clock_timestamp()
        AND a.is_active AND a.is_verified AND a.admin_allowed AND a.role='admin' AND a.membership='approved'
      FOR UPDATE OF i;
    IF NOT FOUND THEN RETURN false; END IF;
    IF member IS NOT NULL THEN
        UPDATE auth_core.workspace_invitations SET accepted_at=clock_timestamp(), accepted_by=member
          WHERE invitation_id=invitation AND expires_at>clock_timestamp()
            AND EXISTS (SELECT 1 FROM auth_core.users u WHERE u.user_id=member AND u.tenant_id=tenant
              AND u.email_lower=lower(address) AND u.is_verified AND u.is_active AND u.membership='pending'
              AND u.role='executive_viewer' AND NOT u.admin_allowed);
        RETURN FOUND;
    END IF;
    RETURN true;
END $$;
ALTER FUNCTION auth_core.match_workspace_invite(uuid,text,uuid) OWNER TO ledger_owner;
REVOKE ALL ON FUNCTION auth_core.match_workspace_invite(uuid,text,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION auth_core.match_workspace_invite(uuid,text,uuid) TO vaultbi_api;

-- An issuer losing access must not leave invitations that revive on restoration.
CREATE OR REPLACE FUNCTION auth_core.retire_issuer_invitations()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
    UPDATE auth_core.workspace_invitations SET revoked_at=clock_timestamp(), revoked_by=OLD.user_id
      WHERE issued_by=OLD.user_id AND tenant_id=OLD.tenant_id AND NOT retired
        AND accepted_at IS NULL AND revoked_at IS NULL AND expires_at>clock_timestamp();
    RETURN NEW;
END $$;
ALTER FUNCTION auth_core.retire_issuer_invitations() OWNER TO ledger_owner;
REVOKE ALL ON FUNCTION auth_core.retire_issuer_invitations() FROM PUBLIC;
CREATE OR REPLACE TRIGGER retire_issuer_invitations AFTER UPDATE ON auth_core.users
 FOR EACH ROW WHEN (OLD.role='admin' AND
 (OLD.role,OLD.tenant_id,OLD.is_verified,OLD.is_active,OLD.admin_allowed,OLD.membership,OLD.email,OLD.password_hash)
 IS DISTINCT FROM
 (NEW.role,NEW.tenant_id,NEW.is_verified,NEW.is_active,NEW.admin_allowed,NEW.membership,NEW.email,NEW.password_hash))
 EXECUTE FUNCTION auth_core.retire_issuer_invitations();
