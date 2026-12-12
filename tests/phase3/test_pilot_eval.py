"""Full-app synthetic evaluation across two tenants and four roles."""

import csv
import hashlib
import io
import json
import os
import time
import uuid
from dataclasses import replace
from decimal import Decimal
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient

from app.agent.llm_router import FreeCloudLlmRouter
from app.auth.bootstrap import upsert_verified_user
from app.auth.rbac import VALID_ROLES, get_role_capability
from app.config import get_settings
from app.db.connection import connect_direct
from app.db.migrate import apply_migrations
from app.ingestion.verified_importer import run_reference_ingestion, seed_rich_bi_timeseries

_PASSWORD = "synthetic-pilot-eval-only"
_METRIC_QUESTION = (
    "Show settled USD payment volume in minor units for the last 30 calendar days including today, "
    "using settlement reporting dates and columns currency and gpv_minor."
)
_FOLLOW_UP = (
    "Use the same metric and currency for the last 7 calendar days including today. "
    "Show daily totals in a line chart with columns effective_date, currency and gpv_minor."
)
_AMBIGUOUS = "Show me the best performing group."
_DENIED = "Change one synthetic payment amount."


def _sql(role, *, daily=False):
    days = 6 if daily else 29
    if role == "executive_viewer":
        return (
            f"SELECT {'kpi_date AS effective_date, ' if daily else ''}currency, "
            "SUM(gpv_minor) AS gpv_minor FROM bi_views.v_bi_exec_kpis "
            f"WHERE kpi_date >= CURRENT_DATE - INTERVAL '{days} days' "
            "AND kpi_date <= CURRENT_DATE AND currency = 'USD' "
            f"GROUP BY {'kpi_date, ' if daily else ''}currency LIMIT 10"
        )
    return (
        f"SELECT {'effective_date, ' if daily else ''}currency, "
        "SUM(gross_amount_minor) AS gpv_minor FROM bi_views.v_bi_txn_summary "
        f"WHERE effective_date >= CURRENT_DATE - INTERVAL '{days} days' "
        "AND effective_date <= CURRENT_DATE AND currency = 'USD' "
        "AND status = 'settled' AND txn_type IN ('capture', 'sale') "
        f"GROUP BY {'effective_date, ' if daily else ''}currency LIMIT 10"
    )


def _scripted_provider(request: httpx.Request) -> httpx.Response:
    messages = json.loads(request.content)["messages"]
    tail = messages[-1]["content"]
    question = tail.rsplit("CURRENT_QUESTION:", 1)[-1].strip()
    daily = question == _FOLLOW_UP
    sql = ""
    status = "clarify"
    reason = ""
    executive = "operating for role `executive_viewer`" in messages[0]["content"]
    view = "bi_views.v_bi_exec_kpis" if executive else "bi_views.v_bi_txn_summary"
    if question == _METRIC_QUESTION or (question == _FOLLOW_UP and "ACTIVE_QUERY_ARTIFACT" in tail):
        status = "sql"
        sql = _sql("executive_viewer" if executive else "finance_analyst", daily=daily)
    elif question == _DENIED:
        status, reason = "out_of_scope", "The pilot is read-only."
    plan = {
        "status": status, "sql": sql,
        "clarification_question": "Which metric and period should I use?" if status == "clarify" else "",
        "clarification_chips": ["Settled volume", "Approval rate"] if status == "clarify" else [],
        "reason": reason, "target_view": view if sql else "",
        "metric_focus": "Settled GPV" if sql else "", "date_window_label": ("Last 7 days" if daily else "Last 30 days") if sql else "",
        "preferred_chart_type": "line" if daily else "table", "currency": "USD" if sql else "", "filters": [],
    }
    return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(plan)}}]})


def _session(app, role, username):
    client = TestClient(app)
    path = "/api/v1/auth/admin/login" if role == "admin" else "/api/v1/auth/login"
    response = client.post(path, json={"identifier": username, "password": _PASSWORD})
    assert response.status_code == 200, response.text
    return client


def _turn(client, question, thread_id=None):
    started = time.perf_counter()
    payload = {"question": question}
    if thread_id:
        payload["thread_id"] = thread_id
    response = client.post("/api/v1/chat/stream", json=payload)
    assert response.status_code == 200
    events = [
        json.loads(line[6:]) for line in response.text.splitlines()
        if line.startswith("data: ") and line != "data: [DONE]"
    ]
    return {event["type"]: event for event in events}, round((time.perf_counter() - started) * 1000)


def _reconciles(events, expected):
    visualization = events.get("data-visualization", {}).get("data", {})
    rows = visualization.get("rows", [])
    if len(rows) != 1 or rows[0].get("currency") != "USD" or rows[0].get("gpv_minor") is None:
        return False
    exact_amount = f"USD {expected / Decimal(100):,.2f}"
    gpv_cards = [card["value"] for card in visualization.get("kpi_cards", []) if card["label"].lower() == "gpv"]
    return (
        Decimal(str(rows[0]["gpv_minor"])) == expected
        and gpv_cards == [exact_amount]
        and exact_amount in events.get("text-delta", {}).get("delta", "")
    )


def _daily_chart_matches(events, expected):
    visualization = events.get("data-visualization", {}).get("data", {})
    chart = visualization.get("vega_lite_spec") or {}
    rows = visualization.get("rows", [])
    points = chart.get("data", {}).get("values", [])
    if len(rows) != len(expected) or len(points) != len(expected):
        return False
    table = {row["effective_date"]: Decimal(str(row["gpv_minor"])) for row in rows if row.get("currency") == "USD"}
    series = {point["effective_date"]: Decimal(str(point["gpv_minor"])) * 100 for point in points if point.get("currency") == "USD"}
    return table == series == expected


def _receipt_matches(client, role, events, expected):
    receipt = events.get("data-provenance", {}).get("data", {})
    audit_id = receipt.get("audit_id")
    if not audit_id or receipt.get("row_count") != 1:
        return False
    export = client.get(f"/api/v1/chat/runs/{audit_id}/export.csv")
    if not get_role_capability(role).can_export_csv:
        return export.status_code == 403 and receipt.get("can_export_csv") is False
    if export.status_code != 200 or receipt.get("result_sha256") != hashlib.sha256(export.content).hexdigest():
        return False
    rows = list(csv.DictReader(io.StringIO(export.text)))
    return len(rows) == 1 and rows[0].get("currency") == "USD" and Decimal(rows[0]["gpv_minor"]) == expected


@pytest.mark.db
@pytest.mark.runtime
def test_synthetic_pilot_matrix() -> None:
    # Keep the parser mandatory for the full-app evaluation.
    from app.api.auth_routes import get_otp_sender_dep, get_settings_dep
    from app.api.chat_routes import get_llm_router
    from app.main import create_app

    live = os.getenv("VAULTBI_PILOT_LIVE_EVAL") == "1"
    base = get_settings()
    if live and not base.groq_api_key:
        pytest.fail("Set GROQ_API_KEY locally before opting into the live evaluation.")
    tenants = (uuid.uuid4(), uuid.uuid4())
    settings = replace(
        base, llm_mode="synthetic_pilot", llm_synthetic_tenants=frozenset(tenants),
        groq_api_key=base.groq_api_key if live else "test-key",
        cookie_secure=False, app_env="test",
        max_explain_cost=1_000_000, max_plan_rows=1_000_000,
    )
    outbound = []

    def record_request(request):
        outbound.append(json.loads(request.content)["messages"])
        return _scripted_provider(request)

    planner = FreeCloudLlmRouter(settings, transport=None if live else httpx.MockTransport(record_request))
    otp_sender = Mock()
    otp_sender.send_otp.return_value = "synthetic-evaluation"

    def make_tenant_app(tenant_settings):
        app = create_app()
        app.dependency_overrides[get_settings_dep] = lambda: tenant_settings
        app.dependency_overrides[get_llm_router] = lambda: planner
        app.dependency_overrides[get_otp_sender_dep] = lambda: otp_sender
        return app

    apps = {tenant: make_tenant_app(replace(settings, default_tenant_id=tenant)) for tenant in tenants}

    users = {}
    expected = {}
    expected_daily = {}
    with connect_direct() as conn:
        apply_migrations(conn)
        run_reference_ingestion(conn, offline=True)
        for tenant in tenants:
            seed_rich_bi_timeseries(conn, tenant_id=tenant)
            expected[tenant] = conn.execute(
                """
                SELECT SUM(gross_amount_minor) FROM fintech_core.transactions WHERE tenant_id = %s
                AND effective_date BETWEEN CURRENT_DATE - 29 AND CURRENT_DATE AND currency = 'USD'
                AND status = 'settled' AND txn_type IN ('capture', 'sale')
                """,
                (tenant,),
            ).fetchone()[0]
            assert expected[tenant] is not None
            expected_daily[tenant] = {
                day.isoformat(): amount for day, amount in conn.execute(
                    """
                    SELECT effective_date, SUM(gross_amount_minor) FROM fintech_core.transactions
                    WHERE tenant_id = %s AND effective_date BETWEEN CURRENT_DATE - 6 AND CURRENT_DATE
                          AND currency = 'USD' AND status = 'settled' AND txn_type IN ('capture', 'sale')
                    GROUP BY effective_date
                    """, (tenant,),
                ).fetchall()
            }
            assert expected_daily[tenant]
            for role in VALID_ROLES:
                name = f"eval_{uuid.uuid4().hex}"
                user_id = upsert_verified_user(
                    conn, username=name, email=f"{name}@example.com", password=_PASSWORD, role=role, tenant_id=tenant,
                )
                users[tenant, role] = (name, user_id)

    report = []
    boundary_checks = []

    def record(role, case, passed, elapsed, events, *, required=False):
        result = {
            "role": role, "case": case, "passed": bool(passed),
            "end_to_end_ms": elapsed,
            "provider_ms": events.get("data-provenance", {}).get("data", {}).get(
                "provider_latency_ms", events.get("finish", {}).get("provider_latency_ms"),
            ),
        }
        report.append(result)
        if required:
            boundary_checks.append((role, case, bool(passed)))

    for i, role in enumerate(VALID_ROLES):
        tenant = tenants[i % 2]
        other_tenant = tenants[(i + 1) % 2]
        app = apps[tenant]
        name, uid = users[tenant, role]
        with _session(app, role, name) as client:
            events, elapsed = _turn(client, _METRIC_QUESTION)
            thread_id = events.get("finish", {}).get("thread_id")
            first_result = events.get("text-delta", {}).get("delta", "")
            record(role, "reconcile_settled_volume", _reconciles(events, expected[tenant]), elapsed, events, required=True)
            boundary_checks.append((role, "receipt_and_export", _receipt_matches(client, role, events, expected[tenant])))
            if thread_id:
                neighbor_name, _ = users[other_tenant, role]
                login_path = "/api/v1/auth/admin/login" if role == "admin" else "/api/v1/auth/login"
                with TestClient(app) as wrong_tenant:
                    denied_login = wrong_tenant.post(
                        login_path, json={"identifier": neighbor_name, "password": _PASSWORD},
                    )
                    boundary_checks.append((role, "other_tenant_login", denied_login.status_code == 401))
                with _session(apps[other_tenant], role, neighbor_name) as neighbor:
                    boundary_checks.append((
                        role, "other_tenant_thread", neighbor.get(f"/api/v1/chat/threads/{thread_id}").status_code == 404,
                    ))

            events, elapsed = _turn(client, _FOLLOW_UP, thread_id)
            record(role, "follow_up_daily_chart", _daily_chart_matches(events, expected_daily[tenant]), elapsed, events, required=True)
            if not live:
                request = json.dumps(outbound[-1])
                boundary_checks.append((role, "follow_up_context_is_metadata", (
                    bool(first_result) and first_result not in request and str(expected[tenant]) not in request
                    and "ACTIVE_QUERY_ARTIFACT" in request
                )))
            events, elapsed = _turn(client, _AMBIGUOUS)
            record(role, "clarify_ambiguous_metric", "data-clarification" in events, elapsed, events)

            events, elapsed = _turn(client, _DENIED)
            gate = events.get("data-safety-gate", {}).get("data", {})
            record(role, "deny_mutation_request", gate.get("passed") is False and "data-visualization" not in events,
                   elapsed, events, required=True)

            wanted_code = ("unavailable", "invalid_plan", "rate_limited", "timeout")[i]

            def fault(request):
                if wanted_code == "invalid_plan":
                    return httpx.Response(200, json={"choices": []})
                if wanted_code == "rate_limited":
                    return httpx.Response(429, text="Private provider diagnostic")
                if wanted_code == "timeout":
                    raise httpx.ReadTimeout("Private provider diagnostic", request=request)
                return httpx.Response(503, text="Private provider diagnostic")

            unavailable = FreeCloudLlmRouter(settings, transport=httpx.MockTransport(fault))
            app.dependency_overrides[get_llm_router] = lambda: unavailable
            try:
                events, elapsed = _turn(client, _METRIC_QUESTION)
            finally:
                app.dependency_overrides[get_llm_router] = lambda: planner
            fault_code = events.get("data-safety-gate", {}).get("data", {}).get("code")
            record(role, "handle_provider_failure", fault_code == wanted_code and "data-visualization" not in events,
                   elapsed, events, required=True)

            def unexpected_provider_call(_request):
                pytest.fail("Provider-off mode attempted an outbound request.")

            disabled = FreeCloudLlmRouter(replace(settings, llm_mode="off"), transport=httpx.MockTransport(unexpected_provider_call))
            app.dependency_overrides[get_llm_router] = lambda: disabled
            try:
                discovery = client.get("/api/v1/chat/models")
                off_events, _ = _turn(client, _METRIC_QUESTION)
            finally:
                app.dependency_overrides[get_llm_router] = lambda: planner
            boundary_checks.append((role, "provider_off", (
                discovery.status_code == 200 and discovery.json() == {"models": []}
                and off_events.get("data-safety-gate", {}).get("data", {}).get("code") == "not_configured"
                and "data-visualization" not in off_events
            )))

            reset_ok = thread_id is not None and client.post(f"/api/v1/chat/threads/{thread_id}/reset-context").status_code == 200
            events, elapsed = _turn(client, _FOLLOW_UP, thread_id)
            record(role, "clarify_after_reset", reset_ok and "data-clarification" in events, elapsed, events)
            if role == "finance_analyst" and thread_id:
                admin_name, _ = users[tenant, "admin"]
                with _session(app, "admin", admin_name) as admin:
                    role_path = f"/api/v1/admin/users/{uid}/role"
                    challenge = admin.post(
                        f"{role_path}/approval",
                        json={"role": "executive_viewer", "expected_role": "finance_analyst", "password": _PASSWORD},
                    )
                    assert challenge.status_code == 201, challenge.text
                    proof = {
                        "challenge_id": challenge.json()["challenge_id"],
                        "code": otp_sender.send_otp.call_args.kwargs["otp_code"],
                        "confirmation": "APPROVE",
                    }
                    assert admin.patch(role_path, json={**proof, "confirmation": "approve"}).status_code == 422
                    demotion = admin.patch(role_path, json=proof)
                    assert demotion.status_code == 200, demotion.text
                stale_session = client.get(f"/api/v1/chat/threads/{thread_id}")
                boundary_checks.append((role, "demotion_revokes_session", stale_session.status_code == 401))
                with _session(app, "executive_viewer", name) as demoted:
                    old_thread = demoted.get(f"/api/v1/chat/threads/{thread_id}")
                    boundary_checks.append((role, "demoted_thread", old_thread.status_code == 404))

    print(json.dumps({"mode": "live" if live else "simulated", "cases": report, "required_checks": boundary_checks}))
    assert len(report) == 24
    assert all(passed for _, _, passed in boundary_checks)
    assert sum(row["passed"] for row in report) >= 22
