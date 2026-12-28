"""Admin Command Telemetry, Model Capabilities, Golden SQL Training & Memory Inspector APIs."""

from __future__ import annotations

import re
import uuid
from typing import Any

import httpx
import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from app.agent.catalog import _VIEW_DOCS
from app.agent.golden_seed import GOLDEN_EXAMPLES, _NAMESPACE, seed_golden_examples
from app.agent.health import check_provider, provider_health, record_provider_check
from app.agent.llm_router import FreeCloudLlmRouter
from app.api.auth_routes import get_current_admin, get_db_conn, get_settings_dep
from app.api.studio_coaching_routes import router as studio_coaching_router
from app.auth.email_otp import EmailDeliveryError, get_email_otp_sender
from app.auth.rbac import ROLE_CAPABILITIES, VALID_ROLES
from app.auth.security import generate_numeric_otp
from app.auth.service import AuthenticatedUser, get_admin_command_telemetry
from app.config import Settings
from app.db.connection import actor_transaction
from app.security.dlp import contains_sensitive_pii, scan_and_redact
from app.security.pglast_gate import validate_and_normalize_sql

router = APIRouter(prefix="/api/v1/admin", tags=["admin-command-studio"])
router.include_router(studio_coaching_router)

@router.get("/operations/metrics")
def operational_metrics(request: Request, response: Response, admin: AuthenticatedUser = Depends(get_current_admin)):
    """Worker aggregates only. Restrict infrastructure visibility to the configured workspace."""
    if admin.tenant_id != request.app.state.settings.default_tenant_id:
        raise HTTPException(403, "Administrator access required.")
    response.headers["Cache-Control"] = "private, no-store"
    # Slot waiters have not yet joined the driver queue.
    slots = getattr(request.state, "checkout_slots", None)
    return request.app.state.metrics.snapshot(
        getattr(request.state, "runtime_pool", None), queued=getattr(slots, "waiting", 0),
    )


_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,98}[a-z0-9]$")


class GoldenSqlUpsertRequest(BaseModel):
    slug: str = Field(min_length=3, max_length=100)
    title: str = Field(min_length=3, max_length=200)
    question_pattern: str = Field(min_length=4, max_length=600)
    target_view: str = Field(min_length=5, max_length=120)
    allowed_roles: list[str] = Field(min_length=1, max_length=4)
    sql_template: str = Field(min_length=15, max_length=5000)
    tags_text: str = Field(default="", max_length=400)


class GoldenSqlPatchRequest(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=200)
    question_pattern: str | None = Field(default=None, min_length=4, max_length=600)
    target_view: str | None = Field(default=None, min_length=5, max_length=120)
    allowed_roles: list[str] | None = Field(default=None, min_length=1, max_length=4)
    sql_template: str | None = Field(default=None, min_length=15, max_length=5000)
    tags_text: str | None = Field(default=None, max_length=400)


class TestOtpEmailRequest(BaseModel):
    to_email: str | None = None


def _validate_golden_payload(
    *,
    slug: str,
    title: str,
    question_pattern: str,
    target_view: str,
    allowed_roles: list[str],
    sql_template: str,
    tags_text: str,
    settings: Settings,
) -> tuple[str, str, str, str, list[str], str, str]:
    clean_slug = slug.strip().lower()
    if not _SLUG_RE.fullmatch(clean_slug):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Slug must be lowercase alphanumeric with hyphens (3-100 chars).",
        )

    valid_views = set(ROLE_CAPABILITIES["admin"].allowed_views)
    clean_view = target_view.strip()
    if clean_view not in valid_views:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"target_view must be one of {sorted(valid_views)}.",
        )

    clean_roles = [r.strip() for r in allowed_roles if r.strip() in VALID_ROLES]
    if not clean_roles:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Select at least one valid role.",
        )

    for text_val in (title, question_pattern, sql_template, tags_text):
        if contains_sensitive_pii(text_val, check_emails=True):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Sensitive PII detected; remove PANs, SSNs, CVVs, or emails from training text.",
            )

    normalized_sql = sql_template
    for role in clean_roles:
        ast_res = validate_and_normalize_sql(
            sql_template, role=role, max_rows=settings.max_query_rows, require_date_filter=True,
        )
        if not ast_res.allowed or clean_view not in ast_res.referenced_views:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"SQL example is invalid for {role}: {ast_res.block_reason or 'target view is missing'}",
            )
        normalized_sql = ast_res.normalized_sql

    return (
        clean_slug,
        scan_and_redact(title.strip(), redact_emails=True).redacted_text,
        scan_and_redact(question_pattern.strip(), redact_emails=True).redacted_text,
        clean_view,
        clean_roles,
        normalized_sql,
        scan_and_redact(tags_text.strip(), redact_emails=True).redacted_text,
    )


@router.get("/telemetry")
def admin_telemetry_endpoint(
    admin_user: AuthenticatedUser = Depends(get_current_admin),
    conn: psycopg.Connection = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    return get_admin_command_telemetry(conn, admin_user=admin_user, settings=settings)


@router.get("/model/capabilities")
def admin_model_capabilities_endpoint(
    admin_user: AuthenticatedUser = Depends(get_current_admin),
    conn: psycopg.Connection = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    with actor_transaction(conn, admin_user.tenant_id, admin_user.user_id, admin_user.role):
        golden_cnt = conn.execute("SELECT COUNT(*) FROM agent_core.golden_sql_examples").fetchone()[0]

    return {
        "llm_runtime": {
            "health": provider_health(
                conn, router=FreeCloudLlmRouter(settings),
                tenant_id=admin_user.tenant_id, admin_id=admin_user.user_id,
            ),
            "timeout_seconds": settings.llm_timeout_seconds,
            "max_query_rows": settings.max_query_rows,
            "statement_timeout_ms": settings.statement_timeout_ms,
            "max_explain_cost": settings.max_explain_cost,
            "max_plan_rows": settings.max_plan_rows,
        },
        "golden_examples_count": int(golden_cnt or 0),
        "builtin_golden_count": len(GOLDEN_EXAMPLES),
        "roles": [
            {
                "role": cap.role,
                "db_role": cap.db_role,
                "allowed_views": list(cap.allowed_views),
                "allowed_tools": list(cap.allowed_tools),
                "can_export_csv": cap.can_export_csv,
                "can_manage_roles": cap.can_manage_roles,
                "can_trigger_ingestion": cap.can_trigger_ingestion,
                "description": cap.description,
            }
            for cap in ROLE_CAPABILITIES.values()
        ],
        "semantic_catalog": [
            {
                "view_name": doc.view_name,
                "description": doc.description,
                "date_column": doc.date_column,
                "columns": [c.strip() for c in doc.columns.split(",") if c.strip()],
            }
            for doc in _VIEW_DOCS.values()
        ],
    }


@router.post("/model/provider-check")
async def admin_model_provider_check(
    request: Request,
    admin_user: AuthenticatedUser = Depends(get_current_admin),
    conn: psycopg.Connection = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    router = FreeCloudLlmRouter(settings, client=getattr(request.state, "planner_client", None),
                               budget=getattr(request.state, "planner_budget", None), user_id=admin_user.user_id)
    tenant_id, admin_id = admin_user.tenant_id, admin_user.user_id
    if router.configured_for(tenant_id):
        check = await check_provider(router, tenant_id)
        record_provider_check(
            conn, tenant_id=tenant_id, admin_id=admin_id, model=settings.groq_sql_model, check=check,
        )
    return provider_health(conn, router=router, tenant_id=tenant_id, admin_id=admin_id)


@router.get("/model/golden-sql")
def admin_list_golden_sql(
    q: str = "",
    admin_user: AuthenticatedUser = Depends(get_current_admin),
    conn: psycopg.Connection = Depends(get_db_conn),
) -> dict[str, Any]:
    with actor_transaction(conn, admin_user.tenant_id, admin_user.user_id, admin_user.role):
        cnt = conn.execute("SELECT COUNT(*) FROM agent_core.golden_sql_examples WHERE is_builtin").fetchone()[0]
        if int(cnt or 0) == 0:
            seed_golden_examples(conn, tenant_id=admin_user.tenant_id)
        clean_q = q.strip()
        if clean_q:
            rows = conn.execute(
                """
                SELECT example_id, slug, title, question_pattern, target_view,
                       allowed_roles, sql_template, tags_text, created_at, is_builtin
                FROM agent_core.golden_sql_examples
                WHERE search_tsv @@ websearch_to_tsquery('english', %s)
                   OR slug ILIKE %s
                   OR title ILIKE %s
                ORDER BY created_at DESC, slug ASC
                LIMIT 100
                """,
                (clean_q, f"%{clean_q}%", f"%{clean_q}%"),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT example_id, slug, title, question_pattern, target_view,
                       allowed_roles, sql_template, tags_text, created_at, is_builtin
                FROM agent_core.golden_sql_examples
                ORDER BY created_at DESC, slug ASC
                LIMIT 100
                """
            ).fetchall()

    return {
        "examples": [
            {
                "example_id": str(r[0]),
                "slug": r[1],
                "title": r[2],
                "question_pattern": r[3],
                "target_view": r[4],
                "allowed_roles": list(r[5]),
                "sql_template": r[6],
                "tags_text": r[7],
                "created_at": r[8].isoformat() if r[8] else None,
                "is_builtin": bool(r[9]),
            }
            for r in rows
        ]
    }


@router.post("/model/golden-sql", status_code=status.HTTP_201_CREATED)
def admin_create_golden_sql(
    body: GoldenSqlUpsertRequest,
    admin_user: AuthenticatedUser = Depends(get_current_admin),
    conn: psycopg.Connection = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    slug, title, pattern, target_view, roles, normalized_sql, tags = _validate_golden_payload(
        slug=body.slug,
        title=body.title,
        question_pattern=body.question_pattern,
        target_view=body.target_view,
        allowed_roles=body.allowed_roles,
        sql_template=body.sql_template,
        tags_text=body.tags_text,
        settings=settings,
    )
    if any(example.slug == slug for example in GOLDEN_EXAMPLES):
        raise HTTPException(status_code=409, detail="This slug is reserved for a built-in example.")
    example_id = uuid.uuid5(_NAMESPACE, f"{admin_user.tenant_id}:{slug}")
    with actor_transaction(conn, admin_user.tenant_id, admin_user.user_id, admin_user.role):
        row = conn.execute(
            """
            INSERT INTO agent_core.golden_sql_examples (
                example_id, tenant_id, slug, title, question_pattern, target_view,
                allowed_roles, sql_template, tags_text
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s::text[], %s, %s)
            ON CONFLICT (tenant_id, slug) DO NOTHING
            RETURNING example_id, slug, title, question_pattern, target_view,
                      allowed_roles, sql_template, tags_text, created_at
            """,
            (example_id, admin_user.tenant_id, slug, title, pattern, target_view, roles, normalized_sql, tags),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=409, detail="A SQL example already uses that slug.")
    return {
        "status": "saved",
        "example": {
            "example_id": str(row[0]),
            "slug": row[1],
            "title": row[2],
            "question_pattern": row[3],
            "target_view": row[4],
            "allowed_roles": list(row[5]),
            "sql_template": row[6],
            "tags_text": row[7],
            "created_at": row[8].isoformat() if row[8] else None,
        },
    }


@router.patch("/model/golden-sql/{slug}")
def admin_update_golden_sql(
    slug: str,
    body: GoldenSqlPatchRequest,
    admin_user: AuthenticatedUser = Depends(get_current_admin),
    conn: psycopg.Connection = Depends(get_db_conn),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    with actor_transaction(conn, admin_user.tenant_id, admin_user.user_id, admin_user.role):
        existing = conn.execute(
            """
            SELECT slug, title, question_pattern, target_view, allowed_roles, sql_template, tags_text
            FROM agent_core.golden_sql_examples
            WHERE slug = %s AND NOT is_builtin
            FOR UPDATE
            """,
            (slug,),
        ).fetchone()
        if existing is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Golden SQL example not found.")

        c_slug, c_title, c_pattern, c_view, c_roles, c_sql, c_tags = _validate_golden_payload(
            slug=existing[0],
            title=body.title if body.title is not None else existing[1],
            question_pattern=body.question_pattern if body.question_pattern is not None else existing[2],
            target_view=body.target_view if body.target_view is not None else existing[3],
            allowed_roles=body.allowed_roles if body.allowed_roles is not None else list(existing[4]),
            sql_template=body.sql_template if body.sql_template is not None else existing[5],
            tags_text=body.tags_text if body.tags_text is not None else existing[6],
            settings=settings,
        )
        row = conn.execute(
            """
            UPDATE agent_core.golden_sql_examples
               SET title = %s,
                   question_pattern = %s,
                   target_view = %s,
                   allowed_roles = %s::text[],
                   sql_template = %s,
                   tags_text = %s
             WHERE slug = %s AND NOT is_builtin
            RETURNING example_id, slug, title, question_pattern, target_view,
                      allowed_roles, sql_template, tags_text, created_at
            """,
            (c_title, c_pattern, c_view, c_roles, c_sql, c_tags, c_slug),
        ).fetchone()
    assert row is not None
    return {
        "status": "updated",
        "example": {
            "example_id": str(row[0]),
            "slug": row[1],
            "title": row[2],
            "question_pattern": row[3],
            "target_view": row[4],
            "allowed_roles": list(row[5]),
            "sql_template": row[6],
            "tags_text": row[7],
            "created_at": row[8].isoformat() if row[8] else None,
        },
    }


@router.delete("/model/golden-sql/{slug}")
def admin_delete_golden_sql(
    slug: str,
    admin_user: AuthenticatedUser = Depends(get_current_admin),
    conn: psycopg.Connection = Depends(get_db_conn),
) -> dict[str, str]:
    with actor_transaction(conn, admin_user.tenant_id, admin_user.user_id, admin_user.role):
        cur = conn.execute("DELETE FROM agent_core.golden_sql_examples WHERE slug = %s AND NOT is_builtin", (slug,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Golden SQL example not found.")
    return {"status": "deleted", "slug": slug}


@router.get("/model/memory")
def admin_list_context_memory(
    admin_user: AuthenticatedUser = Depends(get_current_admin),
    conn: psycopg.Connection = Depends(get_db_conn),
) -> dict[str, Any]:
    """Return context activity without conversation contents, titles, or user identities."""
    with actor_transaction(conn, admin_user.tenant_id, admin_user.user_id, admin_user.role):
        rows = conn.execute(
            """
            WITH recent AS (
                SELECT t.thread_id, t.tenant_id, t.access_role, t.context_generation, t.created_at, t.updated_at
                FROM agent_core.chat_threads t
                JOIN auth_core.users u ON u.user_id = t.user_id AND u.tenant_id = t.tenant_id
                WHERE t.tenant_id = %s AND t.access_role = u.role AND u.is_active AND u.is_verified
                ORDER BY t.updated_at DESC, t.thread_id
                LIMIT 30
            )
            SELECT r.thread_id, r.access_role, r.context_generation, r.created_at, r.updated_at,
                   counts.turn_count, latest.status
            FROM recent r
            LEFT JOIN LATERAL (
                SELECT count(*) AS turn_count FROM agent_core.chat_messages m
                WHERE m.thread_id = r.thread_id AND m.tenant_id = r.tenant_id
                  AND m.context_generation = r.context_generation AND m.role = 'user'
            ) counts ON true
            LEFT JOIN LATERAL (
                SELECT m.status FROM agent_core.chat_messages m
                WHERE m.thread_id = r.thread_id AND m.tenant_id = r.tenant_id
                  AND m.context_generation = r.context_generation
                ORDER BY m.created_at DESC, m.message_id DESC LIMIT 1
            ) latest ON true
            ORDER BY r.updated_at DESC, r.thread_id
            """,
            (admin_user.tenant_id,),
        ).fetchall()
    keys = ("thread_id", "user_role", "context_generation", "created_at", "updated_at", "turn_count", "latest_status")
    return {"threads": [dict(zip(keys, row, strict=True)) for row in rows]}


@router.post("/ingestion/sync", include_in_schema=False)
@router.post("/model/golden-sql/refresh")
def admin_sync_training_and_data(
    admin_user: AuthenticatedUser = Depends(get_current_admin),
    conn: psycopg.Connection = Depends(get_db_conn),
) -> dict[str, Any]:
    """Refresh curated examples without invoking operator database tools."""
    with actor_transaction(conn, admin_user.tenant_id, admin_user.user_id, admin_user.role):
        golden_synced = seed_golden_examples(conn, tenant_id=admin_user.tenant_id)
    return {
        "status": "synced",
        "golden_examples_synced": golden_synced,
    }


@router.post("/otp/test")
def admin_test_otp_delivery(
    body: TestOtpEmailRequest | None = None,
    admin_user: AuthenticatedUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    """Send a diagnostic 6-digit OTP email through the active provider (brevo / gmail_api / console)."""
    target_email = (body.to_email.strip() if body and body.to_email else "") or admin_user.email
    try:
        sender = get_email_otp_sender(settings)
        receipt = sender.send_otp(
            to_email=target_email,
            username=admin_user.username,
            otp_code=generate_numeric_otp(6),
            expires_minutes=settings.otp_ttl_minutes,
        )
    except EmailDeliveryError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not reach the email provider. Try again shortly.",
        ) from exc
    return {
        "status": "sent",
        "provider": settings.email_otp_provider,
        "recipient": target_email,
        "receipt": receipt,
    }
