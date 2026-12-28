"""Neon PostgreSQL 18 connection helpers (direct for DDL, pooler with prepare_threshold=None)."""

from __future__ import annotations

import os
import uuid
from contextlib import contextmanager
from typing import Iterator

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg_pool import ConnectionPool

from app.environment import load_project_environment

load_project_environment()

DEFAULT_SEARCH_PATH = "bi_views, fintech_core, public"
BI_SEARCH_PATH = "bi_views, public"


class ActorPermissionChanged(Exception):
    """The authenticated account no longer has the role used for this operation."""


def _lock_and_bind_actor(conn: psycopg.Connection, tenant_id: uuid.UUID, user_id: uuid.UUID, user_role: str) -> None:
    user = conn.execute(
        """
        WITH actor AS MATERIALIZED (
            SELECT tenant_id, user_id, role FROM auth_core.users
            WHERE user_id = %s AND tenant_id = %s AND role = %s AND is_active AND is_verified
              AND membership = 'approved'
              AND (role <> 'admin' OR admin_allowed)
            FOR SHARE
        )
        SELECT set_config('app.tenant_id', tenant_id::text, true),
               set_config('app.user_id', user_id::text, true),
               set_config('app.user_role', role::text, true)
        FROM actor
        """,
        (user_id, tenant_id, user_role),
    ).fetchone()
    if user is None:
        raise ActorPermissionChanged("Your access changed. Reload the workspace and try again.")


def get_direct_database_url() -> str:
    """Return DATABASE_URL_DIRECT (non-pooler) required for DDL and migrations."""
    url = os.getenv("DATABASE_URL_DIRECT", "").strip()
    if not url:
        raise RuntimeError(
            "DATABASE_URL_DIRECT is not set. Configure it in .env with your Neon direct connection string."
        )
    return url


def get_pooler_database_url() -> str:
    """Return DATABASE_URL_POOLER (or fallback to DATABASE_URL_DIRECT if pooler unset)."""
    url = os.getenv("DATABASE_URL_POOLER", "").strip() or os.getenv("DATABASE_URL_DIRECT", "").strip()
    if not url:
        raise RuntimeError(
            "DATABASE_URL_POOLER / DATABASE_URL_DIRECT is not set. Configure .env first."
        )
    return url


def set_search_path(
    conn: psycopg.Connection,
    search_path: str = DEFAULT_SEARCH_PATH,
    *,
    local: bool = True,
) -> None:
    """Bind search_path (transaction-locally by default for PgBouncer -pooler safety)."""
    conn.execute("SELECT set_config('search_path', %s, %s)", (search_path, local))


@contextmanager
def connect_direct(*, autocommit: bool = False) -> Iterator[psycopg.Connection]:
    """Open a direct PostgreSQL connection (suitable for migrations & role administration)."""
    with psycopg.connect(get_direct_database_url(), autocommit=autocommit) as conn:
        set_search_path(conn, DEFAULT_SEARCH_PATH, local=False)
        if not autocommit:
            conn.commit()
        yield conn


@contextmanager
def connect_pooler(*, autocommit: bool = False) -> Iterator[psycopg.Connection]:
    """Open a Neon PgBouncer-compatible connection (prepare_threshold=None disables prepared statements)."""
    with psycopg.connect(
        get_pooler_database_url(),
        autocommit=autocommit,
        prepare_threshold=None,
    ) as conn:
        set_search_path(conn, DEFAULT_SEARCH_PATH, local=False)
        if not autocommit:
            conn.commit()
        yield conn


def _reset_runtime(conn: psycopg.Connection) -> None:
    # Clear session settings, temporary objects and role changes between borrowers.
    # A reset exception makes psycopg_pool discard the connection.
    conn.autocommit = True
    try:
        conn.execute("DISCARD ALL")
    finally:
        conn.autocommit = False


def validate_runtime_url(url: str, *, production: bool) -> None:
    """Validate hosted API configuration without connecting or echoing a DSN."""
    if any(os.getenv(key, "").strip() for key in ("DATABASE_URL_DIRECT", "DATABASE_URL_POOLER")):
        raise RuntimeError("Keep operator database credentials outside the hosted API process.")
    try:
        params = conninfo_to_dict(url)
    except (psycopg.Error, ValueError):
        raise RuntimeError("Invalid DATABASE_URL_RUNTIME.") from None
    if (not all(params.get(key) for key in ("host", "dbname", "user"))
            or params.get("service") or params["user"].lower() in {"postgres", "neondb_owner", "vaultbi_api"}
            or params.get("password") == "YOUR_PASSWORD"
            or params.get("sslmode") != "verify-full"
            or (production and params["dbname"].lower().startswith("vaultbi_test"))):
        raise RuntimeError("Hosted DATABASE_URL_RUNTIME requires a dedicated login, database and sslmode=verify-full.")


def runtime_pool(url: str) -> ConnectionPool:
    return ConnectionPool(
        url, kwargs={"prepare_threshold": None, "connect_timeout": 5}, min_size=0, max_size=8,
        timeout=5, max_idle=60, open=False, reset=_reset_runtime,
        check=ConnectionPool.check_connection,
    )


@contextmanager
def connect_runtime(pool: ConnectionPool | None = None, *, timeout: float | None = None) -> Iterator[psycopg.Connection]:
    """Connect the API with a database login that has only application privileges."""
    url = os.getenv("DATABASE_URL_RUNTIME", "").strip()
    if not url:
        raise RuntimeError("DATABASE_URL_RUNTIME must use a dedicated VaultBI API login.")
    if pool is not None and pool.conninfo != url:
        raise RuntimeError("Runtime database configuration changed. Restart the API.")
    with (pool.connection(timeout=timeout) if pool is not None else psycopg.connect(url, prepare_threshold=None)) as conn:
        # A standalone read avoids BEGIN/COMMIT on every checkout. Restore
        # transactional mode before the connection reaches any borrower.
        conn.autocommit = True
        try:
            allowed = conn.execute(
                """
                SELECT NOT (rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication)
                    AND pg_has_role(current_user, 'vaultbi_api', 'USAGE')
                    AND NOT pg_has_role(current_user, 'ledger_owner', 'MEMBER')
                    AND NOT pg_has_role(current_user, 'bi_view_owner', 'MEMBER')
                    AND NOT has_schema_privilege(current_user, 'secure_vault', 'USAGE')
                    AND NOT has_schema_privilege(current_user, 'raw_staging', 'USAGE')
                FROM pg_roles WHERE rolname = current_user
                """
            ).fetchone()
        finally:
            conn.autocommit = False
        if not allowed or not allowed[0]:
            raise RuntimeError("The VaultBI API database login is missing its runtime role or has owner privileges.")
        yield conn


@contextmanager
def actor_transaction(
    conn: psycopg.Connection, tenant_id: uuid.UUID, user_id: uuid.UUID, user_role: str,
) -> Iterator[None]:
    """Scope application records to an authenticated actor for one transaction."""
    with conn.transaction():
        _lock_and_bind_actor(conn, tenant_id, user_id, user_role)
        yield


def set_actor_context(conn: psycopg.Connection, tenant_id: uuid.UUID, user_id: uuid.UUID, user_role: str) -> None:
    conn.execute(
        "SELECT set_config('app.tenant_id', %s, true), set_config('app.user_id', %s, true), "
        "set_config('app.user_role', %s, true)",
        (str(tenant_id), str(user_id), user_role),
    )


def set_tenant_context(conn: psycopg.Connection, tenant_id: str | uuid.UUID) -> None:
    """Bind app.tenant_id transaction-locally (is_local=true) for FORCE RLS InitPlan evaluation."""
    normalized = str(uuid.UUID(str(tenant_id)))
    conn.execute("SELECT set_config('app.tenant_id', %s, true)", (normalized,))


def clear_tenant_context(conn: psycopg.Connection) -> None:
    """Clear app.tenant_id transaction-locally so fail-closed RLS returns zero rows."""
    conn.execute("SELECT set_config('app.tenant_id', '', true)")
