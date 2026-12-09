"""Evaluate authored guidance with fixed, read-only fixtures and retrieve published guidance."""

from __future__ import annotations

import sqlite3
import uuid
from contextlib import closing
from dataclasses import dataclass
from typing import Any

from app.auth.rbac import VALID_ROLES, AppRole, get_role_capability
from app.db.connection import actor_transaction


@dataclass(frozen=True)
class CoachingFixture:
    id: str
    name: str
    view: str
    question: str
    matching_terms: str
    instruction: str
    columns: tuple[tuple[str, str], ...]
    rows: tuple[tuple, ...]
    template: str
    expected_minor: int
    variation_minor: int

    @property
    def allowed_roles(self) -> list[AppRole]:
        return [role for role in VALID_ROLES if self.view in get_role_capability(role).allowed_views]

    def description(self) -> dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "view": self.view, "question": self.question,
            "instruction": self.instruction, "template": self.template,
            "matching_terms": self.matching_terms,
            "allowed_roles": self.allowed_roles, "expected_minor": self.expected_minor,
            "date_range": "Nov 2–8, 2026", "currency": "USD",
        }


SETTLED_WEEK = CoachingFixture(
    id="settled-usd-week",
    name="Weekly settled volume · payment view",
    view="bi_views.v_bi_txn_summary",
    question="What was the settled USD payment volume for the week of November 2–8?",
    matching_terms="settled payment volume",
    instruction="For settled payment volume, sum gross amounts for settled captures and sales in the requested currency and period.",
    columns=(("effective_date", "TEXT"), ("currency", "TEXT"), ("txn_type", "TEXT"), ("status", "TEXT"),
             ("gross_amount_minor", "INTEGER")),
    rows=(
        ("2026-11-02", "USD", "capture", "settled", 8_000_000),
        ("2026-11-08", "USD", "sale", "settled", 2_942_050),
        ("2026-11-06", "USD", "refund", "settled", 120_000),
        ("2026-11-07", "USD", "sale", "pending", 250_000),
        ("2026-11-07", "EUR", "capture", "settled", 400_000),
        ("2026-11-01", "USD", "capture", "settled", 80_000),
        ("2026-11-09", "USD", "sale", "settled", 90_000),
    ),
    template=(
        "SELECT currency, SUM(gross_amount_minor) AS gpv_minor\n"
        "FROM bi_views.v_bi_txn_summary\n"
        "WHERE effective_date >= '2026-11-02' AND effective_date < '2026-11-09'\n"
        "  AND currency = 'USD' AND status = 'settled' AND txn_type IN ('capture', 'sale')\n"
        "GROUP BY currency"
    ),
    expected_minor=10_942_050,
    variation_minor=9_500,
)

EXECUTIVE_WEEK = CoachingFixture(
    id="executive-usd-week",
    name="Weekly settled volume · executive aggregates",
    view="bi_views.v_bi_exec_kpis",
    question="What was the eligible settled USD volume for the executive dashboard for November 2–8?",
    matching_terms="settled volume executive",
    instruction="For executive settlement metrics, use the approved aggregate KPI view and sum its settled payment volume across eligible cohorts.",
    columns=(("kpi_date", "TEXT"), ("currency", "TEXT"), ("merchant_tier", "TEXT"), ("gpv_minor", "INTEGER")),
    rows=(
        ("2026-11-02", "USD", "smb", 9_500_000),
        ("2026-11-08", "USD", "enterprise", 630_500),
        ("2026-11-07", "EUR", "mid_market", 400_000),
        ("2026-11-01", "USD", "smb", 80_000),
        ("2026-11-09", "USD", "smb", 90_000),
    ),
    template=(
        "SELECT currency, SUM(gpv_minor) AS gpv_minor\n"
        "FROM bi_views.v_bi_exec_kpis\n"
        "WHERE kpi_date >= '2026-11-02' AND kpi_date < '2026-11-09' AND currency = 'USD'\n"
        "GROUP BY currency"
    ),
    expected_minor=10_130_500,
    variation_minor=12_500,
)

FIXTURES = {fixture.id: fixture for fixture in (SETTLED_WEEK, EXECUTIVE_WEEK)}


def fixture_result(
    fixture: CoachingFixture, normalized_sql: str, *, varied: bool = False,
) -> tuple[int | None, str]:
    """Run an already validated SELECT against a small, in-memory reference dataset."""
    table = fixture.view.split(".")[1]
    columns = ", ".join(f"{name} {kind}" for name, kind in fixture.columns)
    rows = list(fixture.rows)
    if varied:
        rows[0] = (*rows[0][:-1], rows[0][-1] + fixture.variation_minor)

    def authorize(action, name, value, database, _source):
        if action == sqlite3.SQLITE_SELECT:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ and database == "bi_views" and name == table:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_FUNCTION and value in {"sum", "coalesce"}:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    with closing(sqlite3.connect(":memory:")) as conn:
        conn.execute("ATTACH DATABASE ':memory:' AS bi_views")
        conn.execute(f"CREATE TABLE bi_views.{table} ({columns})")
        marks = ", ".join("?" for _ in fixture.columns)
        conn.executemany(f"INSERT INTO bi_views.{table} VALUES ({marks})", rows)
        conn.execute("PRAGMA query_only = ON")
        conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 128_000)
        conn.set_authorizer(authorize)
        conn.set_progress_handler(lambda: 1, 20_000)
        try:
            cursor = conn.execute(normalized_sql)
            names = tuple(column[0] for column in cursor.description)
            result = cursor.fetchmany(2)
        except sqlite3.Error:
            return None, "fixture_sql_unavailable"
    if names != ("currency", "gpv_minor") or len(result) != 1 or result[0][0] != "USD" or type(result[0][1]) is not int:
        return None, "unexpected_result_shape"
    return result[0][1], "compared"


def evaluate_guidance(fixture: CoachingFixture, sql: str, roles: list[AppRole]) -> dict[str, Any]:
    from app.security.pglast_gate import validate_and_normalize_sql

    results = []
    cases = []
    execution_sql = None
    for role in VALID_ROLES:
        selected = role in roles
        permitted = role in fixture.allowed_roles
        code = "outside_draft_scope" if permitted else "view_forbidden"
        if selected and permitted:
            validation = validate_and_normalize_sql(sql, role=role, max_rows=25)
            if not validation.allowed:
                code = validation.code or "sql_validation_failed"
            elif validation.referenced_views != (fixture.view,):
                code = "unexpected_fixture_view"
            else:
                code = "passed"
                execution_sql = validation.normalized_sql
        results.append({"role": role, "selected": selected, "view_permitted": permitted, "result": code})

    if execution_sql is not None and all(not item["selected"] or item["result"] == "passed" for item in results):
        for name, offset in (("Reference week", 0), ("Reference week with a changed amount", fixture.variation_minor)):
            actual, code = fixture_result(fixture, execution_sql, varied=bool(offset))
            expected = fixture.expected_minor + offset
            cases.append({
                "name": name, "expected_minor": expected, "actual_minor": actual,
                "result": ("passed" if actual == expected else "mismatch") if code == "compared" else code,
            })
    return {"passed": bool(cases) and all(case["result"] == "passed" for case in cases), "roles": results, "cases": cases}


def retrieve_published_guidance(
    conn: Any, *, tenant_id: uuid.UUID, user_id: uuid.UUID, role: AppRole, question: str,
) -> list[dict[str, str]]:
    """Retrieve at most two matching entries, scoped to the current tenant, role and permitted views."""
    with actor_transaction(conn, tenant_id, user_id, role):
        rows = conn.execute(
            """
            SELECT question_pattern, instruction, target_view
            FROM agent_core.studio_published_guidance
            WHERE tenant_id = %s AND %s = ANY(allowed_roles) AND target_view = ANY(%s::text[])
              AND to_tsvector('english', %s) @@ plainto_tsquery('english', question_pattern)
            ORDER BY numnode(plainto_tsquery('english', question_pattern)) DESC, published_at DESC, guidance_id
            LIMIT 2
            """,
            (tenant_id, role, list(get_role_capability(role).allowed_views), question),
        ).fetchall()
    return [{"question": row[0], "instruction": row[1], "view": row[2]} for row in rows]
