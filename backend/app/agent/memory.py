"""Store and retrieve strictly role-scoped planning context and eligible history."""

import json
import re
import uuid
from dataclasses import dataclass
from typing import Any

from app.agent.catalog import _VIEW_DOCS
from app.agent.llm_router import SqlGenerationDecision, screen_prompt
from app.auth.rbac import AppRole, get_role_capability
from app.db.connection import actor_transaction
from app.security.dlp import scan_and_redact

_FILTER_FIELDS = frozenset({
    "merchant_tier", "country_code", "card_brand", "payment_method",
    "status", "auth_status", "txn_type", "record_type",
})
_FILTER_VALUE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9 _-]{0,39}")


class ThreadAccessError(Exception):
    """The requested thread does not belong to the caller's current role."""


class ThreadBusy(Exception):
    """A previous turn still owns this conversation."""


@dataclass
class TurnLease:
    token: uuid.UUID
    thread_id: uuid.UUID | None

    def acquire(self, conn, user, *, renew=False):
        condition = ("turn_token = %s AND turn_until > now()" if renew
                     else "(turn_until IS NULL OR turn_until <= now())")
        with actor_transaction(conn, user.tenant_id, user.user_id, user.role):
            params = (self.token, self.thread_id, user.tenant_id, user.user_id, user.role)
            claimed = conn.execute(
                """UPDATE agent_core.chat_threads SET turn_token = %s, turn_until = now() + interval '3 minutes'
                   WHERE thread_id = %s AND tenant_id = %s AND user_id = %s AND access_role = %s AND """ + condition,
                params + ((self.token,) if renew else ()),
            ).rowcount
            if not claimed:
                if renew:
                    raise ThreadAccessError("The conversation changed. Please reload it.")
                if conn.execute(
                    """SELECT 1 FROM agent_core.chat_threads
                       WHERE thread_id = %s AND tenant_id = %s AND user_id = %s AND access_role = %s""",
                    params[1:],
                ).fetchone():
                    raise ThreadBusy
                raise ThreadAccessError("Thread not found.")

    def release(self, conn, user):
        with actor_transaction(conn, user.tenant_id, user.user_id, user.role):
            conn.execute(
                """UPDATE agent_core.chat_threads SET turn_token = NULL, turn_until = NULL
                   WHERE thread_id = %s AND tenant_id = %s AND user_id = %s AND access_role = %s AND turn_token = %s""",
                (self.thread_id, user.tenant_id, user.user_id, user.role, self.token),
            )


@dataclass(frozen=True)
class ThreadMemory:
    thread_id: uuid.UUID
    generation: int
    context: dict[str, Any]
    history: list[dict[str, str]]


def _safe_label(value: str, limit: int) -> str:
    screened = scan_and_redact(value, redact_emails=True)
    if screened.findings or screen_prompt(value).blocked:
        return ""
    return " ".join(screened.redacted_text.split())[:limit]


def analysis_context(
    decision: SqlGenerationDecision, referenced_views: tuple[str, ...], role: AppRole,
) -> dict[str, Any]:
    allowed = set(get_role_capability(role).allowed_views)
    if not referenced_views or not set(referenced_views).issubset(allowed):
        return {}
    fields = {col.strip() for view in referenced_views for col in _VIEW_DOCS[view].columns.split(",")}
    filters = {
        item.field: value
        for item in decision.filters
        if item.field in _FILTER_FIELDS & fields
        and _FILTER_VALUE.fullmatch(value := _safe_label(item.value, 40))
    }
    return {
        "version": 1,
        "role": role,
        "metric": _safe_label(decision.metric_focus, 80),
        "date_range": _safe_label(decision.date_window_label, 96),
        "currency": decision.currency if re.fullmatch(r"[A-Z]{3}", decision.currency) else "",
        "filters": filters,
        "sources": list(referenced_views),
    }


def readable_context(artifact: dict[str, Any], role: AppRole) -> dict[str, Any]:
    sources = artifact.get("sources")
    if (
        artifact.get("version") != 1 or artifact.get("role") != role
        or not isinstance(sources, list) or not sources
        or not all(isinstance(view, str) and view in get_role_capability(role).allowed_views for view in sources)
    ):
        return {}
    return {
        field: artifact[field]
        for field in ("version", "role", "metric", "date_range", "currency", "filters", "sources")
        if field in artifact
    }


def load_thread_memory(
    conn: Any, *, thread_id: uuid.UUID | None, tenant_id: uuid.UUID, user_id: uuid.UUID,
    user_role: AppRole, initial_title: str, lease: TurnLease | None = None,
) -> ThreadMemory:
    with actor_transaction(conn, tenant_id, user_id, user_role):
        if thread_id is None:
            thread_id = uuid.uuid4()
            title = (initial_title.strip() or "New Fintech BI Query")[:180]
            conn.execute(
                """
                INSERT INTO agent_core.chat_threads (thread_id, tenant_id, user_id, title, access_role, turn_token, turn_until)
                VALUES (%s, %s, %s, %s, %s, %s, CASE WHEN %s THEN now() + interval '3 minutes' END)
                """,
                (thread_id, tenant_id, user_id, title, user_role, lease.token if lease else None, lease is not None),
            )
            if lease:
                lease.thread_id = thread_id
            return ThreadMemory(thread_id, 0, {}, [])

        row = conn.execute(
            """
            SELECT active_artifact, context_generation FROM agent_core.chat_threads
            WHERE thread_id = %s AND tenant_id = %s AND user_id = %s AND access_role = %s
            """,
            (thread_id, tenant_id, user_id, user_role),
        ).fetchone()
        if row is None:
            raise ThreadAccessError("Conversation thread not found for this user and role.")

        context = readable_context(row[0] or {}, user_role)
        generation = row[1]
        messages = conn.execute(
            """
            SELECT role, content_redacted FROM agent_core.chat_messages
            WHERE thread_id = %s AND tenant_id = %s AND context_generation = %s
              AND ((role = 'user' AND status = 'completed') OR (role = 'assistant' AND status = 'clarification_required'))
            ORDER BY created_at DESC, message_id DESC
            LIMIT 12
            """,
            (thread_id, tenant_id, generation),
        ).fetchall()
        history = [
            {"role": role, "content": text}
            for role, content in messages
            if (text := _safe_label(content, 2000))
        ][:6]
        return ThreadMemory(thread_id, generation, context, list(reversed(history)))


def reset_thread_context(
    conn: Any, *, thread_id: uuid.UUID, tenant_id: uuid.UUID, user_id: uuid.UUID, user_role: AppRole,
) -> int:
    with actor_transaction(conn, tenant_id, user_id, user_role):
        row = conn.execute(
            """
            UPDATE agent_core.chat_threads
            SET active_artifact = '{}'::jsonb, context_generation = context_generation + 1, updated_at = now()
            WHERE thread_id = %s AND tenant_id = %s AND user_id = %s AND access_role = %s
              AND (turn_until IS NULL OR turn_until <= now())
            RETURNING context_generation
            """,
            (thread_id, tenant_id, user_id, user_role),
        ).fetchone()
        if row is None:
            if conn.execute(
                """SELECT 1 FROM agent_core.chat_threads WHERE thread_id = %s AND tenant_id = %s
                   AND user_id = %s AND access_role = %s AND turn_until > now()""",
                (thread_id, tenant_id, user_id, user_role),
            ).fetchone():
                raise ThreadBusy
            raise ThreadAccessError("Conversation thread not found for this user and role.")
        return row[0]


def save_chat_message(
    conn: Any, *, thread_id: uuid.UUID, tenant_id: uuid.UUID, user_id: uuid.UUID,
    user_role: AppRole, role: str, content_redacted: str, status: str,
    artifact_json: dict[str, Any] | None = None, audit_id: uuid.UUID | None = None,
    active_artifact_update: dict[str, Any] | None = None, context_generation: int = 0,
    finish_lease: TurnLease | None = None,
) -> bool:
    with actor_transaction(conn, tenant_id, user_id, user_role):
        conn.execute(
            """
            INSERT INTO agent_core.chat_messages (
                message_id, thread_id, tenant_id, role, content_redacted, status,
                artifact_json, audit_id, context_generation
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s)
            """,
            (uuid.uuid4(), thread_id, tenant_id, role, content_redacted, status, json.dumps(artifact_json or {}),
             audit_id, context_generation),
        )
        if not active_artifact_update:
            return False
        if finish_lease is not None:
            # Commit the completed message, context and token-checked release together.
            updated = conn.execute(
                """
                UPDATE agent_core.chat_threads
                SET active_artifact = %s::jsonb, updated_at = now(), turn_token = NULL, turn_until = NULL
                WHERE thread_id = %s AND context_generation = %s AND turn_token = %s AND turn_until > now()
                  AND tenant_id = %s AND user_id = %s AND access_role = %s
                """,
                (json.dumps(active_artifact_update), thread_id, context_generation, finish_lease.token,
                 tenant_id, user_id, user_role),
            )
            if updated.rowcount != 1:
                raise ThreadAccessError("The conversation changed. Please reload it.")
            return True
        return conn.execute(
            """
            UPDATE agent_core.chat_threads SET active_artifact = %s::jsonb, updated_at = now()
            WHERE thread_id = %s AND context_generation = %s
            """,
            (json.dumps(active_artifact_update), thread_id, context_generation),
        ).rowcount == 1
