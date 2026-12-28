"""Verify context and diagnostics against PostgreSQL without needing the SQL parser."""

import uuid
from types import SimpleNamespace
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from app.agent.health import ProviderCheck, provider_health, record_provider_check
from app.agent.llm_router import FreeCloudLlmRouter, PlanFilter, SqlGenerationDecision
from app.agent.memory import (
    ThreadAccessError,
    ThreadBusy,
    TurnLease,
    analysis_context,
    load_thread_memory,
    reset_thread_context,
    save_chat_message,
)
from app.auth.bootstrap import upsert_verified_user
from app.config import get_settings
from app.db.connection import ActorPermissionChanged, actor_transaction, connect_direct, connect_runtime
from app.db.migrate import apply_migrations


def _seed_user(conn, tenant, role):
    name = f"p3_{uuid.uuid4().hex}"
    return upsert_verified_user(
        conn, username=name, email=f"{name}@example.com", password="pilot-test-only",
        tenant_id=tenant, role=role,
    )


def _decision():
    return SqlGenerationDecision(
        status="sql", sql="SELECT 1", clarification_question="", clarification_chips=(),
        reason="", target_view="bi_views.v_bi_txn_summary", metric_focus="Settled GPV",
        date_window_label="Last 30 days", preferred_chart_type="bar", provider="groq", model="test",
        currency="EUR",
        filters=(
            PlanFilter(field="merchant_tier", value="enterprise"),
            PlanFilter(field="legal_name", value="private merchant"),
        ),
    )


def test_context_contains_only_authorized_structured_fields() -> None:
    decision = _decision()
    views = ("bi_views.v_bi_txn_summary",)
    context = analysis_context(decision, views, "finance_analyst")
    assert context == {
        "version": 1, "role": "finance_analyst", "metric": "Settled GPV",
        "date_range": "Last 30 days", "currency": "EUR", "filters": {"merchant_tier": "enterprise"},
        "sources": list(views),
    }
    assert not analysis_context(decision, views, "executive_viewer")


@pytest.mark.db
@pytest.mark.runtime
def test_worker_turn_lease_conflict_expiry_and_stale_release():
    tenant = uuid.uuid4()
    with connect_direct() as db:
        apply_migrations(db)
        owner = _seed_user(db, tenant, "finance_analyst")
        peer = _seed_user(db, tenant, "finance_analyst")
    user = SimpleNamespace(tenant_id=tenant, user_id=owner, role="finance_analyst")
    actor = dict(tenant_id=tenant, user_id=owner, user_role=user.role)
    with connect_runtime() as left, connect_runtime() as right:
        first = TurnLease(uuid.uuid4(), None)
        tid = load_thread_memory(left, thread_id=None, lease=first, initial_title="Synthetic", **actor).thread_id
        second = TurnLease(uuid.uuid4(), tid)
        with pytest.raises(ThreadBusy):
            second.acquire(right, user)
        with pytest.raises(ThreadBusy):
            reset_thread_context(right, thread_id=tid, **actor)
        with pytest.raises(ThreadAccessError):
            second.acquire(right, SimpleNamespace(tenant_id=tenant, user_id=peer, role=user.role))
        with actor_transaction(left, tenant, owner, user.role):
            left.execute("UPDATE agent_core.chat_threads SET turn_until=now() - interval '1 second' WHERE thread_id=%s", (tid,))
        with pytest.raises(ThreadAccessError):
            save_chat_message(left, thread_id=tid, role="assistant", status="completed",
                              content_redacted="expired", active_artifact_update={"version": 1},
                              finish_lease=first, **actor)
        second.acquire(right, user)
        # A stale response cannot persist its message or clear the new owner's token.
        with pytest.raises(ThreadAccessError):
            save_chat_message(left, thread_id=tid, role="assistant", status="completed",
                              content_redacted="stale", active_artifact_update={"version": 1},
                              finish_lease=first, **actor)
        with actor_transaction(left, tenant, owner, user.role):
            assert left.execute("SELECT count(*) FROM agent_core.chat_messages WHERE thread_id = %s",
                                (tid,)).fetchone()[0] == 0
        first.release(left, user)
        with pytest.raises(ThreadAccessError):
            first.acquire(left, user, renew=True)
        second.acquire(right, user, renew=True)
        second.release(right, user)
        assert reset_thread_context(left, thread_id=tid, **actor) == 1


@pytest.mark.db
@pytest.mark.runtime
def test_reset_keeps_transcript_and_prevents_stale_context() -> None:
    tenant, other = uuid.uuid4(), uuid.uuid4()
    with connect_direct() as conn:
        apply_migrations(conn)
        owner = _seed_user(conn, tenant, "finance_analyst")
        peer = _seed_user(conn, tenant, "finance_analyst")
        outsider = _seed_user(conn, other, "finance_analyst")

    actor = {"tenant_id": tenant, "user_id": owner, "user_role": "finance_analyst"}
    context = analysis_context(_decision(), ("bi_views.v_bi_txn_summary",), "finance_analyst")
    with connect_runtime() as conn:
        thread = load_thread_memory(conn, thread_id=None, initial_title="Seeded conversation", **actor)
        address = {"thread_id": thread.thread_id, **actor}
        for number in range(1, 10):
            save_chat_message(conn, **address, role="user", status="completed", content_redacted=f"Prompt {number}")
        save_chat_message(conn, **address, role="user", status="blocked", content_redacted="Blocked request")
        assert save_chat_message(
            conn, **address, role="assistant", status="completed", content_redacted="Financial result",
            active_artifact_update=context,
        )
        before = load_thread_memory(conn, **address, initial_title="")
        assert before.context == context
        assert [entry["content"] for entry in before.history] == [f"Prompt {number}" for number in range(4, 10)]

        for denied in ({**address, "user_id": peer}, {**address, "tenant_id": other, "user_id": outsider}):
            with pytest.raises(ThreadAccessError):
                reset_thread_context(conn, **denied)

        with connect_runtime() as concurrent:
            generation = reset_thread_context(concurrent, **address)
            assert generation == 1
        assert not save_chat_message(
            conn, **address, role="assistant", status="completed", content_redacted="Late result",
            active_artifact_update=context, context_generation=before.generation,
        )
        after = load_thread_memory(conn, **address, initial_title="")
        assert after.generation == 1 and after.context == {} and after.history == []
        with actor_transaction(conn, tenant, owner, "finance_analyst"):
            assert conn.execute(
                "SELECT count(*) FROM agent_core.chat_messages WHERE thread_id = %s", (thread.thread_id,),
            ).fetchone()[0] == 12

        save_chat_message(
            conn, **address, role="user", status="completed", content_redacted="New question",
            context_generation=generation,
        )
        assert load_thread_memory(conn, **address, initial_title="").history == [
            {"role": "user", "content": "New question"}
        ]

    with connect_direct() as conn, conn.transaction():
        conn.execute("UPDATE auth_core.users SET role = 'executive_viewer' WHERE user_id = %s", (owner,))
    with connect_runtime() as conn:
        with pytest.raises(ActorPermissionChanged):
            load_thread_memory(conn, **address, initial_title="")
        with pytest.raises(ThreadAccessError):
            load_thread_memory(conn, **{**address, "user_role": "executive_viewer"}, initial_title="")


@pytest.mark.db
@pytest.mark.runtime
def test_provider_health_stays_in_the_admin_tenant() -> None:
    tenant, other = uuid.uuid4(), uuid.uuid4()
    with connect_direct() as conn:
        apply_migrations(conn)
        admin = _seed_user(conn, tenant, "admin")
        other_admin = _seed_user(conn, other, "admin")
        reviewer = _seed_user(conn, tenant, "compliance_officer")
    settings = replace(
        get_settings(), llm_mode="synthetic_pilot", llm_synthetic_tenants=frozenset({tenant, other}), groq_api_key="test",
    )
    router = FreeCloudLlmRouter(settings)
    with connect_runtime() as conn:
        owner = {"tenant_id": tenant, "admin_id": admin}
        assert provider_health(conn, router=router, **owner)["state"] == "configured"
        record_provider_check(
            conn, **owner, model=settings.groq_sql_model,
            check=ProviderCheck(datetime.now(timezone.utc), 24, "rate_limited"),
        )
        assert provider_health(conn, router=router, **owner)["state"] == "degraded"
        record_provider_check(
            conn, **owner, model=settings.groq_sql_model,
            check=ProviderCheck(datetime.now(timezone.utc), 10, None),
        )
        assert provider_health(conn, router=router, **owner)["state"] == "verified"
        assert provider_health(conn, router=router, tenant_id=other, admin_id=other_admin)["state"] == "configured"
        with actor_transaction(conn, tenant, reviewer, "compliance_officer"):
            assert conn.execute("SELECT count(*) FROM agent_core.provider_checks").fetchone()[0] == 0
