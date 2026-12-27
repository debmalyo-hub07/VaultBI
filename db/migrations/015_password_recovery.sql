CREATE TABLE IF NOT EXISTS auth_core.password_recovery (
    user_id uuid PRIMARY KEY REFERENCES auth_core.users(user_id) ON DELETE CASCADE,
    proof text NOT NULL,
    expires_at timestamptz NOT NULL,
    remaining int NOT NULL CHECK (remaining BETWEEN 0 AND 5)
);
ALTER TABLE auth_core.password_recovery OWNER TO ledger_owner;
REVOKE ALL ON auth_core.password_recovery FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON auth_core.password_recovery TO vaultbi_api;

CREATE TABLE IF NOT EXISTS auth_core.password_events (
    event_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    user_id uuid NOT NULL,
    operation text NOT NULL CHECK (operation IN ('reset','change')),
    occurred_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE auth_core.password_events OWNER TO ledger_owner;
REVOKE ALL ON auth_core.password_events FROM PUBLIC, vaultbi_api;

CREATE OR REPLACE FUNCTION auth_core.cancel_recovery()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
    DELETE FROM auth_core.password_recovery WHERE user_id=OLD.user_id;
    RETURN NEW;
END $$;
ALTER FUNCTION auth_core.cancel_recovery() OWNER TO ledger_owner;
REVOKE ALL ON FUNCTION auth_core.cancel_recovery() FROM PUBLIC;
CREATE OR REPLACE TRIGGER cancel_recovery AFTER UPDATE OF
    password_hash, email, tenant_id, role, admin_allowed, is_active, is_verified, membership
    ON auth_core.users FOR EACH ROW EXECUTE FUNCTION auth_core.cancel_recovery();

-- Keep direct password UPDATE privileges out of the runtime role.
CREATE OR REPLACE FUNCTION auth_core.rotate_password(
    uid uuid, tenant uuid, old_hash text, new_hash text, sid uuid, digest text
) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    privileged boolean;
BEGIN
    SELECT u.role='admin' INTO privileged FROM auth_core.users u
      WHERE u.user_id=uid AND u.tenant_id=tenant AND u.is_active AND u.is_verified
        AND u.membership='approved' AND u.admin_allowed=(u.role='admin')
        AND u.password_hash=old_hash AND new_hash LIKE '$argon2id$%' FOR UPDATE;
    IF NOT FOUND THEN RETURN false; END IF;
    IF sid IS NULL THEN
        IF privileged OR NOT EXISTS (
            SELECT 1 FROM auth_core.password_recovery WHERE user_id=uid AND proof=digest
            AND remaining>0 AND expires_at>clock_timestamp() FOR UPDATE
        ) THEN RETURN false; END IF;
    ELSE
        PERFORM 1 FROM auth_core.refresh_sessions WHERE session_id=sid AND user_id=uid
          AND portal=CASE WHEN privileged THEN 'admin' ELSE 'user' END
          AND revoked_at IS NULL AND expires_at>clock_timestamp() FOR UPDATE;
        IF NOT FOUND THEN RETURN false; END IF;
    END IF;
    UPDATE auth_core.users SET password_hash=new_hash WHERE user_id=uid;
    UPDATE auth_core.refresh_sessions SET revoked_at=now() WHERE user_id=uid AND revoked_at IS NULL;
    UPDATE auth_core.admin_invitations SET revoked_at=now()
      WHERE tenant_id=tenant AND (issued_by=uid OR target_user_id=uid)
        AND accepted_at IS NULL AND revoked_at IS NULL;
    INSERT INTO auth_core.password_events(tenant_id,user_id,operation)
      VALUES(tenant,uid,CASE WHEN sid IS NULL THEN 'reset' ELSE 'change' END);
    RETURN true;
END $$;
ALTER FUNCTION auth_core.rotate_password(uuid,uuid,text,text,uuid,text) OWNER TO ledger_owner;
REVOKE ALL ON FUNCTION auth_core.rotate_password(uuid,uuid,text,text,uuid,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION auth_core.rotate_password(uuid,uuid,text,text,uuid,text) TO vaultbi_api;
