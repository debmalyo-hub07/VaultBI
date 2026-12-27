"""Private sign-in challenges, shared request limits and administrator security history."""
import math
import uuid

import httpx

from app.auth.email_otp import EmailDeliveryError

from app.auth.security import constant_time_equals, generate_numeric_otp, hmac_sha256_hex
from app.auth.service import AuthServiceError, _create_session_tokens, _row_to_user


def reserve_shared(conn, key, limit, seconds):
    """Serialize by opaque bucket and persist attempts even if the request later fails."""
    conn.execute("DELETE FROM auth_core.request_budgets WHERE expires_at <= now()")
    conn.execute("INSERT INTO auth_core.request_budgets(key_hash) VALUES (%s) ON CONFLICT DO NOTHING", (key,))
    conn.execute("SELECT 1 FROM auth_core.request_budgets WHERE key_hash=%s FOR UPDATE", (key,))
    attempts, now = conn.execute(
        """SELECT ARRAY(SELECT t FROM unnest(attempts) AS t
                        WHERE t > statement_timestamp() - %s * interval '1 second' ORDER BY t),
                  statement_timestamp() FROM auth_core.request_budgets WHERE key_hash=%s""",
        (seconds, key),
    ).fetchone()
    retry = 0
    if len(attempts) >= limit:
        retry = max(1, math.ceil(seconds - (now - attempts[0]).total_seconds()))
    else:
        conn.execute("""UPDATE auth_core.request_budgets SET attempts=%s::timestamptz[],
                        expires_at=statement_timestamp()+%s * interval '1 second' WHERE key_hash=%s""",
                     (attempts + [now], seconds, key))
    conn.commit()
    return retry


def device_label(agent):
    return next((label for marker, label in [
        ("Edg/", "Edge"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"), ("Safari/", "Safari")
    ] if marker in agent), "Other browser")


def event(conn, user_id, name, device):
    conn.execute("DELETE FROM auth_core.admin_security_events WHERE occurred_at < now() - interval '30 days'")
    conn.execute("""INSERT INTO auth_core.admin_security_events(event_id,user_id,event,device)
                    VALUES (%s,%s,%s,%s)""", (uuid.uuid4(), user_id, name, device))


def deliver(sender, user, code, minutes):
    sender.send_otp(to_email=user.email, username=user.username, otp_code=code,
                    expires_minutes=minutes, admin_login=True)


def start(conn, settings, user, binding, device, sender):
    if not binding:
        raise AuthServiceError(400, "Enable cookies and reload the sign-in page.")
    challenge = uuid.uuid4()
    code = generate_numeric_otp()
    minutes = min(settings.otp_ttl_minutes, 5)
    proof = hmac_sha256_hex(settings.otp_hmac_secret, f"admin:{challenge}:{code}")
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 1))", (str(user.user_id),))
    conn.execute("DELETE FROM auth_core.admin_signins WHERE user_id=%s OR expires_at<=now()", (user.user_id,))
    conn.execute("""INSERT INTO auth_core.admin_signins VALUES
                    (%s,%s,%s,%s,clock_timestamp()+%s * interval '1 minute',%s)""",
                 (challenge, user.user_id, proof, binding, minutes, min(5, settings.otp_max_attempts)))
    deliver(sender, user, code, minutes)
    event(conn, user.user_id, "Password accepted · verification requested", device)
    return {"status": "verification_required", "challenge_id": str(challenge), "minutes": minutes}


def finish(conn, settings, challenge, code, binding, device, sender):
    error = AuthServiceError(401, "Code invalid or expired. Try again or restart sign-in.")
    # Take the user lock first, matching recovery and security-change triggers.
    owner = conn.execute(
        """SELECT u.user_id FROM auth_core.users u JOIN auth_core.admin_signins c USING(user_id)
           WHERE c.challenge_id=%s AND c.binding=%s AND u.tenant_id=%s FOR SHARE OF u""",
        (challenge, binding, settings.default_tenant_id),
    ).fetchone()
    if not owner:
        raise error
    row = conn.execute(
        """SELECT u.user_id,u.tenant_id,u.username,u.email,u.role,u.is_verified,u.is_active,u.admin_allowed,c.proof,c.remaining
           FROM auth_core.admin_signins c JOIN auth_core.users u USING(user_id)
           WHERE c.challenge_id=%s AND c.binding=%s AND c.remaining>0 AND c.expires_at>clock_timestamp()
           AND u.tenant_id=%s AND u.is_active AND u.is_verified AND u.admin_allowed AND u.role='admin'
           AND u.membership='approved'
           FOR UPDATE OF c""", (challenge, binding, settings.default_tenant_id),
    ).fetchone()
    if not row:
        raise error
    user = _row_to_user(row[:8])
    if not constant_time_equals(row[8], hmac_sha256_hex(settings.otp_hmac_secret, f"admin:{challenge}:{code}")):
        conn.execute("UPDATE auth_core.admin_signins SET remaining=remaining-1 WHERE challenge_id=%s", (challenge,))
        event(conn, user.user_id, "Sign-in code rejected", device)
        if row[9] == 1:
            event(conn, user.user_id, "Sign-in blocked - code limit reached", device)
        conn.commit()
        if row[9] == 1:
            try:
                sender.send_security_alert(to_email=user.email)
            except (EmailDeliveryError, httpx.HTTPError, ValueError):
                event(conn, user.user_id, "Security alert delivery failed", device)
                conn.commit()
        raise error
    conn.execute("DELETE FROM auth_core.admin_signins WHERE challenge_id=%s", (challenge,))
    tokens = _create_session_tokens(conn, user=user, settings=settings, portal="admin", browser_binding=binding)
    conn.execute("UPDATE auth_core.refresh_sessions SET device=%s WHERE session_id=%s", (device, tokens.session_id))
    event(conn, user.user_id, "Signed in", device)
    return tokens
