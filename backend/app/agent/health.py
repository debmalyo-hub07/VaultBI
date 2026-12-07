"""Fixed synthetic provider diagnostics with tenant-scoped status storage."""

import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from app.agent.catalog import build_static_semantic_prompt
from app.agent.llm_router import FreeCloudLlmRouter, LlmRouterError
from app.db.connection import actor_transaction


@dataclass(frozen=True)
class ProviderCheck:
    checked_at: datetime
    latency_ms: int
    failure_code: str | None


async def check_provider(router: FreeCloudLlmRouter, tenant_id: uuid.UUID) -> ProviderCheck:
    started_at = time.perf_counter()
    failure = None
    try:
        decision = await router.generate_sql_plan(
            tenant_id=tenant_id,
            static_system_prompt=build_static_semantic_prompt("finance_analyst"),
            conversation_history=[],
            dynamic_tail_prompt="Fixed synthetic provider check. Return only the structured analysis plan.",
            user_question="Show settled payment volume by currency for the last 30 days.",
        )
        if decision.status != "sql" or decision.target_view != "bi_views.v_bi_txn_summary":
            failure = "invalid_plan"
    except LlmRouterError as error:
        failure = error.code
    return ProviderCheck(datetime.now(timezone.utc), round((time.perf_counter() - started_at) * 1000), failure)


def provider_health(
    conn: Any, *, router: FreeCloudLlmRouter, tenant_id: uuid.UUID, admin_id: uuid.UUID,
) -> dict[str, Any]:
    model = router.settings.groq_sql_model
    configured = router.configured_for(tenant_id)
    result = {"provider": "groq", "model": model, "configured": configured}
    if not configured:
        return {**result, "state": "not_configured"}

    with actor_transaction(conn, tenant_id, admin_id, "admin"):
        row = conn.execute(
            """
            SELECT checked_at, latency_ms, failure_code FROM agent_core.provider_checks
            WHERE tenant_id = %s AND model = %s
            """,
            (tenant_id, model),
        ).fetchone()
    if row is None:
        return {**result, "state": "configured"}
    checked_at, latency_ms, failure = row
    return {
        **result,
        "state": "degraded" if failure else "verified",
        "checked_at": checked_at.isoformat(),
        "latency_ms": latency_ms,
        "failure_code": failure,
    }


def record_provider_check(
    conn: Any, *, tenant_id: uuid.UUID, admin_id: uuid.UUID, model: str, check: ProviderCheck,
) -> None:
    with actor_transaction(conn, tenant_id, admin_id, "admin"):
        conn.execute(
            """
            INSERT INTO agent_core.provider_checks (tenant_id, model, checked_at, latency_ms, failure_code)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (tenant_id) DO UPDATE SET
                model = EXCLUDED.model, checked_at = EXCLUDED.checked_at,
                latency_ms = EXCLUDED.latency_ms, failure_code = EXCLUDED.failure_code
            WHERE agent_core.provider_checks.checked_at <= EXCLUDED.checked_at
            """,
            (tenant_id, model, check.checked_at, check.latency_ms, check.failure_code),
        )
