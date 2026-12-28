"""Live Neon PostgreSQL 18 Phase 3 E2E tests: SSE streaming, multi-turn context, HITL, CSV export & isolation."""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

import httpx
import psycopg
import admin_flow
import pytest
from fastapi.testclient import TestClient

from app.agent.llm_router import FreeCloudLlmRouter, PromptGuardResult, SqlGenerationDecision
from app.api.auth_routes import get_settings_dep
from app.api import chat_routes
from app.api.chat_routes import get_llm_router
from app.auth.bootstrap import upsert_verified_user
from app.config import Settings
from app.db.connection import connect_direct
from app.db.migrate import apply_migrations
from app.ingestion.verified_importer import run_reference_ingestion, seed_synthetic_acquiring_ledger
from app.main import create_app

class _ScriptedLlmRouter(FreeCloudLlmRouter):
    """Deterministic scripted LLM router driving real Neon PG 18 execution without network flakiness."""

    def __init__(self, settings: Settings) -> None:
        super().__init__(settings)
        self.recorded_histories: list[list[dict[str, str]]] = []
        self.recorded_dynamic_tails: list[str] = []

    async def check_prompt_guard(self, text: str) -> PromptGuardResult:
        # Delegate only to heuristic check cleanly offline
        return PromptGuardResult(blocked=False, source="test_scripted", score=0.0)

    async def generate_sql_plan(
        self,
        *,
        tenant_id: uuid.UUID,
        static_system_prompt: str,
        conversation_history: list[dict[str, str]],
        dynamic_tail_prompt: str,
        user_question: str,
        model_id: str | None = None,
    ) -> SqlGenerationDecision:
        self.recorded_histories.append(list(conversation_history))
        self.recorded_dynamic_tails.append(dynamic_tail_prompt)
        q_lower = user_question.lower()

        if "ambiguous" in q_lower:
            return SqlGenerationDecision(
                status="clarify",
                sql="",
                clarification_question="Which metric and timeframe would you like to inspect?",
                clarification_chips=("Settled GPV (Last 30d)", "Authorization Approval Rate"),
                reason="",
                target_view="bi_views.v_bi_txn_summary",
                metric_focus="",
                date_window_label="",
                preferred_chart_type="auto",
                provider="groq",
                model="openai/gpt-oss-120b",
            )

        if "heavy scan" in q_lower:
            return SqlGenerationDecision(
                status="sql",
                sql=(
                    "SELECT merchant_code, '=CMD(''calc'')' AS payload_probe, currency, "
                    "gross_amount_minor, minor_unit_exponent "
                    "FROM bi_views.v_bi_txn_summary "
                    "WHERE posted_at >= CURRENT_DATE - INTERVAL '365 days' "
                    "ORDER BY gross_amount_minor DESC LIMIT 50"
                ),
                clarification_question="",
                clarification_chips=(),
                reason="",
                target_view="bi_views.v_bi_txn_summary",
                metric_focus="Transaction volume scan",
                date_window_label="365 days",
                preferred_chart_type="table",
                provider="groq",
                model="openai/gpt-oss-120b",
            )

        if "executive kpis" in q_lower:
            return SqlGenerationDecision(
                status="sql",
                sql=(
                    "SELECT currency, SUM(gpv_minor) AS gpv_minor, SUM(settled_txn_count) AS settled_txn_count "
                    "FROM bi_views.v_bi_exec_kpis "
                    "WHERE posted_at >= CURRENT_DATE - INTERVAL '90 days' "
                    "GROUP BY currency LIMIT 20"
                ),
                clarification_question="",
                clarification_chips=(),
                reason="",
                target_view="bi_views.v_bi_exec_kpis",
                metric_focus="Executive KPIs",
                date_window_label="90 days",
                preferred_chart_type="bar",
                provider="groq",
                model="openai/gpt-oss-120b",
            )

        return SqlGenerationDecision(
            status="sql",
            sql=(
                "SELECT merchant_code, '=CMD(''calc'')' AS payload_probe, currency, "
                "minor_unit_exponent, gross_amount_minor "
                "FROM bi_views.v_bi_txn_summary "
                "WHERE posted_at >= CURRENT_DATE - INTERVAL '30 days' "
                "ORDER BY gross_amount_minor DESC LIMIT 10"
            ),
            clarification_question="",
            clarification_chips=(),
            reason="",
            target_view="bi_views.v_bi_txn_summary",
            metric_focus="Settled volume",
            date_window_label="30 days",
            preferred_chart_type="bar",
            provider="groq",
            model="openai/gpt-oss-120b",
        )


def _parse_sse_events(body_text: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for line in body_text.splitlines():
        if line.startswith("data: "):
            payload = line[6:].strip()
            if payload == "[DONE]":
                continue
            events.append(json.loads(payload))
    return events


def _login(client: TestClient, identifier: str, password: str) -> None:
    resp = client.post("/api/v1/auth/login", json={"identifier": identifier, "password": password})
    assert resp.status_code == 200, resp.text


@pytest.mark.db
@pytest.mark.runtime
def test_chat_sse_clarification_hitl_approval_csv_and_isolation_on_neon(monkeypatch: pytest.MonkeyPatch) -> None:
    test_tenant = uuid.UUID("11111111-1111-4111-8111-111111111111")
    with connect_direct() as conn:
        apply_migrations(conn)
        run_reference_ingestion(conn, offline=True)
        seed_synthetic_acquiring_ledger(conn, tenant_id=test_tenant)

        # Ensure bi_readonly_role cannot access agent_core
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with conn.transaction() as tx:
                conn.execute("SET LOCAL ROLE bi_readonly_role")
                conn.execute("SELECT * FROM agent_core.chat_threads")
                raise psycopg.Rollback(tx)

    settings = Settings(
        app_env="test",
        default_tenant_id=test_tenant,
        jwt_secret_key="test-jwt-secret-key-at-least-32-chars!!",
        otp_hmac_secret="test-otp-hmac-secret-at-least-32-chars!",
        access_token_ttl_minutes=15,
        refresh_token_ttl_days=7,
        otp_ttl_minutes=10,
        otp_max_attempts=5,
        otp_resend_cooldown_seconds=0,
        cookie_secure=False,
        email_otp_provider="console",
        gmail_sender_email="",
        gmail_oauth_client_id="",
        gmail_oauth_client_secret="",
        gmail_oauth_refresh_token="",
        brevo_api_key="",
        brevo_sender_email="",
        max_explain_cost=50000.0,
        max_plan_rows=25000,
    )
    scripted = _ScriptedLlmRouter(settings)
    app = create_app()
    app.dependency_overrides[get_settings_dep] = lambda: settings
    app.dependency_overrides[get_llm_router] = lambda: scripted

    suffix = uuid.uuid4().hex[:8]
    password = "StrongFintechPass!2026"
    users = {
        "analyst": (f"fa_{suffix}", f"fa_{suffix}@example.com", "finance_analyst"),
        "exec": (f"ev_{suffix}", f"ev_{suffix}@example.com", "executive_viewer"),
        "compliance": (f"co_{suffix}", f"co_{suffix}@example.com", "compliance_officer"),
    }
    with connect_direct() as conn:
        for uname, uemail, urole in users.values():
            upsert_verified_user(
                conn,
                username=uname,
                email=uemail,
                password=password,
                role=urole,  # type: ignore[arg-type]
                tenant_id=test_tenant,
            )

    analyst_client = TestClient(app)
    _login(analyst_client, users["analyst"][0], password)

    # 1. Ambiguous prompt emits clarification chips
    clarify_resp = analyst_client.post("/api/v1/chat/stream", json={"question": "Show top merchants (ambiguous)"})
    assert clarify_resp.status_code == 200
    assert clarify_resp.headers.get("x-vercel-ai-ui-message-stream") == "v1"
    clarify_events = _parse_sse_events(clarify_resp.text)
    clarify_evt = next((e for e in clarify_events if e["type"] == "data-clarification"), None)
    assert clarify_evt is not None, f"Missing data-clarification in {clarify_events}"
    thread_id = clarify_evt["data"]["thread_id"]
    assert "Settled GPV (Last 30d)" in clarify_evt["data"]["clarification_chips"]

    # 2. Follow-up on same thread executes real Neon PG 18 query + retains multi-turn history + provenance
    exec_resp = analyst_client.post(
        "/api/v1/chat/stream",
        json={"question": "Settled GPV (Last 30d)", "thread_id": thread_id},
    )
    assert exec_resp.status_code == 200
    exec_events = _parse_sse_events(exec_resp.text)
    prov_evt = next((e for e in exec_events if e["type"] == "data-provenance"), None)
    assert prov_evt is not None, f"Missing data-provenance in {exec_events}"
    assert "normalized_sql" not in prov_evt["data"]
    assert "referenced_views" not in prov_evt["data"]
    assert "bi_views." not in prov_evt["data"]["plain_english_sql"]
    viz_evt = next((e for e in exec_events if e["type"] == "data-visualization"), None)
    assert viz_evt is not None, f"Missing data-visualization in {exec_events}"
    audit_id = prov_evt["data"]["audit_id"]
    assert len(prov_evt["data"]["sql_hash_sha256"]) == 64
    assert viz_evt["data"]["rows"]
    assert all("gpv_minor" in row and "currency" in row for row in viz_evt["data"]["rows"])
    assert len(scripted.recorded_histories[-1]) >= 2

    # 2b. Overview endpoint returns 30d KPI cards, chart & starter prompts
    ov_resp = analyst_client.get("/api/v1/chat/overview")
    assert ov_resp.status_code == 200, ov_resp.text
    ov_data = ov_resp.json()
    assert ov_data["kpi_cards"] and ov_data["starter_prompts"]

    # 3. OWASP-sanitized CSV download works for finance_analyst (`'=CMD('calc')` neutralized)
    csv_resp = analyst_client.get(f"/api/v1/chat/runs/{audit_id}/export.csv")
    assert csv_resp.status_code == 200
    file_hash = hashlib.sha256(csv_resp.content).hexdigest()
    assert csv_resp.headers["x-export-sha256"] == prov_evt["data"]["result_sha256"] == file_hash
    assert analyst_client.get(f"/api/v1/chat/runs/{audit_id}/export.csv").content == csv_resp.content

    # The formula probe is a merchant detail field, absent from currency totals.
    detail = analyst_client.post("/api/v1/chat/stream", json={"question": "Show merchant transaction details"})
    detail_id = next(e["data"]["audit_id"] for e in _parse_sse_events(detail.text) if e["type"] == "data-provenance")
    detail_csv = analyst_client.get(f"/api/v1/chat/runs/{detail_id}/export.csv")
    assert detail_csv.status_code == 200
    assert "'=CMD('calc')" in detail_csv.text

    # 4. Simulate lower EXPLAIN threshold to trigger real HITL approval pause
    settings_hitl = Settings(
        **{**settings.__dict__, "max_explain_cost": 0.01, "max_plan_rows": 0}
    )
    app.dependency_overrides[get_settings_dep] = lambda: settings_hitl
    hitl_resp = analyst_client.post("/api/v1/chat/stream", json={"question": "Run heavy scan across all transactions"})
    assert hitl_resp.status_code == 200
    hitl_events = _parse_sse_events(hitl_resp.text)
    hitl_evt = next((e for e in hitl_events if e["type"] == "data-hitl-approval"), None)
    assert hitl_evt is not None, f"Missing data-hitl-approval in {hitl_events}"
    approval_id = hitl_evt["data"]["approval_id"]

    # Reset cost threshold back cleanly
    app.dependency_overrides[get_settings_dep] = lambda: settings

    # 5. executive_viewer CANNOT list or approve HITL and CANNOT export CSV (403 Forbidden), CANNOT read analyst thread (404)
    exec_client = TestClient(app)
    _login(exec_client, users["exec"][0], password)
    assert analyst_client.get("/api/v1/chat/approvals").status_code == 403
    assert exec_client.get("/api/v1/chat/approvals").status_code == 403
    assert exec_client.post(f"/api/v1/chat/approvals/{approval_id}", json={"decision": "approve"}).status_code == 403
    assert exec_client.get(f"/api/v1/chat/runs/{audit_id}/export.csv").status_code == 403
    assert exec_client.get(f"/api/v1/chat/threads/{thread_id}").status_code == 404

    # executive_viewer CAN load k-anonymous overview & query v_bi_exec_kpis
    assert exec_client.get("/api/v1/chat/overview").status_code == 200
    ev_chat = exec_client.post("/api/v1/chat/stream", json={"question": "Show executive kpis"})
    assert ev_chat.status_code == 200
    ev_events = _parse_sse_events(ev_chat.text)
    assert any(e["type"] == "data-provenance" for e in ev_events)

    # 6. compliance_officer CAN list, approve and execute the paused HITL query (without raw SQL exposure)
    co_client = TestClient(app)
    _login(co_client, users["compliance"][0], password)
    q_list = co_client.get("/api/v1/chat/approvals")
    assert q_list.status_code == 200, q_list.text
    listed = q_list.json()["approvals"]
    assert any(a["approval_id"] == approval_id and "proposed_sql" not in a for a in listed)

    from unittest.mock import Mock

    fail_receipt_write = Mock(side_effect=RuntimeError("Synthetic interruption before the receipt is saved"))
    with monkeypatch.context() as fault:
        fault.setattr(chat_routes, "write_query_audit_log", fail_receipt_write)
        interrupted = co_client.post(f"/api/v1/chat/approvals/{approval_id}", json={"decision": "approve"})
        fail_receipt_write.assert_called_once()
        assert interrupted.status_code == 500
        assert interrupted.json() == {"detail": "Internal service error."}
        assert uuid.UUID(interrupted.headers["x-request-id"]).version == 4
    with connect_direct() as conn:
        assert conn.execute(
            "SELECT status, result_audit_id FROM agent_core.hitl_approvals WHERE approval_id = %s",
            (uuid.UUID(approval_id),),
        ).fetchone() == ("pending", None)

    approve_resp = co_client.post(
        f"/api/v1/chat/approvals/{approval_id}",
        json={"decision": "approve", "reason": "Verified audit need"},
    )
    assert approve_resp.status_code == 200, approve_resp.text
    approve_data = approve_resp.json()
    assert approve_data["status"] == "executed"
    assert len(approve_data["sql_hash_sha256"]) == 64
    assert "rows" not in approve_data
    assert co_client.post(
        f"/api/v1/chat/approvals/{approval_id}", json={"decision": "approve"},
    ).json() == approve_data

    admin_name = f"studio_{suffix}"
    with connect_direct() as conn:
        upsert_verified_user(
            conn, username=admin_name, email=f"{admin_name}@example.com", password=password,
            role="admin", tenant_id=test_tenant,
        )
    admin_client = TestClient(app)
    assert admin_flow.login(admin_client, "/api/v1/auth/admin/login", {"identifier": admin_name, "password": password}).status_code == 200
    # Admin accesses Command Telemetry, Model Capabilities, Golden SQL CRUD, Memory, & BI Overview
    res_tel = admin_client.get("/api/v1/admin/telemetry")
    assert res_tel.status_code == 200, res_tel.text
    assert "query_volume_bar_spec" in res_tel.json()

    res_caps_model = admin_client.get("/api/v1/admin/model/capabilities")
    assert res_caps_model.status_code == 200
    assert len(res_caps_model.json()["semantic_catalog"]) == 6

    custom_slug = f"e2e-gpv-{suffix}"
    res_golden_create = admin_client.post(
        "/api/v1/admin/model/golden-sql",
        json={
            "slug": custom_slug,
            "title": "E2E Settled Volume Check",
            "question_pattern": "e2e settled volume check",
            "target_view": "bi_views.v_bi_txn_summary",
            "allowed_roles": ["admin", "finance_analyst"],
            "sql_template": "SELECT currency, COUNT(*) AS txns FROM bi_views.v_bi_txn_summary WHERE posted_at >= CURRENT_DATE - INTERVAL '30 days' GROUP BY currency LIMIT 20",
            "tags_text": "e2e",
        },
    )
    assert res_golden_create.status_code == 201, res_golden_create.text
    assert any(e["slug"] == custom_slug for e in admin_client.get("/api/v1/admin/model/golden-sql").json()["examples"])
    assert admin_client.delete(f"/api/v1/admin/model/golden-sql/{custom_slug}").status_code == 200
    assert admin_client.get("/api/v1/admin/model/memory").status_code == 200
    assert admin_client.get("/api/v1/chat/overview").status_code == 200
    assert admin_client.get("/api/v1/chat/threads").status_code == 200
