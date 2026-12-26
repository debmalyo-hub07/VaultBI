"""Operator-only password recovery for one existing, verified administrator."""
import getpass
import uuid

from app.auth.admin_security import event
from app.auth.security import hash_password, verify_password
from app.config import get_settings
from app.db.connection import connect_direct


def recover(conn, tenant_id, user_id, password):
    if not 14 <= len(password) <= 128 or not password.strip():
        raise ValueError("Choose a password of 14 to 128 characters.")
    with conn.transaction():
        row = conn.execute(
            """SELECT password_hash FROM auth_core.users WHERE tenant_id=%s AND user_id=%s
               AND role='admin' AND admin_allowed AND is_active AND is_verified FOR UPDATE""",
            (tenant_id, user_id),
        ).fetchone()
        if not row:
            raise ValueError("No eligible administrator in this workspace.")
        if row[0] and verify_password(password, row[0]):
            raise ValueError("Choose a different password.")
        conn.execute("UPDATE auth_core.users SET password_hash=%s WHERE user_id=%s", (hash_password(password), user_id))
        conn.execute("UPDATE auth_core.refresh_sessions SET revoked_at=now() WHERE user_id=%s AND revoked_at IS NULL",
                     (user_id,))
        conn.execute("DELETE FROM auth_core.admin_signins WHERE user_id=%s", (user_id,))
        conn.execute("""UPDATE auth_core.admin_invitations SET revoked_at=now() WHERE tenant_id=%s
                        AND (issued_by=%s OR target_user_id=%s) AND accepted_at IS NULL AND revoked_at IS NULL""",
                     (tenant_id, user_id, user_id))
        event(conn, user_id, "Password recovery · all sessions ended", "Operator")


def main():
    settings = get_settings()
    user_id = uuid.UUID(input("Verified administrator UUID: ").strip())
    password = getpass.getpass("New password (14–128 characters): ")
    if password != getpass.getpass("Confirm new password: "):
        raise ValueError("Passwords do not match.")
    with connect_direct() as conn:
        recover(conn, settings.default_tenant_id, user_id, password)
    print("Password changed. All sessions, pending sign-ins and outstanding invitations for this account were revoked.")


if __name__ == "__main__":
    main()
