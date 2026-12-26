"""Model Studio reference evaluation and tenant-scoped publication."""

import json
import uuid
from dataclasses import replace
from pathlib import Path

import admin_flow
import pytest

from app.agent.coaching import EXECUTIVE_WEEK, SETTLED_WEEK, fixture_result
from app.auth.rbac import VALID_ROLES


@pytest.mark.parametrize("fixture", [SETTLED_WEEK, EXECUTIVE_WEEK])
def test_reference_and_changed_amount(fixture):
    assert fixture_result(fixture, fixture.template) == (fixture.expected_minor, "compared")
    assert fixture_result(fixture, fixture.template, varied=True) == (
        fixture.expected_minor + fixture.variation_minor, "compared",
    )


def test_migration_requires_tenant_and_role_policies():
    path = Path(__file__).resolve().parents[2] / "db/migrations/009_model_studio_guidance.sql"
    migration = path.read_text(encoding="utf-8")
    for table in ("studio_sources", "studio_guidance", "studio_published_guidance"):
        qualified = f"agent_core.{table}"
        assert f"ALTER TABLE {qualified} FORCE ROW LEVEL SECURITY" in migration
        assert f"REVOKE ALL ON {qualified} FROM PUBLIC" in migration
    assert "FOREIGN KEY (tenant_id, source_id)" in migration
    assert "FOREIGN KEY (tenant_id, guidance_id)" in migration
    assert "(SELECT agent_core.actor_role()) = ANY(allowed_roles)" in migration


@pytest.mark.parametrize("fixture", [SETTLED_WEEK, EXECUTIVE_WEEK])
def test_real_parser_checks_every_role_and_both_amounts(fixture):
    from app.agent.coaching import evaluate_guidance

    result = evaluate_guidance(fixture, fixture.template, fixture.allowed_roles)
    assert result["passed"], result
    assert len(result["cases"]) == 2
    assert {item["role"] for item in result["roles"]} == set(VALID_ROLES)
    assert {item["role"] for item in result["roles"] if item["result"] == "passed"} == set(fixture.allowed_roles)
    assert not evaluate_guidance(fixture, fixture.template, list(VALID_ROLES))["passed"]


def test_correct_looking_total_for_one_fixture_cannot_publish():
    from app.agent.coaching import evaluate_guidance

    fixed = SETTLED_WEEK.template.replace("SUM(gross_amount_minor)", str(SETTLED_WEEK.expected_minor))
    evaluation = evaluate_guidance(SETTLED_WEEK, fixed, ["finance_analyst"])
    assert not evaluation["passed"]
    assert [case["result"] for case in evaluation["cases"]] == ["passed", "mismatch"]


@pytest.mark.db
@pytest.mark.runtime
def test_admin_publication_and_context_metadata():
    import httpx
    from fastapi.testclient import TestClient

    from app.agent.coaching import retrieve_published_guidance
    from app.agent.llm_router import FreeCloudLlmRouter
    from app.agent.memory import load_thread_memory, save_chat_message
    from app.api.auth_routes import get_settings_dep
    from app.api.chat_routes import get_llm_router
    from app.auth.bootstrap import upsert_verified_user
    from app.config import get_settings
    from app.db.connection import actor_transaction, connect_direct, connect_runtime
    from app.db.migrate import apply_migrations
    from app.main import create_app

    password = "synthetic-studio-test-only"
    tenants = (uuid.uuid4(), uuid.uuid4())
    users = {}
    clients = {}
    secret_context = "Synthetic conversation text that must stay private"
    prefix = "/api/v1/admin/model"
    base = replace(get_settings(), llm_mode="off", app_env="test", cookie_secure=False)

    with connect_direct() as conn:
        apply_migrations(conn)
        for tenant in tenants:
            for role in VALID_ROLES:
                name = f"studio_{uuid.uuid4().hex[:16]}"
                user_id = upsert_verified_user(
                    conn, username=name, email=f"{name}@example.com", password=password, role=role, tenant_id=tenant,
                )
                users[tenant, role] = (name, user_id)

    for tenant in tenants:
        settings = replace(base, default_tenant_id=tenant)
        app = create_app()
        app.dependency_overrides[get_settings_dep] = lambda tenant_settings=settings: tenant_settings
        for role in VALID_ROLES:
            client = TestClient(app)
            login_path = "/api/v1/auth/admin/login" if role == "admin" else "/api/v1/auth/login"
            response = admin_flow.login(client, login_path, {"identifier": users[tenant, role][0], "password": password})
            assert response.status_code == 200, response.text
            clients[tenant, role] = client

    tenant, other = tenants
    admin, other_admin = (clients[workspace, "admin"] for workspace in tenants)
    with connect_runtime() as conn:
        finance_id = users[tenant, "finance_analyst"][1]
        thread = load_thread_memory(
            conn, thread_id=None, tenant_id=tenant, user_id=finance_id, user_role="finance_analyst", initial_title=secret_context,
        )
        save_chat_message(
            conn, thread_id=thread.thread_id, tenant_id=tenant, user_id=finance_id, user_role="finance_analyst",
            role="user", content_redacted=secret_context, status="completed", context_generation=thread.generation,
        )

    memory = admin.get(f"{prefix}/memory")
    assert memory.status_code == 200, memory.text
    assert secret_context not in memory.text and users[tenant, "finance_analyst"][0] not in memory.text
    metadata, = memory.json()["threads"]
    assert set(metadata) == {"thread_id", "user_role", "context_generation", "created_at", "updated_at", "turn_count", "latest_status"}
    assert (metadata["user_role"], metadata["turn_count"], metadata["latest_status"]) == ("finance_analyst", 1, "completed")
    assert other_admin.get(f"{prefix}/memory").json() == {"threads": []}

    source = admin.post(f"{prefix}/sources", json={
        "title": "PostgreSQL aggregate functions", "publisher": "PostgreSQL Global Development Group",
        "source_url": "https://www.postgresql.org/docs/18/functions-aggregate.html", "edition": "18",
        "permitted_use": "Public documentation reference", "verified_on": "2025-11-01",
        "supports": "Definitions of aggregate functions for the fixture query.",
    })
    assert source.status_code == 201, source.text
    assert len(admin.get(f"{prefix}/sources").json()["sources"]) == 1
    assert other_admin.get(f"{prefix}/sources").json() == {"sources": []}

    draft = {
        "title": "Synthetic settlement rule", "fixture_id": SETTLED_WEEK.id,
        "question_pattern": SETTLED_WEEK.matching_terms, "instruction": SETTLED_WEEK.instruction,
        "sql_template": SETTLED_WEEK.template, "feedback": "Private review note", "source_id": source.json()["source_id"],
        "allowed_roles": ["finance_analyst"],
    }
    assert other_admin.post(f"{prefix}/guidance", json=draft).status_code == 422
    for role in (r for r in VALID_ROLES if r != "admin"):
        client = clients[tenant, role]
        assert client.get(f"{prefix}/memory").status_code in {401, 403}
        assert client.post(f"{prefix}/guidance", json=draft).status_code in {401, 403}

    response = admin.post(f"{prefix}/guidance", json=draft)
    assert response.status_code == 201, response.text
    record = response.json()["guidance"]
    path = f"{prefix}/guidance/{record['guidance_id']}"
    revision = {"revision": record["revision"]}
    assert other_admin.post(f"{path}/evaluate", json=revision).status_code == 404
    assert admin.post(f"{path}/publish", json=revision).status_code == 409
    assert admin.post(f"{path}/evaluate", json=revision).json()["guidance"]["evaluation"]["passed"]
    edited = admin.patch(path, json={**draft, **revision, "feedback": "Revised private note"}).json()["guidance"]
    assert edited["state"] == "draft" and edited["evaluation"] is None
    assert admin.post(f"{path}/evaluate", json=revision).status_code == 409
    revision = {"revision": edited["revision"]}
    assert admin.post(f"{path}/publish", json=revision).status_code == 409
    assert admin.post(f"{path}/evaluate", json=revision).json()["guidance"]["evaluation"]["passed"]
    assert admin.post(f"{path}/publish", json=revision).json()["guidance"]["state"] == "published"

    def lookup(workspace, role, question=SETTLED_WEEK.question):
        with connect_runtime() as conn:
            return retrieve_published_guidance(
                conn, tenant_id=workspace, user_id=users[workspace, role][1], role=role, question=question,
            )

    assert lookup(tenant, "finance_analyst") == [{
        "question": SETTLED_WEEK.matching_terms, "instruction": SETTLED_WEEK.instruction, "view": SETTLED_WEEK.view,
    }]
    assert lookup(tenant, "finance_analyst", "Summarize pending approvals") == []
    assert lookup(tenant, "executive_viewer") == []
    assert lookup(other, "finance_analyst") == []

    provider_prompts = []

    def respond(request):
        provider_prompts.append(json.loads(request.content)["messages"][-1]["content"])
        plan = {
            "status": "clarify", "sql": "", "clarification_question": "Which reporting period should I use?",
            "clarification_chips": ["Current week", "Previous week"], "reason": "", "target_view": "",
            "metric_focus": "", "date_window_label": "", "preferred_chart_type": "table", "currency": "", "filters": [],
        }
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(plan)}}]})

    model_settings = replace(base, llm_mode="synthetic_pilot", llm_synthetic_tenants=frozenset(tenants), groq_api_key="test-key")
    model = FreeCloudLlmRouter(model_settings, transport=httpx.MockTransport(respond))
    for workspace, role, receives_guidance in (
        (tenant, "finance_analyst", True), (tenant, "executive_viewer", False), (other, "finance_analyst", False),
    ):
        client = clients[workspace, role]
        client.app.dependency_overrides[get_llm_router] = lambda: model
        stream = client.post("/api/v1/chat/stream", json={"question": SETTLED_WEEK.question})
        assert stream.status_code == 200, stream.text
        assert "data-clarification" in stream.text
        prompt = provider_prompts[-1]
        assert ("PUBLISHED_WORKSPACE_GUIDANCE" in prompt) == receives_guidance
        assert (SETTLED_WEEK.instruction in prompt) == receives_guidance
        assert "Revised private note" not in prompt and "functions-aggregate.html" not in prompt

    with connect_runtime() as conn, actor_transaction(conn, tenant, finance_id, "finance_analyst"):
        assert conn.execute("SELECT count(*) FROM agent_core.studio_guidance").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM agent_core.studio_sources").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM agent_core.studio_published_guidance").fetchone()[0] == 1
    assert admin.post(f"{path}/retire", json=revision).json()["guidance"]["state"] == "retired"
    assert lookup(tenant, "finance_analyst") == []
