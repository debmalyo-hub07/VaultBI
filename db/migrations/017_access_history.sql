-- Existing users, sessions, roles and decisions are never rewritten.
ALTER TABLE auth_core.admin_access_events ADD COLUMN IF NOT EXISTS target_user_id uuid REFERENCES auth_core.users(user_id);
CREATE INDEX IF NOT EXISTS membership_timeline ON auth_core.membership_events(tenant_id, occurred_at DESC);
CREATE INDEX IF NOT EXISTS administrator_timeline ON auth_core.admin_access_events(tenant_id, occurred_at DESC);

-- Store a separate attempt and receipt. A failure stays visible after a retry.
CREATE TABLE IF NOT EXISTS auth_core.workspace_mail (
    attempt_id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    actor_id uuid REFERENCES auth_core.users(user_id),
    member_id uuid REFERENCES auth_core.users(user_id),
    recipient_id uuid REFERENCES auth_core.users(user_id),
    revision int,
    invitation_id uuid REFERENCES auth_core.workspace_invitations(invitation_id),
    kind text NOT NULL CHECK(kind IN ('invite','review','pending','approved','suspended','removed','declined')),
    retry_of uuid UNIQUE REFERENCES auth_core.workspace_mail(attempt_id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((kind='invite' AND invitation_id IS NOT NULL AND member_id IS NULL AND recipient_id IS NULL)
        OR (kind<>'invite' AND invitation_id IS NULL AND member_id IS NOT NULL AND recipient_id IS NOT NULL AND revision IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS auth_core.workspace_mail_results (
    attempt_id uuid PRIMARY KEY REFERENCES auth_core.workspace_mail(attempt_id),
    tenant_id uuid NOT NULL,
    outcome text NOT NULL CHECK(outcome IN ('submitted','failed','development')),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
ALTER TABLE auth_core.workspace_mail OWNER TO ledger_owner;
ALTER TABLE auth_core.workspace_mail_results OWNER TO ledger_owner;
CREATE INDEX IF NOT EXISTS mail_timeline ON auth_core.workspace_mail(tenant_id,created_at DESC);
REVOKE ALL ON auth_core.workspace_mail, auth_core.workspace_mail_results FROM PUBLIC;
GRANT INSERT, SELECT ON auth_core.workspace_mail, auth_core.workspace_mail_results TO vaultbi_api;
ALTER TABLE auth_core.workspace_mail ENABLE ROW LEVEL SECURITY;
ALTER TABLE auth_core.workspace_mail_results ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS mail_insert ON auth_core.workspace_mail;
CREATE POLICY mail_insert ON auth_core.workspace_mail FOR INSERT TO vaultbi_api
 WITH CHECK (tenant_id=agent_core.actor_tenant());
DROP POLICY IF EXISTS result_insert ON auth_core.workspace_mail_results;
CREATE POLICY result_insert ON auth_core.workspace_mail_results FOR INSERT TO vaultbi_api
 WITH CHECK (tenant_id=agent_core.actor_tenant());
DROP POLICY IF EXISTS mail_admin ON auth_core.workspace_mail;
CREATE POLICY mail_admin ON auth_core.workspace_mail FOR SELECT TO vaultbi_api
 USING (tenant_id=agent_core.actor_tenant() AND agent_core.actor_role()='admin');
DROP POLICY IF EXISTS result_admin ON auth_core.workspace_mail_results;
CREATE POLICY result_admin ON auth_core.workspace_mail_results FOR SELECT TO vaultbi_api
 USING (tenant_id=agent_core.actor_tenant() AND agent_core.actor_role()='admin');

-- FORCE RLS on membership_events also applies to the view owner.
DROP POLICY IF EXISTS history_reader ON auth_core.membership_events;
CREATE POLICY history_reader ON auth_core.membership_events FOR SELECT TO ledger_owner
 USING (tenant_id=NULLIF(current_setting('app.tenant_id',true),'')::uuid
        AND current_setting('app.user_role',true)='admin');

CREATE OR REPLACE VIEW auth_core.access_history WITH (security_barrier=true) AS
WITH events(tenant_id, event_key, occurred_at, category, action, actor_id, member_id,
            previous_value, new_value, reason, revision, invitation_email, retry_id) AS (
    SELECT tenant_id, 'membership/'||event_id, occurred_at, 'membership',
        CASE WHEN new_state='approved' AND previous_state='suspended' THEN 'Restored'
             WHEN new_state='approved' THEN 'Approved' WHEN new_state='pending' THEN 'Reopened'
             WHEN new_state='suspended' THEN 'Suspended' WHEN previous_state='pending' THEN 'Declined'
             ELSE 'Removed' END,
        actor_id, target_user_id, previous_state, new_state, reason, revision, NULL::text, NULL::uuid
      FROM auth_core.membership_events
    UNION ALL
    SELECT tenant_id, 'role/'||change_id, changed_at, 'role', 'Role changed', changed_by_user_id,
        target_user_id, old_role, new_role, NULL,NULL,NULL,NULL FROM auth_core.role_change_audit
    UNION ALL
    SELECT e.tenant_id,'admin/'||e.event_id,e.occurred_at,'administrator',
        CASE e.event WHEN 'admin_removed' THEN 'Administrator access removed'
             ELSE 'Administrator invitation '||e.event END,
        e.actor_id,coalesce(e.target_user_id,i.target_user_id),NULL,NULL,
        CASE WHEN e.event='issued' THEN i.reason END,NULL,i.email,NULL
      FROM auth_core.admin_access_events e LEFT JOIN auth_core.admin_invitations i
        ON i.invitation_id=e.invitation_id AND i.tenant_id=e.tenant_id
    UNION ALL
    SELECT i.tenant_id,'invite/'||i.invitation_id||'/'||v.kind,v.at,'invitation','Invitation '||v.kind,
        v.actor,i.accepted_by,NULL,NULL,NULL,NULL,i.email,NULL
      FROM auth_core.workspace_invitations i CROSS JOIN LATERAL (VALUES
        ('issued',i.created_at,i.issued_by),('accepted',i.accepted_at,i.accepted_by),
        ('revoked',i.revoked_at,i.revoked_by),
        ('expired',CASE WHEN i.expires_at<=now() AND i.revoked_at IS NULL AND i.accepted_at IS NULL
                        THEN i.expires_at END,NULL::uuid)
      ) AS v(kind,at,actor) WHERE v.at IS NOT NULL
    UNION ALL
    SELECT u.tenant_id,'security/'||s.event_id,s.occurred_at,'security',s.event,
        NULL,s.user_id,NULL,NULL,NULL,NULL,NULL,NULL
      FROM auth_core.admin_security_events s JOIN auth_core.users u ON u.user_id=s.user_id
    UNION ALL
    SELECT tenant_id,'password/'||event_id,occurred_at,'security',
        CASE operation WHEN 'change' THEN 'Password changed' ELSE 'Password reset' END,
        user_id,user_id,NULL,NULL,NULL,NULL,NULL,NULL FROM auth_core.password_events
    UNION ALL
    SELECT m.tenant_id,'mail/'||m.attempt_id,m.created_at,'notification',
        CASE WHEN m.retry_of IS NULL THEN 'Email ' ELSE 'Email retry ' END||m.kind,
        m.actor_id,m.member_id,NULL,coalesce(r.outcome,'unconfirmed'),NULL,m.revision,CASE WHEN m.kind='review' THEN recipient.username ELSE i.email END,
        CASE WHEN r.outcome='failed' AND NOT EXISTS
            (SELECT 1 FROM auth_core.workspace_mail n WHERE n.retry_of=m.attempt_id) THEN m.attempt_id END
      FROM auth_core.workspace_mail m LEFT JOIN auth_core.workspace_mail_results r
        ON r.attempt_id=m.attempt_id AND r.tenant_id=m.tenant_id
      LEFT JOIN auth_core.users recipient ON recipient.user_id=m.recipient_id AND recipient.tenant_id=m.tenant_id
      LEFT JOIN auth_core.workspace_invitations i ON i.invitation_id=m.invitation_id AND i.tenant_id=m.tenant_id
)
SELECT e.tenant_id,e.event_key,e.occurred_at,e.category,e.action,e.actor_id,e.member_id,
       a.username AS actor,u.username AS member,e.previous_value,e.new_value,e.reason,e.revision,
       CASE WHEN e.category='notification' AND e.member_id IS NOT NULL THEN e.invitation_email
            WHEN u.username IS NULL AND e.invitation_email IS NOT NULL
            THEN left(e.invitation_email,1)||'***@'||split_part(e.invitation_email,'@',2) END AS recipient,
       e.retry_id
FROM events e
LEFT JOIN auth_core.users a ON a.user_id=e.actor_id AND a.tenant_id=e.tenant_id
LEFT JOIN auth_core.users u ON u.user_id=e.member_id AND u.tenant_id=e.tenant_id
WHERE e.tenant_id=NULLIF(current_setting('app.tenant_id',true),'')::uuid
  AND current_setting('app.user_role',true)='admin'
  AND EXISTS (SELECT 1 FROM auth_core.users actor
      WHERE actor.user_id=NULLIF(current_setting('app.user_id',true),'')::uuid AND actor.tenant_id=e.tenant_id
      AND actor.role='admin' AND actor.admin_allowed AND actor.is_verified AND actor.is_active AND actor.membership='approved');
ALTER VIEW auth_core.access_history OWNER TO ledger_owner;
REVOKE ALL ON auth_core.access_history FROM PUBLIC;
GRANT SELECT ON auth_core.access_history TO vaultbi_api;
