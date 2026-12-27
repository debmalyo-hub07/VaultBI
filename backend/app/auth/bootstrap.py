"""CLI bootstrap for initial admin creation and optional 4-role portfolio demo accounts."""

from __future__ import annotations

import argparse
import getpass
import os
import uuid

import psycopg

from app.auth.rbac import VALID_ROLES
from app.auth.security import hash_password
from app.config import Settings, get_settings
from app.db.connection import connect_direct


def upsert_verified_user(
    conn: psycopg.Connection,
    *,
    username: str,
    email: str,
    password: str,
    role: str,
    tenant_id: uuid.UUID,
) -> uuid.UUID:
    """Create or update a verified user with an explicit role (CLI/admin bootstrap only)."""
    if role not in VALID_ROLES:
        raise ValueError(f"Unsupported role: {role}")
    if len(password) < 10:
        raise ValueError("Password must be at least 10 characters long.")

    uid = uuid.uuid5(uuid.NAMESPACE_URL, f"fintech-bi-user:{tenant_id}:{username.lower()}")
    pw_hash = hash_password(password)
    with conn.transaction():
        row = conn.execute(
            """
            INSERT INTO auth_core.users (
                user_id, tenant_id, username, email, password_hash, role, is_verified, is_active, verified_at, admin_allowed, membership
            )
            VALUES (%s, %s, %s, %s, %s, %s, true, true, now(), %s, 'approved')
            ON CONFLICT (username_lower) DO UPDATE
                SET email = EXCLUDED.email,
                    password_hash = EXCLUDED.password_hash,
                    role = EXCLUDED.role,
                    is_verified = true,
                    is_active = true,
                    admin_allowed = EXCLUDED.admin_allowed,
                    verified_at = COALESCE(auth_core.users.verified_at, now())
                WHERE auth_core.users.tenant_id = EXCLUDED.tenant_id
                  AND auth_core.users.membership = 'approved'
            RETURNING user_id
            """,
            (uid, tenant_id, username, email.lower(), pw_hash, role, role == "admin"),
        ).fetchone()
        if row is None:
            raise ValueError("The bootstrap username belongs to a different tenant or lacks approved membership.")
        conn.execute(
            "UPDATE auth_core.refresh_sessions SET revoked_at = now() WHERE user_id = %s AND revoked_at IS NULL",
            (row[0],),
        )
    return row[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Bootstrap verified admin & optional demo RBAC users.")
    parser.add_argument("--username", default=os.getenv("BOOTSTRAP_ADMIN_USERNAME", "admin"))
    parser.add_argument("--email", default=os.getenv("BOOTSTRAP_ADMIN_EMAIL", "admin@fintech-bi.local"))
    parser.add_argument("--seed-demo", action="store_true", help="Also seed verified finance/compliance/exec demo users.")
    args = parser.parse_args(argv)

    settings: Settings = get_settings()
    if settings.app_env == "production":
        if args.seed_demo or args.email.lower().endswith("@fintech-bi.local"):
            parser.error("Production requires an explicit administrator email and forbids demo accounts.")
    admin_pw = os.getenv("BOOTSTRAP_ADMIN_PASSWORD", "").strip()
    if not admin_pw:
        admin_pw = getpass.getpass(f"Enter password for admin '{args.username}' (min 10 chars): ")

    with connect_direct() as conn, conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"admin-access:{settings.default_tenant_id}",))
        if conn.execute(
            "SELECT 1 FROM auth_core.users WHERE tenant_id = %s AND role = 'admin' AND admin_allowed LIMIT 1",
            (settings.default_tenant_id,),
        ).fetchone():
            parser.error("An administrator already exists. Use Admin Invitations in the portal.")
        upsert_verified_user(
            conn,
            username=args.username,
            email=args.email,
            password=admin_pw,
            role="admin",
            tenant_id=settings.default_tenant_id,
        )
        print("Verified administrator created.")

        if args.seed_demo:
            demo_pw = os.getenv("BOOTSTRAP_DEMO_PASSWORD", "").strip()
            if not demo_pw:
                demo_pw = getpass.getpass("Enter shared password for demo RBAC accounts (min 10 chars): ")
            for role_name in ("finance_analyst", "compliance_officer", "executive_viewer"):
                demo_user = f"demo_{role_name}"
                upsert_verified_user(
                    conn,
                    username=demo_user,
                    email=f"{demo_user}@fintech-bi.local",
                    password=demo_pw,
                    role=role_name,
                    tenant_id=settings.default_tenant_id,
                )
                print(f"Verified demo role created: {role_name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
