"""Admin-only draft lifecycle and approved reference sources."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from typing import Any

import psycopg
from fastapi import APIRouter, Depends, HTTPException
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, HttpUrl

from app.agent.coaching import FIXTURES, evaluate_guidance
from app.api.auth_routes import get_current_admin, get_db_conn
from app.auth.rbac import AppRole
from app.auth.service import AuthenticatedUser
from app.db.connection import actor_transaction
from app.security.dlp import scan_and_redact

router = APIRouter(prefix="/model")


class StudioRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class SourceRequest(StudioRequest):
    title: str = Field(min_length=1, max_length=120)
    publisher: str = Field(min_length=1, max_length=120)
    source_url: HttpUrl
    edition: str = Field(min_length=1, max_length=60)
    permitted_use: str = Field(min_length=1, max_length=240)
    verified_on: date
    supports: str = Field(min_length=1, max_length=450)


class GuidanceRequest(StudioRequest):
    title: str = Field(min_length=1, max_length=120)
    question_pattern: str = Field(min_length=3, max_length=160)
    instruction: str = Field(min_length=3, max_length=600)
    feedback: str = Field(default="", max_length=500)
    fixture_id: str = Field(min_length=1, max_length=50)
    sql_template: str = Field(min_length=1, max_length=3000)
    allowed_roles: list[AppRole] = Field(min_length=1, max_length=4)
    source_id: uuid.UUID | None = None


class RevisionRequest(StudioRequest):
    revision: int = Field(ge=1)


class EditGuidanceRequest(GuidanceRequest, RevisionRequest):
    pass


def _require_reference_text(*values: str) -> None:
    for value in values:
        if scan_and_redact(value, redact_emails=True).findings:
            raise HTTPException(422, "Remove payment details, email addresses, and other sensitive data from Studio text.")


def _validated_draft(conn: psycopg.Connection, tenant_id: uuid.UUID, body: GuidanceRequest) -> tuple:
    fixture = FIXTURES.get(body.fixture_id)
    if fixture is None:
        raise HTTPException(422, "Choose an available synthetic fixture.")
    roles = list(dict.fromkeys(body.allowed_roles))
    if any(role not in fixture.allowed_roles for role in roles):
        raise HTTPException(422, "Choose roles with access to the fixture view. Use the aggregate fixture for Executive Viewer.")
    _require_reference_text(body.title, body.question_pattern, body.instruction, body.feedback, body.sql_template)
    if body.source_id and not conn.execute(
        "SELECT 1 FROM agent_core.studio_sources WHERE tenant_id = %s AND source_id = %s",
        (tenant_id, body.source_id),
    ).fetchone():
        raise HTTPException(422, "Choose a source registered in this workspace.")
    return (
        body.title, body.question_pattern, body.instruction, body.feedback, fixture.id, body.sql_template,
        roles, body.source_id,
    )


def _draft_for_update(cursor, admin: AuthenticatedUser, guidance_id: uuid.UUID, revision: int) -> dict[str, Any]:
    cursor.execute(
        "SELECT * FROM agent_core.studio_guidance WHERE tenant_id = %s AND guidance_id = %s FOR UPDATE",
        (admin.tenant_id, guidance_id),
    )
    row = cursor.fetchone()
    if row is None:
        raise HTTPException(404, "Guidance was not found.")
    if row["revision"] != revision:
        raise HTTPException(409, "This guidance changed. Refresh Studio and review the current draft.")
    return row


@router.get("/sources")
def list_sources(
    admin: AuthenticatedUser = Depends(get_current_admin), conn: psycopg.Connection = Depends(get_db_conn),
) -> dict:
    with actor_transaction(conn, admin.tenant_id, admin.user_id, admin.role), conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            """
            SELECT source_id, title, publisher, source_url, edition, permitted_use, verified_on, supports
            FROM agent_core.studio_sources WHERE tenant_id = %s ORDER BY created_at DESC LIMIT 100
            """,
            (admin.tenant_id,),
        )
        return {"sources": cursor.fetchall()}


@router.post("/sources", status_code=201)
def register_source(
    body: SourceRequest, admin: AuthenticatedUser = Depends(get_current_admin),
    conn: psycopg.Connection = Depends(get_db_conn),
) -> dict:
    url = body.source_url
    if url.scheme != "https" or url.username or url.password or url.query is not None:
        raise HTTPException(422, "Use a public HTTPS reference URL without credentials or query parameters.")
    if body.verified_on > datetime.now(timezone.utc).date():
        raise HTTPException(422, "The verification date cannot be in the future.")
    _require_reference_text(body.title, body.publisher, body.edition, body.permitted_use, body.supports, str(url))
    source_id = uuid.uuid4()
    try:
        with actor_transaction(conn, admin.tenant_id, admin.user_id, admin.role):
            conn.execute(
                """
                INSERT INTO agent_core.studio_sources
                    (tenant_id, source_id, title, publisher, source_url, edition, permitted_use, verified_on, supports, recorded_by)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (admin.tenant_id, source_id, body.title, body.publisher, str(url), body.edition,
                 body.permitted_use, body.verified_on, body.supports, admin.user_id),
            )
    except psycopg.errors.UniqueViolation as exc:
        raise HTTPException(409, "That source and edition are already registered.") from exc
    return {"source_id": source_id}


@router.get("/guidance")
def list_guidance(
    admin: AuthenticatedUser = Depends(get_current_admin), conn: psycopg.Connection = Depends(get_db_conn),
) -> dict:
    with actor_transaction(conn, admin.tenant_id, admin.user_id, admin.role), conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            "SELECT * FROM agent_core.studio_guidance WHERE tenant_id = %s ORDER BY updated_at DESC LIMIT 100",
            (admin.tenant_id,),
        )
        rows = cursor.fetchall()
    return {"guidance": rows, "fixtures": [fixture.description() for fixture in FIXTURES.values()]}


@router.post("/guidance", status_code=201)
def create_guidance(
    body: GuidanceRequest, admin: AuthenticatedUser = Depends(get_current_admin),
    conn: psycopg.Connection = Depends(get_db_conn),
) -> dict:
    with actor_transaction(conn, admin.tenant_id, admin.user_id, admin.role), conn.cursor(row_factory=dict_row) as cursor:
        values = _validated_draft(conn, admin.tenant_id, body)
        cursor.execute(
            """
            INSERT INTO agent_core.studio_guidance (
                tenant_id, guidance_id, title, question_pattern, instruction, feedback, fixture_id,
                sql_template, allowed_roles, source_id, created_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (admin.tenant_id, uuid.uuid4(), *values, admin.user_id),
        )
        return {"guidance": cursor.fetchone()}


@router.patch("/guidance/{guidance_id}")
def edit_guidance(
    guidance_id: uuid.UUID, body: EditGuidanceRequest, admin: AuthenticatedUser = Depends(get_current_admin),
    conn: psycopg.Connection = Depends(get_db_conn),
) -> dict:
    with actor_transaction(conn, admin.tenant_id, admin.user_id, admin.role), conn.cursor(row_factory=dict_row) as cursor:
        row = _draft_for_update(cursor, admin, guidance_id, body.revision)
        if row["state"] not in {"draft", "evaluated"}:
            raise HTTPException(409, "Start a new draft to revise published or retired guidance.")
        values = _validated_draft(conn, admin.tenant_id, body)
        cursor.execute(
            """
            UPDATE agent_core.studio_guidance SET title = %s, question_pattern = %s, instruction = %s, feedback = %s,
                fixture_id = %s, sql_template = %s, allowed_roles = %s, source_id = %s, state = 'draft',
                evaluation = NULL, evaluated_at = NULL, evaluated_by = NULL, revision = revision + 1, updated_at = now()
            WHERE tenant_id = %s AND guidance_id = %s RETURNING *
            """,
            (*values, admin.tenant_id, guidance_id),
        )
        return {"guidance": cursor.fetchone()}


@router.post("/guidance/{guidance_id}/evaluate")
def evaluate_draft(
    guidance_id: uuid.UUID, body: RevisionRequest, admin: AuthenticatedUser = Depends(get_current_admin),
    conn: psycopg.Connection = Depends(get_db_conn),
) -> dict:
    with actor_transaction(conn, admin.tenant_id, admin.user_id, admin.role), conn.cursor(row_factory=dict_row) as cursor:
        row = _draft_for_update(cursor, admin, guidance_id, body.revision)
        if row["state"] not in {"draft", "evaluated"} or row["fixture_id"] not in FIXTURES:
            raise HTTPException(409, "This revision cannot be evaluated. Start a new draft.")
        evaluation = evaluate_guidance(FIXTURES[row["fixture_id"]], row["sql_template"], row["allowed_roles"])
        cursor.execute(
            """
            UPDATE agent_core.studio_guidance SET state = 'evaluated', evaluation = %s,
                evaluated_at = now(), evaluated_by = %s, updated_at = now()
            WHERE tenant_id = %s AND guidance_id = %s RETURNING *
            """,
            (Jsonb(evaluation), admin.user_id, admin.tenant_id, guidance_id),
        )
        return {"guidance": cursor.fetchone()}


@router.post("/guidance/{guidance_id}/publish")
def publish_guidance(
    guidance_id: uuid.UUID, body: RevisionRequest, admin: AuthenticatedUser = Depends(get_current_admin),
    conn: psycopg.Connection = Depends(get_db_conn),
) -> dict:
    with actor_transaction(conn, admin.tenant_id, admin.user_id, admin.role), conn.cursor(row_factory=dict_row) as cursor:
        row = _draft_for_update(cursor, admin, guidance_id, body.revision)
        if row["state"] == "published":
            return {"guidance": row}
        fixture = FIXTURES.get(row["fixture_id"])
        if row["state"] != "evaluated" or not (row["evaluation"] or {}).get("passed") or fixture is None:
            raise HTTPException(409, "This revision must pass evaluation before publishing.")
        cursor.execute(
            """
            UPDATE agent_core.studio_guidance SET state = 'published', published_by = %s,
                published_at = now(), updated_at = now() WHERE tenant_id = %s AND guidance_id = %s RETURNING *
            """,
            (admin.user_id, admin.tenant_id, guidance_id),
        )
        published = cursor.fetchone()
        cursor.execute(
            """
            INSERT INTO agent_core.studio_published_guidance
                (tenant_id, guidance_id, question_pattern, instruction, target_view, allowed_roles, published_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (admin.tenant_id, guidance_id, row["question_pattern"], row["instruction"], fixture.view,
             row["allowed_roles"], published["published_at"]),
        )
        return {"guidance": published}


@router.post("/guidance/{guidance_id}/retire")
def retire_guidance(
    guidance_id: uuid.UUID, body: RevisionRequest, admin: AuthenticatedUser = Depends(get_current_admin),
    conn: psycopg.Connection = Depends(get_db_conn),
) -> dict:
    with actor_transaction(conn, admin.tenant_id, admin.user_id, admin.role), conn.cursor(row_factory=dict_row) as cursor:
        row = _draft_for_update(cursor, admin, guidance_id, body.revision)
        if row["state"] == "retired":
            return {"guidance": row}
        if row["state"] != "published":
            raise HTTPException(409, "Only published guidance can be retired.")
        cursor.execute(
            "DELETE FROM agent_core.studio_published_guidance WHERE tenant_id = %s AND guidance_id = %s",
            (admin.tenant_id, guidance_id),
        )
        cursor.execute(
            """UPDATE agent_core.studio_guidance SET state = 'retired', updated_at = now()
               WHERE tenant_id = %s AND guidance_id = %s RETURNING *""",
            (admin.tenant_id, guidance_id),
        )
        return {"guidance": cursor.fetchone()}
