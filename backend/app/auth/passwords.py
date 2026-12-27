"""Member recovery and signed-in password changes."""
import logging

import httpx

from app.auth.admin_security import reserve_shared
from app.auth.email_otp import EmailDeliveryError
from app.auth.security import constant_time_equals, generate_numeric_otp, hash_password, hmac_sha256_hex, verify_password
from app.auth.service import AuthServiceError

logger = logging.getLogger(__name__)
INVALID = "This recovery code is invalid or expired. Request a new code if needed."


def _limit(conn, settings, purpose, identifier, maximum):
    key = hmac_sha256_hex(settings.otp_hmac_secret, f"{purpose}:{settings.default_tenant_id}:{identifier}")
    return reserve_shared(conn, key, maximum, 600)


def _member(conn, tenant, email):
    return conn.execute(
        """SELECT user_id, email, username, password_hash FROM auth_core.users
           WHERE tenant_id=%s AND email_lower=lower(%s) AND is_verified AND is_active
           AND membership='approved' AND role <> 'admin' AND NOT admin_allowed
           AND password_hash IS NOT NULL FOR UPDATE""", (tenant, email),
    ).fetchone()


def _proof(settings, uid, code):
    return hmac_sha256_hex(settings.otp_hmac_secret, f"password-reset:{settings.default_tenant_id}:{uid}:{code}")


def _deliver(method, **kwargs):
    try:
        method(**kwargs)
    except (EmailDeliveryError, httpx.HTTPError):
        logger.warning("Password email delivery failed")


def request_code(conn, settings, email, sender, tasks):
    email = email.strip().lower()
    if _limit(conn, settings, "recover", email, 5):
        return
    with conn.transaction():
        member = _member(conn, settings.default_tenant_id, email)
        if not member:
            return
        uid, address, username, _ = member
        code = generate_numeric_otp(8)
        minutes = min(settings.otp_ttl_minutes, 10)
        conn.execute(
            """INSERT INTO auth_core.password_recovery(user_id,proof,expires_at,remaining)
               VALUES (%s,%s,clock_timestamp()+make_interval(mins=>%s),%s)
               ON CONFLICT (user_id) DO UPDATE SET proof=excluded.proof,
               expires_at=excluded.expires_at, remaining=excluded.remaining""",
            (uid, _proof(settings, uid, code), minutes, min(settings.otp_max_attempts, 5)),
        )
    tasks.add_task(_deliver, sender.send_otp, to_email=address, username=username,
                   otp_code=code, expires_minutes=minutes, recovery=True)


def _rotate(conn, tenant, uid, previous, password, *, sid=None, proof=None):
    if len(password.strip()) < 10 or verify_password(password, previous):
        raise AuthServiceError(422, "Use a different password with at least 10 characters excluding outer spaces.")
    updated = conn.execute(
        "SELECT auth_core.rotate_password(%s,%s,%s,%s,%s,%s)",
        (uid, tenant, previous, hash_password(password), sid, proof),
    ).fetchone()[0]
    if not updated:
        raise AuthServiceError(400, INVALID if sid is None else "Sign in again to change your password.")


def reset(conn, settings, email, code, password, sender, tasks):
    email = email.strip().lower()
    tenant = settings.default_tenant_id
    if _limit(conn, settings, "reset", email, 15):
        raise AuthServiceError(429, "Too many attempts. Try again in ten minutes.")
    with conn.transaction():
        member = _member(conn, tenant, email)
        if not member:
            raise AuthServiceError(400, INVALID)
        uid, address, _, previous = member
        row = conn.execute(
            """SELECT proof FROM auth_core.password_recovery WHERE user_id=%s
               AND remaining>0 AND expires_at>clock_timestamp() FOR UPDATE""", (uid,),
        ).fetchone()
        proof = _proof(settings, uid, code)
        if not row:
            raise AuthServiceError(400, INVALID)
        matched = constant_time_equals(row[0], proof)
        if matched:
            _rotate(conn, tenant, uid, previous, password, proof=proof)
        else:
            conn.execute("UPDATE auth_core.password_recovery SET remaining=remaining-1 WHERE user_id=%s", (uid,))
    # Commit the failed attempt before returning an error.
    if not matched:
        raise AuthServiceError(400, INVALID)
    tasks.add_task(_deliver, sender.send_password_changed, to_email=address)


def change(conn, settings, actor, sid, current, password, sender, tasks):
    if not sid:
        raise AuthServiceError(401, "Sign in again.")
    if _limit(conn, settings, "password-change", actor.user_id, 5):
        raise AuthServiceError(429, "Too many attempts. Try again in ten minutes.")
    with conn.transaction():
        row = conn.execute(
            """SELECT password_hash,email FROM auth_core.users WHERE user_id=%s AND tenant_id=%s
               AND is_active AND is_verified AND membership='approved' AND role=%s FOR UPDATE""",
            (actor.user_id, actor.tenant_id, actor.role),
        ).fetchone()
        if not row or not row[0] or not verify_password(current, row[0]):
            raise AuthServiceError(403, "Current password confirmation failed.")
        _rotate(conn, actor.tenant_id, actor.user_id, row[0], password, sid=sid)
    tasks.add_task(_deliver, sender.send_password_changed, to_email=row[1])
