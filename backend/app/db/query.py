"""Execute reviewed BI queries under the selected, tenant-scoped reader role."""

import time
import uuid
from typing import Any

from psycopg import sql

from app.db.connection import BI_SEARCH_PATH, set_search_path, set_tenant_context


def execute_readonly_sql(
    conn: Any,
    *,
    normalized_sql: str,
    db_role: str,
    tenant_id: uuid.UUID,
    statement_timeout_ms: int,
) -> tuple[list[str], list[tuple[Any, ...]], float]:
    started_at = time.perf_counter()
    with conn.transaction():
        # Approval execution can run inside an outer transaction. Restore its
        # role and settings after the query before persisting the decision.
        previous = conn.execute(
            "SELECT current_user, current_setting('search_path'), current_setting('statement_timeout'), "
            "current_setting('app.tenant_id', true)"
        ).fetchone()
        conn.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(db_role)))
        set_tenant_context(conn, tenant_id)
        set_search_path(conn, BI_SEARCH_PATH)
        conn.execute("SELECT set_config('statement_timeout', %s, true)", (f"{statement_timeout_ms}ms",))
        cursor = conn.execute(normalized_sql)
        columns = [description.name for description in cursor.description or ()]
        rows = cursor.fetchall() if cursor.description else []
        conn.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(previous[0])))
        set_search_path(conn, previous[1])
        conn.execute(
            "SELECT set_config('statement_timeout', %s, true), set_config('app.tenant_id', %s, true)",
            (previous[2], previous[3] or ""),
        )
    return columns, rows, (time.perf_counter() - started_at) * 1000
