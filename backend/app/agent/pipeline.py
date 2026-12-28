"""End-to-end BI Agent orchestration: Screening -> Memory -> Repair -> EXPLAIN -> Exec -> Narration."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import partial
from typing import Any, AsyncIterator, Awaitable, Callable

from app.agent.catalog import build_static_semantic_prompt
from app.agent.coaching import retrieve_published_guidance
from app.agent.formatter import (
    build_inline_vega_lite_spec,
    build_query_result_snapshot,
    compute_deterministic_metrics,
    explain_sql_plain_english,
    query_source_labels,
    write_query_audit_log,
)
from app.agent.golden_seed import retrieve_golden_examples
from app.agent.memory import TurnLease, analysis_context, load_thread_memory, save_chat_message
from app.agent.settlements import executive_daily_follow_up, resolve_settlements
from app.agent.llm_router import FreeCloudLlmRouter, LlmRouterError, SqlGenerationDecision
from app.auth.rbac import AppRole, get_role_capability
from app.config import Settings
from app.db.connection import actor_transaction
from app.db.query import execute_readonly_sql
from app.security.dlp import scan_and_redact
from app.security.pglast_gate import (
    AstValidationResult,
    ExplainResult,
    run_explain_guard,
    validate_and_normalize_sql,
)

_RETRYABLE_AST_CODES = frozenset(
    {
        "EMPTY_SQL",
        "SYNTAX_ERROR",
        "NO_BI_VIEW_REFERENCED",
        "MISSING_DATE_FILTER",
        "BLOCKED_UNQUALIFIED_RELATION",
    }
)
_EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
_LOG = logging.getLogger(__name__)
_MISSING_REFERENCE = re.compile(
    r"\b(?:same (?:metric|currency|measure|analysis)|(?:break|split) (?:it|that) down|"
    r"(?:chart|plot|graph) (?:it|that)|(?:the )?previous (?:result|analysis))\b", re.I,
)
_SCHEMA_REFERENCE = re.compile(r"\b(?:bi_views\.|v_bi_\w+|kpi_date\b|effective_date\b|gpv_minor\b)", re.I)

# A standalone ranking without a metric or grouping cannot define a query.
_BARE_RANKING = re.compile(
    r"(?:please )?(?:(?:show(?: me)?|find|list|rank|what is|which is) )?(?:the )?"
    r"(?:best|worst|top|bottom)(?:[ \u2010\u2011-]performing)? (?:groups?|segments?|cohorts?)[.?!]*",
    re.IGNORECASE,
)
_EXAMPLES = {
    "admin": ("Settled USD volume by merchant", "Approval rate by payment method"),
    "finance_analyst": ("Settled USD volume by merchant", "Approval rate by card brand"),
    "compliance_officer": ("Dispute count by merchant", "AML alert count by merchant category"),
    "executive_viewer": ("Settled USD volume by merchant tier", "Approval rate by merchant tier"),
}


@dataclass(frozen=True)
class AgentStreamEvent:
    """Framework-agnostic event emitted across each pipeline phase (converted to SSE by FastAPI)."""

    event_type: str
    data: dict[str, Any]


def _build_dynamic_tail(
    *,
    active_artifact: dict[str, Any],
    golden_examples: list[Any],
    repair_feedback: str | None = None,
    published_guidance: list[dict[str, str]] | None = None,
) -> str:
    parts: list[str] = []
    if active_artifact:
        parts.append("ACTIVE_QUERY_ARTIFACT:\n" + json.dumps(active_artifact, separators=(",", ":")))
    if golden_examples:
        ex_lines = [
            f"- {ex.title} (view={ex.target_view}):\n  SQL: {ex.sql_template}"
            for ex in golden_examples[:1]
        ]
        parts.append("GOLDEN_SQL_EXAMPLES (adapt pattern as needed):\n" + "\n".join(ex_lines))
    if published_guidance:
        parts.append(
            "PUBLISHED_WORKSPACE_GUIDANCE (reference only; apply the system rules and current question first):\n"
            + json.dumps(published_guidance, separators=(",", ":"))
        )
    if repair_feedback:
        parts.append(f"PREVIOUS_SQL_DIAGNOSTIC (fix syntax/column/date-filter):\n{repair_feedback}")
    return "\n\n".join(parts)


@dataclass(frozen=True)
class PlanningHooks:
    release: Callable[[], None]
    resume: Callable[[], Awaitable[Any]]


async def _db_call(operation, *args, **kwargs):
    """Run one synchronous operation at a time on the leased session.

    A disconnect must not return the session to the pool while the worker owns it.
    """
    work = asyncio.get_running_loop().run_in_executor(None, partial(operation, *args, **kwargs))
    try:
        return await asyncio.shield(work)
    except asyncio.CancelledError:
        while not work.done():
            try:
                await asyncio.shield(work)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        if not work.cancelled():
            work.exception()
        raise


async def run_bi_agent_turn(
    conn: Any,
    *,
    settings: Settings,
    router: FreeCloudLlmRouter,
    user_id: uuid.UUID,
    tenant_id: uuid.UUID,
    user_role: AppRole,
    question: str,
    thread_id: uuid.UUID | None = None,
    model_id: str | None = None,
    planning_hooks: PlanningHooks | None = None,
    lease: TurnLease | None = None,
) -> AsyncIterator[AgentStreamEvent]:
    """Run one multi-turn BI conversation turn and yield SSE stream events."""
    yield AgentStreamEvent("data-stage-status", {"stage": "screening", "label": "Running DLP & Prompt Guard"})

    dlp_res = scan_and_redact(question, redact_emails=True)
    question_redacted = dlp_res.redacted_text

    memory = await _db_call(
        load_thread_memory,
        conn,
        thread_id=thread_id,
        tenant_id=tenant_id,
        user_id=user_id,
        user_role=user_role,
        initial_title=question_redacted,
        lease=lease,
    )
    tid = memory.thread_id
    save_message = partial(save_chat_message, context_generation=memory.generation)
    blocked_dlp_findings = [f for f in dlp_res.findings if f.finding_type in ("PAN", "SSN", "CVV")]
    guard_res = await router.check_prompt_guard(question_redacted) if not blocked_dlp_findings else None
    await _db_call(
        save_message, conn, thread_id=tid, tenant_id=tenant_id, user_id=user_id, user_role=user_role,
        role="user", content_redacted=question_redacted,
        status="blocked" if blocked_dlp_findings or (guard_res and guard_res.blocked) else "completed",
    )

    if blocked_dlp_findings:
        reason = (
            "Blocked at Level-0 DLP: raw payment card numbers (PANs) are prohibited in BI prompts. "
            "Remove raw card digits or query by transaction/merchant attributes."
        )
        audit_id = write_query_audit_log(
            conn,
            tenant_id=tenant_id,
            user_id=user_id,
            user_role=user_role,
            question_redacted=question_redacted,
            sql_hash_sha256=_EMPTY_SHA256,
            executed_sql="",
            row_count=0,
            db_execution_ms=0.0,
            gate_decision="blocked",
            block_reason=reason,
        )
        save_message(
            conn,
            thread_id=tid,
            tenant_id=tenant_id,
            user_id=user_id,
            user_role=user_role,
            role="assistant",
            content_redacted=reason,
            status="blocked",
            audit_id=audit_id,
        )
        yield AgentStreamEvent("data-safety-gate", {"passed": False, "level": "L0_DLP", "reason": reason, "thread_id": str(tid)})
        yield AgentStreamEvent("text-delta", {"delta": reason})
        yield AgentStreamEvent("finish", {"finishReason": "stop", "thread_id": str(tid), "audit_id": str(audit_id)})
        return

    if guard_res and guard_res.blocked:
        reason = guard_res.reason or "Request blocked by Level-0 prompt injection guard."
        audit_id = write_query_audit_log(
            conn,
            tenant_id=tenant_id,
            user_id=user_id,
            user_role=user_role,
            question_redacted=question_redacted,
            sql_hash_sha256=_EMPTY_SHA256,
            executed_sql="",
            row_count=0,
            db_execution_ms=0.0,
            gate_decision="blocked",
            block_reason=reason,
        )
        save_message(
            conn,
            thread_id=tid,
            tenant_id=tenant_id,
            user_id=user_id,
            user_role=user_role,
            role="assistant",
            content_redacted=reason,
            status="blocked",
            audit_id=audit_id,
        )
        yield AgentStreamEvent("data-safety-gate", {"passed": False, "level": "L0_PROMPT_GUARD", "reason": reason, "thread_id": str(tid)})
        yield AgentStreamEvent("text-delta", {"delta": reason})
        yield AgentStreamEvent("finish", {"finishReason": "stop", "thread_id": str(tid), "audit_id": str(audit_id), "provider_latency_ms": 0})
        return

    provider_latency_ms = 0

    def clarify(prompt: str, choices: tuple[str, ...]) -> list[AgentStreamEvent]:
        if (not prompt or len(choices) < 2
                or any(_SCHEMA_REFERENCE.search(value) for value in (prompt, *choices))):
            prompt = "Which metric, grouping and date range should I use? Choose an example or enter your own."
            choices = tuple(f"{example} over the last 30 calendar days" for example in _EXAMPLES[user_role])
        artifact = {"clarification_chips": list(choices), "question": prompt, "thread_id": str(tid)}
        save_message(
            conn, thread_id=tid, tenant_id=tenant_id, user_id=user_id, user_role=user_role,
            role="assistant", content_redacted=prompt, status="clarification_required", artifact_json=artifact,
        )
        return [
            AgentStreamEvent("data-clarification", artifact),
            AgentStreamEvent("text-delta", {"delta": prompt}),
            AgentStreamEvent("finish", {
                "finishReason": "stop", "thread_id": str(tid), "provider_latency_ms": provider_latency_ms,
            }),
        ]

    if (not memory.context and router.configured_for(tenant_id)
            and _MISSING_REFERENCE.search(" ".join(question_redacted.split()))):
        choices = tuple(f"{example} over the last 30 calendar days" for example in _EXAMPLES[user_role])
        for event in clarify("There’s no active analysis. Which metric, currency and period should I use?", choices):
            yield event
        return
    if (not memory.context and not memory.history and router.configured_for(tenant_id)
            and _BARE_RANKING.fullmatch(" ".join(question_redacted.split()))):
        for event in clarify("", ()):
            yield event
        return

    yield AgentStreamEvent("data-stage-status", {"stage": "planning", "label": "Retrieving schema & planning SQL"})

    cap = get_role_capability(user_role)
    local_plan = (executive_daily_follow_up(question_redacted, memory.context, user_role, settings.max_query_rows)
                  if router.configured_for(tenant_id) else None)
    if local_plan is None:
        static_prefix = build_static_semantic_prompt(user_role)
        golden_examples = await _db_call(
            retrieve_golden_examples,
            conn, question=question_redacted, role=user_role, tenant_id=tenant_id, user_id=user_id, limit=1,
        )
        published_guidance = await _db_call(
            retrieve_published_guidance,
            conn, tenant_id=tenant_id, user_id=user_id, role=user_role, question=question_redacted,
        ) if router.configured_for(tenant_id) else []

    decision: SqlGenerationDecision | None = None
    ast_res: AstValidationResult | None = None
    explain_res: ExplainResult | None = None
    repair_feedback: str | None = None

    # Initial attempt + up to 2 fast bounded repair attempts
    for attempt in range(3):
        if local_plan is not None:
            decision = local_plan
        else:
            dynamic_tail = _build_dynamic_tail(
                active_artifact=memory.context,
                golden_examples=golden_examples,
                repair_feedback=repair_feedback,
                published_guidance=published_guidance,
            )
            if planning_hooks:
                planning_hooks.release()
                conn = None
            try:
                decision = await router.generate_sql_plan(
                    tenant_id=tenant_id,
                    static_system_prompt=static_prefix,
                    conversation_history=memory.history,
                    dynamic_tail_prompt=dynamic_tail,
                    user_question=question_redacted,
                    model_id=model_id,
                )
                provider_latency_ms += decision.latency_ms
            except LlmRouterError as exc:
                if planning_hooks:
                    conn = await planning_hooks.resume()
                msg = str(exc)
                save_message(conn, thread_id=tid, tenant_id=tenant_id, user_id=user_id, user_role=user_role, role="assistant", content_redacted=msg, status="error")
                yield AgentStreamEvent("data-safety-gate", {"passed": False, "level": "LLM_ROUTER", "code": exc.code, "reason": msg, "thread_id": str(tid)})
                yield AgentStreamEvent("text-delta", {"delta": msg})
                yield AgentStreamEvent("finish", {
                    "finishReason": "error", "thread_id": str(tid),
                    "provider_latency_ms": provider_latency_ms + exc.latency_ms,
                })
                return
            if planning_hooks:
                conn = await planning_hooks.resume()

            original = decision
            decision = resolve_settlements(original, question_redacted, memory.context, user_role, settings.max_query_rows)
            if original.sql and original.sql != decision.sql:
                # Inspect only the AST. Never send a superseded plan to the database.
                raw_gate = validate_and_normalize_sql(original.sql, role=user_role, max_rows=settings.max_query_rows)
                _LOG.info("Planner SQL replaced role=%s raw_ast_allowed=%s raw_ast_code=%s final=%s",
                          user_role, raw_gate.allowed, raw_gate.code, decision.status)
        if decision.status == "clarify":
            for event in clarify(decision.clarification_question, decision.clarification_chips):
                yield event
            return

        if decision.status == "out_of_scope":
            reason = "This request is outside your authorized BI analytics views."
            audit_id = write_query_audit_log(
                conn,
                tenant_id=tenant_id,
                user_id=user_id,
                user_role=user_role,
                question_redacted=question_redacted,
                sql_hash_sha256=_EMPTY_SHA256,
                executed_sql="",
                row_count=0,
                db_execution_ms=0.0,
                gate_decision="blocked",
                block_reason=reason,
            )
            save_message(conn, thread_id=tid, tenant_id=tenant_id, user_id=user_id, user_role=user_role, role="assistant", content_redacted=reason, status="blocked", audit_id=audit_id)
            yield AgentStreamEvent("data-safety-gate", {"passed": False, "level": "PLANNER_SCOPE", "reason": reason, "thread_id": str(tid)})
            yield AgentStreamEvent("text-delta", {"delta": reason})
            yield AgentStreamEvent("finish", {
                "finishReason": "stop", "thread_id": str(tid), "audit_id": str(audit_id),
                "provider_latency_ms": provider_latency_ms,
            })
            return

        ast_res = validate_and_normalize_sql(
            decision.sql,
            role=user_role,
            max_rows=settings.max_query_rows,
            require_date_filter=True,
        )
        if not ast_res.allowed:
            if local_plan is None and ast_res.code in _RETRYABLE_AST_CODES and attempt < 2:
                repair_feedback = f"SQL validation rejected the prior plan ({ast_res.code}). Use the allowed catalog and add the required date filter and limit."
                continue
            reason = "The proposed query is outside the approved read-only analysis rules."
            sql_hash = hashlib.sha256(decision.sql.encode("utf-8")).hexdigest()
            audit_id = write_query_audit_log(
                conn,
                tenant_id=tenant_id,
                user_id=user_id,
                user_role=user_role,
                question_redacted=question_redacted,
                sql_hash_sha256=sql_hash,
                executed_sql="",
                row_count=0,
                db_execution_ms=0.0,
                gate_decision="blocked",
                block_reason=f"{ast_res.code}: {reason}",
            )
            save_message(conn, thread_id=tid, tenant_id=tenant_id, user_id=user_id, user_role=user_role, role="assistant", content_redacted=reason, status="blocked", audit_id=audit_id)
            yield AgentStreamEvent("data-safety-gate", {"passed": False, "level": "L1_AST", "code": ast_res.code, "reason": reason, "thread_id": str(tid)})
            yield AgentStreamEvent("text-delta", {"delta": reason})
            yield AgentStreamEvent("finish", {"finishReason": "stop", "thread_id": str(tid), "audit_id": str(audit_id)})
            return

        yield AgentStreamEvent("data-stage-status", {"stage": "validating", "label": "Running PostgreSQL EXPLAIN cost check"})
        explain_res = await _db_call(
            run_explain_guard,
            conn,
            normalized_sql=ast_res.normalized_sql,
            db_role=cap.db_role,
            tenant_id=tenant_id,
            max_explain_cost=settings.max_explain_cost,
            max_plan_rows=settings.max_plan_rows,
            statement_timeout_ms=settings.statement_timeout_ms,
        )
        if not explain_res.safe_to_execute:
            if local_plan is None and attempt < 2:
                repair_feedback = "PostgreSQL could not plan the query. Check the column names and data types against the catalog."
                continue
            reason = "PostgreSQL could not validate the proposed query."
            audit_id = write_query_audit_log(
                conn,
                tenant_id=tenant_id,
                user_id=user_id,
                user_role=user_role,
                question_redacted=question_redacted,
                sql_hash_sha256=ast_res.sha256_hash,
                executed_sql=ast_res.normalized_sql,
                row_count=0,
                db_execution_ms=0.0,
                gate_decision="error",
                block_reason=reason,
            )
            save_message(conn, thread_id=tid, tenant_id=tenant_id, user_id=user_id, user_role=user_role, role="assistant", content_redacted=reason, status="error", audit_id=audit_id)
            yield AgentStreamEvent("data-safety-gate", {"passed": False, "level": "L1_EXPLAIN", "reason": reason, "thread_id": str(tid)})
            yield AgentStreamEvent("text-delta", {"delta": reason})
            yield AgentStreamEvent("finish", {"finishReason": "error", "thread_id": str(tid), "audit_id": str(audit_id)})
            return
        break

    assert decision is not None and ast_res is not None and explain_res is not None
    next_artifact = analysis_context(decision, ast_res.referenced_views, user_role)

    if explain_res.requires_hitl:
        approval_id = uuid.uuid4()
        trigger_reason = explain_res.trigger_reason or "High estimated query cost requires compliance/admin review."
        with actor_transaction(conn, tenant_id, user_id, user_role):
            conn.execute(
                """
                INSERT INTO agent_core.hitl_approvals (
                    approval_id, thread_id, tenant_id, requested_by_user_id,
                    requested_by_role, question_redacted, proposed_sql, sql_hash_sha256,
                    explain_total_cost, explain_plan_rows, trigger_reason, status,
                    context_generation, analysis_context
                )
                VALUES (
                    %s::uuid, %s::uuid, %s::uuid, %s::uuid,
                    %s, %s, %s, %s,
                    %s, %s, %s, 'pending', %s, %s::jsonb
                )
                """,
                (
                    str(approval_id),
                    str(tid),
                    str(tenant_id),
                    str(user_id),
                    user_role,
                    question_redacted,
                    ast_res.normalized_sql,
                    ast_res.sha256_hash,
                    round(explain_res.total_cost, 2),
                    explain_res.plan_rows,
                    trigger_reason,
                    memory.generation,
                    json.dumps({
                        **next_artifact,
                        "planner": {
                            "provider": decision.provider,
                            "model": decision.model,
                            "provider_latency_ms": provider_latency_ms,
                        },
                    }),
                ),
            )

        audit_id = write_query_audit_log(
            conn,
            tenant_id=tenant_id,
            user_id=user_id,
            user_role=user_role,
            question_redacted=question_redacted,
            sql_hash_sha256=ast_res.sha256_hash,
            executed_sql=ast_res.normalized_sql,
            row_count=0,
            db_execution_ms=0.0,
            gate_decision="hitl_pending",
            block_reason=trigger_reason,
        )
        hitl_payload = {
            "approval_id": str(approval_id),
            "thread_id": str(tid),
            "audit_id": str(audit_id),
            "status": "pending",
            "explain_total_cost": explain_res.total_cost,
            "explain_plan_rows": explain_res.plan_rows,
            "trigger_reason": trigger_reason,
            "sql_hash_sha256": ast_res.sha256_hash,
        }
        pause_text = (
            f"Query paused for secondary governance review ({trigger_reason}). "
            "Execution will proceed once approved."
        )
        save_message(
            conn,
            thread_id=tid,
            tenant_id=tenant_id,
            user_id=user_id,
            user_role=user_role,
            role="assistant",
            content_redacted=pause_text,
            status="hitl_pending",
            artifact_json=hitl_payload,
            audit_id=audit_id,
        )
        yield AgentStreamEvent(
            "data-safety-gate",
            {
                "passed": True,
                "requires_hitl": True,
                "level": "L1_EXPLAIN",
                "total_cost": explain_res.total_cost,
                "plan_rows": explain_res.plan_rows,
                "thread_id": str(tid),
            },
        )
        yield AgentStreamEvent("data-hitl-approval", hitl_payload)
        yield AgentStreamEvent("text-delta", {"delta": pause_text})
        yield AgentStreamEvent("finish", {"finishReason": "stop", "thread_id": str(tid), "audit_id": str(audit_id)})
        return

    yield AgentStreamEvent("data-stage-status", {"stage": "executing", "label": "Executing tenant-isolated read-only SQL"})
    def execute_checked():
        with actor_transaction(conn, tenant_id, user_id, user_role):
            return execute_readonly_sql(
                conn,
                normalized_sql=ast_res.normalized_sql,
                db_role=cap.db_role,
                tenant_id=tenant_id,
                statement_timeout_ms=settings.statement_timeout_ms,
            )

    cols, raw_rows, exec_ms = await _db_call(execute_checked)

    # Keep the complete bounded reporting series in both the table and chart.
    preview_limit = settings.max_query_rows if "effective_date" in cols and "gpv_minor" in cols else 50
    math_res = compute_deterministic_metrics(cols, raw_rows, preview_limit=preview_limit)
    vega_spec = build_inline_vega_lite_spec(
        cols,
        raw_rows,
        title=decision.metric_focus or question_redacted[:60],
        preferred_chart_type=decision.preferred_chart_type,
        preview_limit=preview_limit,
    )
    plain_sql_summary = explain_sql_plain_english(
        referenced_views=ast_res.referenced_views,
        limit_applied=ast_res.limit_applied,
        row_count=math_res.row_count,
    )
    executed_at = datetime.now(timezone.utc).isoformat()
    snapshot = build_query_result_snapshot(cols, raw_rows) if cap.can_export_csv else None
    audit_id = await _db_call(
        write_query_audit_log, conn,
        tenant_id=tenant_id,
        user_id=user_id,
        user_role=user_role,
        question_redacted=question_redacted,
        sql_hash_sha256=ast_res.sha256_hash,
        executed_sql=ast_res.normalized_sql,
        row_count=math_res.row_count,
        db_execution_ms=exec_ms,
        gate_decision="allowed",
        block_reason=None,
        snapshot=snapshot,
    )

    yield AgentStreamEvent("data-stage-status", {"stage": "narrating", "label": "Formatting verified metrics & provenance"})
    safe_narration = math_res.fallback_summary

    provenance_payload = {
        "thread_id": str(tid),
        "audit_id": str(audit_id),
        "sql_hash_sha256": ast_res.sha256_hash,
        "result_sha256": snapshot.sha256 if snapshot else None,
        "executed_at": executed_at,
        "source_views": query_source_labels(ast_res.referenced_views),
        "date_window_label": next_artifact.get("date_range"),
        "plain_english_sql": plain_sql_summary,
        "provider": decision.provider,
        "model": decision.model,
        "provider_latency_ms": provider_latency_ms,
        "cached_tokens": decision.cached_tokens,
        "db_execution_ms": round(exec_ms, 2),
        "row_count": math_res.row_count,
        "can_export_csv": snapshot is not None,
    }
    viz_payload = {
        "kpi_cards": math_res.kpi_cards,
        "currency_totals": math_res.currency_totals,
        "columns": list(math_res.columns),
        "rows": math_res.preview_rows,
        "vega_lite_spec": vega_spec,
    }
    context_written = await _db_call(
        save_message,
        conn,
        thread_id=tid,
        tenant_id=tenant_id,
        user_id=user_id,
        user_role=user_role,
        role="assistant",
        content_redacted=safe_narration,
        status="completed",
        artifact_json={"provenance": provenance_payload, "visualization": viz_payload},
        audit_id=audit_id,
        active_artifact_update=next_artifact,
        finish_lease=lease,
    )
    if context_written and lease is not None:
        # The transaction has committed. Failed or cancelled writes retain fallback cleanup.
        lease.thread_id = None

    yield AgentStreamEvent(
        "data-safety-gate",
        {
            "passed": True,
            "requires_hitl": False,
            "level": "L2_VERIFIED",
            "explain_total_cost": explain_res.total_cost,
            "explain_plan_rows": explain_res.plan_rows,
            "thread_id": str(tid),
        },
    )
    yield AgentStreamEvent("data-provenance", provenance_payload)
    yield AgentStreamEvent("data-visualization", viz_payload)
    yield AgentStreamEvent("text-delta", {"delta": safe_narration})
    if context_written:
        yield AgentStreamEvent("data-context", {"thread_id": str(tid), "generation": memory.generation, "context": next_artifact})
    yield AgentStreamEvent("finish", {"finishReason": "stop", "thread_id": str(tid), "audit_id": str(audit_id)})
