"""FastAPI BI Agent SSE streaming, thread history, HITL approvals, and sanitized CSV export."""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from contextlib import suppress
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Literal

from anyio import CancelScope
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import StreamingResponse
from psycopg_pool import PoolTimeout, TooManyRequests
from pydantic import BaseModel, Field

from app.metrics import Outcome
from app.operations import Event, notice
from app.agent.formatter import (
    build_inline_vega_lite_spec,
    build_query_result_snapshot,
    compute_deterministic_metrics,
    explain_sql_plain_english,
    query_source_labels,
    write_query_audit_log,
)
from app.agent.llm_router import FreeCloudLlmRouter
from app.agent.memory import ThreadAccessError, ThreadBusy, TurnLease, readable_context, reset_thread_context, save_chat_message
from app.agent.overview import build_overview_payload
from app.agent.pipeline import AgentStreamEvent, PlanningHooks, _db_call, run_bi_agent_turn
from app.api.auth_routes import (
    AuthenticatedUser,
    checkout_runtime,
    get_current_chat_actor,
    get_db_conn,
    get_governance_reviewer,
    get_settings_dep,
)
from app.auth.rbac import get_role_capability
from app.config import Settings
from app.db.connection import ActorPermissionChanged, actor_transaction, set_actor_context
from app.db.query import execute_readonly_sql
from app.security.dlp import scan_and_redact
from app.security.pglast_gate import validate_and_normalize_sql

router = APIRouter(prefix="/api/v1/chat", tags=["bi-chat"])


class ChatStreamRequest(BaseModel):
    question: str = Field(min_length=2, max_length=2000)
    thread_id: uuid.UUID | None = None
    model_id: str | None = Field(default=None, min_length=1, max_length=128)


class HitlDecisionRequest(BaseModel):
    decision: Literal["approve", "reject"]
    reason: str = Field(default="", max_length=500)


def get_llm_router(request: Request, settings: Settings = Depends(get_settings_dep),
                   user: AuthenticatedUser = Depends(get_current_chat_actor)) -> FreeCloudLlmRouter:
    """Dependency factory so tests can cleanly override the LLM router."""
    return FreeCloudLlmRouter(settings, client=getattr(request.state, "planner_client", None),
                              budget=getattr(request.state, "planner_budget", None), user_id=user.user_id)


def _format_sse_frame(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, default=str)}\n\n"


@router.get("/models")
def list_chat_models(
    response: Response,
    user: AuthenticatedUser = Depends(get_current_chat_actor),
    llm_router: FreeCloudLlmRouter = Depends(get_llm_router),
) -> dict[str, Any]:
    """Advertise only the models configured for this authenticated workspace."""
    response.headers["Cache-Control"] = "private, no-store"
    return {"models": llm_router.models_for(user.tenant_id)}


async def reserve_chat_turn(
    payload: ChatStreamRequest,
    request: Request,
    user: AuthenticatedUser = Depends(get_current_chat_actor),
    conn: Any = Depends(get_db_conn),
) -> AsyncIterator[ChatStreamRequest]:
    """Use a token-checked reservation across workers, with expiry for crashed workers."""
    lease = TurnLease(uuid.uuid4(), payload.thread_id)
    if payload.thread_id:
        try:
            await _db_call(lease.acquire, conn, user)
        except asyncio.CancelledError:
            # The shielded worker may have committed the claim before cancellation.
            with CancelScope(shield=True), suppress(ActorPermissionChanged):
                await _db_call(lease.release, conn, user)
            raise
        except ThreadBusy as exc:
            raise HTTPException(409, "A reply is in progress. Retry after it finishes.") from exc
        except ThreadAccessError as exc:
            raise HTTPException(404, "Thread not found.") from exc
    request.state.admitted_workspace = user.tenant_id
    request.state.turn_lease = lease
    request.state.turn_conn = conn
    try:
        yield payload
    finally:
        if lease.thread_id:
            with CancelScope(shield=True), suppress(ActorPermissionChanged, PoolTimeout, TooManyRequests):
                current = request.state.turn_conn
                if current is None:
                    current = await checkout_runtime(request, request.state.db_scope)
                await _db_call(lease.release, current, user)


@router.post("/stream")
async def stream_bi_chat(
    request: Request,
    payload: ChatStreamRequest = Depends(reserve_chat_turn),
    user: AuthenticatedUser = Depends(get_current_chat_actor),
    conn: Any = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
    llm_router: FreeCloudLlmRouter = Depends(get_llm_router),
) -> StreamingResponse:
    """Stream BI agent screening, SQL provenance, charts, and answer via SSE v1."""
    if payload.model_id is not None and payload.model_id not in llm_router.models_for(user.tenant_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This model is unavailable in your workspace. Choose an available model and try again.",
        )
    msg_id = f"msg_{uuid.uuid4().hex}"
    text_id = f"txt_{uuid.uuid4().hex}"
    queue: asyncio.Queue[AgentStreamEvent | None] = asyncio.Queue()
    scope = getattr(request.state, "db_scope", None)

    def _validate(fresh):
        try:
            actor = get_current_chat_actor(request, fresh, settings)
        except HTTPException as exc:
            raise ActorPermissionChanged("Your session changed. Sign in again.") from exc
        if (actor.user_id, actor.tenant_id, actor.role) != (user.user_id, user.tenant_id, user.role):
            raise ActorPermissionChanged("Your access changed. Reload the workspace.")
        request.state.turn_lease.acquire(fresh, user, renew=True)

    def _release():
        request.state.turn_conn = None
        scope.close()

    async def _resume():
        fresh = await checkout_runtime(request, scope, _validate)
        request.state.turn_conn = fresh
        return fresh

    async def _produce() -> None:
        try:
            events = run_bi_agent_turn(
                conn,
                settings=settings,
                router=llm_router,
                user_id=user.user_id,
                tenant_id=user.tenant_id,
                user_role=user.role,
                question=payload.question,
                thread_id=payload.thread_id,
                model_id=payload.model_id,
                planning_hooks=PlanningHooks(_release, _resume) if scope is not None else None,
                lease=request.state.turn_lease,
            )
            async for event in events:
                await queue.put(event)
                if event.event_type == "data-stage-status":
                    await asyncio.sleep(0)
        except (ActorPermissionChanged, ThreadAccessError) as exc:
            request.scope["vaultbi.stream_outcome"] = Outcome.REJECTED
            await queue.put(
                AgentStreamEvent(
                    "data-safety-gate",
                    {"passed": False, "level": "THREAD_ACCESS", "reason": str(exc)},
                )
            )
            await queue.put(AgentStreamEvent("text-delta", {"delta": str(exc)}))
            await queue.put(AgentStreamEvent("finish", {"finishReason": "error"}))
        except (PoolTimeout, TooManyRequests) as exc:
            request.scope["vaultbi.stream_outcome"] = (
                Outcome.REJECTED if isinstance(exc, TooManyRequests) else Outcome.TIMEOUT
            )
            notice(Event.QUEUE_FULL if isinstance(exc, TooManyRequests) else Event.BUSY)
            await queue.put(AgentStreamEvent("error", {"errorText": "The database is busy. Please retry shortly."}))
        except Exception:
            notice(Event.STREAM)
            await queue.put(AgentStreamEvent("error", {"errorText": "The analysis failed. Try again."}))
        finally:
            try:
                # Release as soon as processing ends, even for a slow SSE reader.
                lease = request.state.turn_lease
                if scope is not None and request.state.turn_conn is not None:
                    try:
                        if lease.thread_id:
                            with suppress(ActorPermissionChanged):
                                await _db_call(lease.release, request.state.turn_conn, user)
                            lease.thread_id = None
                    finally:
                        _release()
            finally:
                await queue.put(None)

    async def _sse_generator() -> Any:
        producer_task = asyncio.create_task(_produce())
        text_started = False
        try:
            yield _format_sse_frame({"type": "start", "messageId": msg_id})
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                    continue

                if item is None:
                    break
                if item.event_type == "data-safety-gate" and item.data.get("passed") is False:
                    level = item.data.get("level")
                    outcome = Outcome.REJECTED
                    if level == "LLM_ROUTER":
                        outcome = {
                            "timeout": Outcome.TIMEOUT,
                            "rate_limited": Outcome.RATE_LIMITED,
                            "sensitive_context": Outcome.REJECTED,
                        }.get(item.data.get("code"), Outcome.FAILURE)
                    elif level == "L1_EXPLAIN":
                        outcome = Outcome.FAILURE
                    request.scope["vaultbi.stream_outcome"] = outcome
                if item.event_type == "error":
                    request.scope.setdefault("vaultbi.stream_outcome", Outcome.FAILURE)
                    yield _format_sse_frame({"type": "error", **item.data})
                    break

                if item.event_type == "text-delta":
                    if not text_started:
                        yield _format_sse_frame({"type": "text-start", "id": text_id})
                        text_started = True
                    yield _format_sse_frame(
                        {"type": "text-delta", "id": text_id, "delta": item.data.get("delta", "")}
                    )
                elif item.event_type == "finish":
                    if item.data.get("finishReason") == "error":
                        request.scope.setdefault("vaultbi.stream_outcome", Outcome.FAILURE)
                    if text_started:
                        yield _format_sse_frame({"type": "text-end", "id": text_id})
                        text_started = False
                    yield _format_sse_frame({"type": "finish", **item.data})
                else:
                    yield _format_sse_frame({"type": item.event_type, "data": item.data})

            if text_started:
                yield _format_sse_frame({"type": "text-end", "id": text_id})
            yield "data: [DONE]\n\n"
        finally:
            if not producer_task.done():
                producer_task.cancel()
            with suppress(asyncio.CancelledError):
                await producer_task

    return StreamingResponse(
        _sse_generator(),
        media_type="text/event-stream",
        headers={
            "x-vercel-ai-ui-message-stream": "v1",
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "Content-Encoding": "identity",
        },
    )


@router.get("/threads")
def list_chat_threads(
    user: AuthenticatedUser = Depends(get_current_chat_actor),
    conn: Any = Depends(get_db_conn),
) -> dict[str, Any]:
    """List conversation threads owned by the authenticated tenant user."""
    with actor_transaction(conn, user.tenant_id, user.user_id, user.role):
        rows = conn.execute(
            """
            SELECT thread_id, title, active_artifact, created_at, updated_at
            FROM agent_core.chat_threads
            WHERE tenant_id = %s::uuid AND user_id = %s::uuid AND access_role = %s
            ORDER BY updated_at DESC
            LIMIT 50
            """,
            (user.tenant_id, user.user_id, user.role),
        ).fetchall()
    return {
        "threads": [
            {
                "thread_id": str(r[0]),
                "title": r[1],
                "active_artifact": readable_context(r[2] or {}, user.role),
                "created_at": r[3].isoformat(),
                "updated_at": r[4].isoformat(),
            }
            for r in rows
        ]
    }


@router.get("/threads/{thread_id}")
def get_chat_thread(
    thread_id: uuid.UUID,
    user: AuthenticatedUser = Depends(get_current_chat_actor),
    conn: Any = Depends(get_db_conn),
) -> dict[str, Any]:
    """Retrieve a single thread and its redacted message timeline."""
    with actor_transaction(conn, user.tenant_id, user.user_id, user.role):
        thread_row = conn.execute(
            """
            SELECT thread_id, title, active_artifact, created_at, updated_at, context_generation
            FROM agent_core.chat_threads
            WHERE thread_id = %s::uuid AND tenant_id = %s::uuid AND user_id = %s::uuid AND access_role = %s
            """,
            (thread_id, user.tenant_id, user.user_id, user.role),
        ).fetchone()
        if thread_row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found.")

        msg_rows = conn.execute(
            """
            SELECT m.message_id, m.role, m.content_redacted, m.status,
                   CASE WHEN a.status IS NULL THEN m.artifact_json
                        ELSE m.artifact_json || jsonb_build_object('status', a.status) END,
                   m.audit_id, m.created_at
            FROM agent_core.chat_messages m
            LEFT JOIN agent_core.hitl_approvals a ON a.approval_id::text = m.artifact_json ->> 'approval_id'
                AND a.thread_id = m.thread_id AND a.tenant_id = m.tenant_id
            WHERE m.thread_id = %s::uuid AND m.tenant_id = %s::uuid
            ORDER BY m.created_at ASC, m.message_id ASC
            """,
            (str(thread_id), str(user.tenant_id)),
        ).fetchall()
    return {
        "thread_id": str(thread_row[0]),
        "title": thread_row[1],
        "active_artifact": readable_context(thread_row[2] or {}, user.role),
        "context_generation": thread_row[5],
        "created_at": thread_row[3].isoformat(),
        "updated_at": thread_row[4].isoformat(),
        "messages": [
            {
                "message_id": str(m[0]),
                "role": m[1],
                "content": m[2],
                "status": m[3],
                "artifact": m[4],
                "audit_id": str(m[5]) if m[5] else None,
                "created_at": m[6].isoformat(),
            }
            for m in msg_rows
        ],
    }


@router.post("/threads/{thread_id}/reset-context")
def reset_chat_thread_context(
    thread_id: uuid.UUID,
    user: AuthenticatedUser = Depends(get_current_chat_actor),
    conn: Any = Depends(get_db_conn),
) -> dict[str, Any]:
    try:
        generation = reset_thread_context(
            conn, thread_id=thread_id, tenant_id=user.tenant_id, user_id=user.user_id, user_role=user.role,
        )
    except ThreadBusy as exc:
        raise HTTPException(409, "Wait for the current reply before resetting context.") from exc
    except ThreadAccessError as exc:
        raise HTTPException(status_code=404, detail="Thread not found.") from exc
    return {"thread_id": str(thread_id), "context_generation": generation}


@router.get("/overview")
def get_workspace_overview(
    user: AuthenticatedUser = Depends(get_current_chat_actor),
    conn: Any = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    """Return Zero-LLM-Math 30-day overview KPIs & inline chart for the caller's scope."""
    return build_overview_payload(
        conn,
        role=user.role,  # type: ignore[arg-type]
        tenant_id=user.tenant_id,
        statement_timeout_ms=settings.statement_timeout_ms,
    )


@router.get("/approvals")
def list_hitl_approvals(
    user: AuthenticatedUser = Depends(get_governance_reviewer),
    conn: Any = Depends(get_db_conn),
) -> dict[str, Any]:
    """List secondary governance review requests (authorized reviewers only)."""
    if user.role not in ("compliance_officer", "admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden.",
        )

    with actor_transaction(conn, user.tenant_id, user.user_id, user.role):
        rows = conn.execute(
            """
            SELECT approval_id, thread_id, question_redacted, sql_hash_sha256,
                   explain_total_cost, explain_plan_rows, trigger_reason, status,
                   created_at, decided_at, decision_reason, result_audit_id
            FROM agent_core.hitl_approvals
            WHERE tenant_id = %s::uuid
            ORDER BY (status = 'pending') DESC, created_at DESC
            LIMIT 50
            """,
            (str(user.tenant_id),),
        ).fetchall()

    return {
        "approvals": [
            {
                "approval_id": str(r[0]),
                "thread_id": str(r[1]),
                "question_redacted": r[2],
                "sql_hash_sha256": r[3],
                "explain_total_cost": float(r[4]),
                "explain_plan_rows": int(r[5]),
                "trigger_reason": r[6],
                "status": r[7],
                "created_at": r[8].isoformat(),
                "decided_at": r[9].isoformat() if r[9] else None,
                "decision_reason": r[10],
                "result_audit_id": str(r[11]) if r[11] else None,
            }
            for r in rows
        ]
    }


@router.post("/approvals/{approval_id}")
def decide_hitl_approval(
    approval_id: uuid.UUID,
    payload: HitlDecisionRequest,
    user: AuthenticatedUser = Depends(get_governance_reviewer),
    conn: Any = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    """Lock the decision and publish the result and receipt together."""
    decision_reason = scan_and_redact(payload.reason, redact_emails=True).redacted_text
    with actor_transaction(conn, user.tenant_id, user.user_id, user.role):
        row = conn.execute(
            """
            SELECT thread_id, requested_by_user_id, requested_by_role, question_redacted,
                   proposed_sql, sql_hash_sha256, status, result_audit_id, decided_by_user_id,
                   context_generation, analysis_context
            FROM agent_core.hitl_approvals
            WHERE approval_id = %s AND tenant_id = %s
            FOR UPDATE
            """,
            (approval_id, user.tenant_id),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Approval request not found.")
        (
            thread_id, requester_id, requested_role, question, proposed_sql, sql_hash, state, result_id,
            reviewer_id, context_generation, pending_context,
        ) = row
        response: dict[str, Any] = {"approval_id": str(approval_id), "status": state}
        if state == "executed" and payload.decision == "approve":
            return {**response, "audit_id": str(result_id), "sql_hash_sha256": sql_hash}
        if state == "rejected" and payload.decision == "reject":
            return response
        if state != "pending" and not (state == "approved" and reviewer_id == user.user_id and payload.decision == "approve"):
            raise HTTPException(status_code=409, detail=f"Approval request is {state}.")

        def record_decision(new_state: str, reason: str, audit_id: uuid.UUID | None = None) -> None:
            set_actor_context(conn, user.tenant_id, user.user_id, user.role)
            conn.execute(
                """
                UPDATE agent_core.hitl_approvals
                SET status = %s, decided_by_user_id = %s, decided_by_role = %s,
                    decision_reason = %s, decided_at = now(), result_audit_id = %s
                WHERE approval_id = %s AND tenant_id = %s
                """,
                (new_state, user.user_id, user.role, reason, audit_id, approval_id, user.tenant_id),
            )

        if payload.decision == "reject":
            record_decision("rejected", decision_reason)
            return {**response, "status": "rejected"}

        requester = conn.execute(
            """
            SELECT role FROM auth_core.users
            WHERE user_id = %s AND tenant_id = %s AND is_verified AND is_active
              AND membership = 'approved'
            FOR SHARE
            """,
            (requester_id, user.tenant_id),
        ).fetchone()
        if requester is None or requester[0] != requested_role:
            record_decision("expired", "The requester's permissions changed. Submit a new query.")
            return {**response, "status": "expired"}

        cap = get_role_capability(requester[0])
        with actor_transaction(conn, user.tenant_id, requester_id, cap.role):
            owned_thread = conn.execute(
                """
                SELECT 1 FROM agent_core.chat_threads
                WHERE thread_id = %s AND tenant_id = %s AND user_id = %s AND access_role = %s
                """,
                (thread_id, user.tenant_id, requester_id, cap.role),
            ).fetchone()
        if owned_thread is None:
            record_decision("expired", "The conversation is no longer authorized. Submit a new query.")
            return {**response, "status": "expired"}

        ast = validate_and_normalize_sql(
            proposed_sql, role=cap.role, max_rows=settings.max_query_rows, require_date_filter=True,
        )
        if not ast.allowed or ast.sha256_hash != sql_hash:
            record_decision("expired", "The saved query no longer passes validation. Submit a new query.")
            return {**response, "status": "expired"}

        cols, rows, exec_ms = execute_readonly_sql(
            conn, normalized_sql=ast.normalized_sql, db_role=cap.db_role,
            tenant_id=user.tenant_id, statement_timeout_ms=settings.statement_timeout_ms,
        )
        executed_at = datetime.now(timezone.utc).isoformat()
        metrics = compute_deterministic_metrics(cols, rows)
        context = readable_context(pending_context or {}, cap.role)
        planner = (pending_context or {}).get("planner") or {}
        snapshot = build_query_result_snapshot(cols, rows) if cap.can_export_csv else None
        audit_id = write_query_audit_log(
            conn, tenant_id=user.tenant_id, user_id=requester_id, user_role=cap.role,
            question_redacted=question, sql_hash_sha256=sql_hash, executed_sql=ast.normalized_sql,
            row_count=metrics.row_count, db_execution_ms=exec_ms, gate_decision="hitl_approved", snapshot=snapshot,
        )
        save_chat_message(
            conn, thread_id=thread_id, tenant_id=user.tenant_id, user_id=requester_id, user_role=cap.role,
            role="assistant", content_redacted=f"Governance review approved. {metrics.fallback_summary}",
            status="completed", audit_id=audit_id,
            active_artifact_update=context, context_generation=context_generation,
            artifact_json={
                "provenance": {
                    "thread_id": str(thread_id), "audit_id": str(audit_id), "sql_hash_sha256": sql_hash,
                    "result_sha256": snapshot.sha256 if snapshot else None, "executed_at": executed_at,
                    "source_views": query_source_labels(ast.referenced_views), "db_execution_ms": round(exec_ms, 2),
                    "date_window_label": context.get("date_range"),
                    "provider": planner.get("provider"),
                    "model": planner.get("model"),
                    "provider_latency_ms": planner.get("provider_latency_ms"),
                    "row_count": metrics.row_count, "can_export_csv": snapshot is not None,
                    "plain_english_sql": explain_sql_plain_english(
                        referenced_views=ast.referenced_views, limit_applied=ast.limit_applied, row_count=metrics.row_count,
                    ),
                },
                "visualization": {
                    "kpi_cards": metrics.kpi_cards, "rows": metrics.preview_rows,
                    "columns": list(metrics.columns), "currency_totals": metrics.currency_totals,
                    "vega_lite_spec": build_inline_vega_lite_spec(cols, rows, title=question[:60]),
                },
            },
        )
        record_decision("executed", decision_reason, audit_id)
        return {**response, "status": "executed", "audit_id": str(audit_id), "sql_hash_sha256": sql_hash}


@router.get("/runs/{audit_id}/export.csv")
def export_query_csv(
    audit_id: uuid.UUID,
    user: AuthenticatedUser = Depends(get_current_chat_actor),
    conn: Any = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
) -> Response:
    """Download the authorized snapshot of the original execution."""
    if not get_role_capability(user.role).can_export_csv:
        raise HTTPException(status_code=403, detail="Export not permitted.")

    with actor_transaction(conn, user.tenant_id, user.user_id, user.role):
        row = conn.execute(
            """
            SELECT user_id, user_role, executed_sql, gate_decision, row_count, result_csv, result_sha256
            FROM fintech_core.bi_query_audit_log
            WHERE audit_id = %s AND tenant_id = %s
            """,
            (audit_id, user.tenant_id),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Audit receipt not found.")
        owner_id, run_role, executed_sql, decision, row_count, result_csv, file_sha256 = row
        if user.role != "admin" and (owner_id != user.user_id or run_role != user.role):
            raise HTTPException(status_code=403, detail="This result is outside your current access.")
        if decision not in ("allowed", "hitl_approved") or not executed_sql:
            raise HTTPException(status_code=400, detail="Only executed queries can be exported.")
        if result_csv is None or hashlib.sha256(result_csv).hexdigest() != file_sha256:
            raise HTTPException(status_code=409, detail="No verified CSV snapshot is available. Run the analysis again.")
        ast = validate_and_normalize_sql(
            executed_sql, role=user.role, max_rows=settings.max_query_rows, require_date_filter=True,
        )
        if not ast.allowed:
            raise HTTPException(status_code=403, detail="This result is outside your current access.")

        conn.execute(
            """
            INSERT INTO agent_core.csv_export_audit (
                export_id, audit_id, tenant_id, user_id, user_role, row_count, file_sha256
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (uuid.uuid4(), audit_id, user.tenant_id, user.user_id, user.role, row_count, file_sha256),
        )

    return Response(
        content=bytes(result_csv),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="fintech_bi_{audit_id}.csv"',
            "X-Export-SHA256": file_sha256,
            "Cache-Control": "private, no-store",
        },
    )
