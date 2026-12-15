-- Passwords are optional for regular accounts created by Google sign-in.
ALTER TABLE auth_core.users ALTER COLUMN password_hash DROP NOT NULL;
DO $$ BEGIN
    ALTER TABLE auth_core.users ADD CONSTRAINT admin_password_required
        CHECK (role <> 'admin' OR password_hash IS NOT NULL);
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

CREATE TABLE IF NOT EXISTS auth_core.google_identities (
    user_id uuid PRIMARY KEY REFERENCES auth_core.users(user_id) ON DELETE CASCADE,
    google_subject text NOT NULL UNIQUE CHECK (char_length(google_subject) BETWEEN 1 AND 255),
    linked_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE auth_core.google_identities OWNER TO ledger_owner;
REVOKE ALL ON auth_core.google_identities FROM PUBLIC;
GRANT SELECT (user_id, google_subject), INSERT (user_id, google_subject)
    ON auth_core.google_identities TO vaultbi_api;

-- The runtime role can initialize a linked user's password once, without gaining
-- authority to replace passwords or write an administrator's password.
CREATE OR REPLACE FUNCTION auth_core.set_initial_google_password(
    p_user uuid, p_tenant uuid, p_subject text, p_hash text
) RETURNS boolean
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog
AS $$
    WITH updated AS (
        UPDATE auth_core.users AS u SET password_hash = p_hash
        WHERE u.user_id = p_user AND u.tenant_id = p_tenant
          AND u.is_active AND u.is_verified AND u.role <> 'admin'
          AND u.password_hash IS NULL AND p_hash LIKE '$argon2id$%'
          AND EXISTS (
              SELECT 1 FROM auth_core.google_identities AS g
              WHERE g.user_id = u.user_id AND g.google_subject = p_subject
          )
        RETURNING 1
    )
    SELECT EXISTS (SELECT 1 FROM updated);
$$;
ALTER FUNCTION auth_core.set_initial_google_password(uuid, uuid, text, text) OWNER TO ledger_owner;
REVOKE ALL ON FUNCTION auth_core.set_initial_google_password(uuid, uuid, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION auth_core.set_initial_google_password(uuid, uuid, text, text) TO vaultbi_api;
