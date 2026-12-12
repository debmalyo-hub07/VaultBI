"""Strict single-provider contract checked without PostgreSQL or an API key."""

import json
import uuid
from dataclasses import replace

import httpx
import pytest

from app.agent.health import check_provider
from app.agent.llm_router import FreeCloudLlmRouter, LlmRouterError
from app.config import get_settings

TENANT = uuid.UUID("11111111-1111-4111-8111-111111111111")


def _settings():
    return replace(
        get_settings(), llm_mode="synthetic_pilot", llm_synthetic_tenants=frozenset({TENANT}), groq_api_key="fake-key",
    )


def _plan(**overrides):
    return {
        "status": "sql", "sql": "SELECT currency FROM bi_views.v_bi_txn_summary LIMIT 10",
        "clarification_question": "", "clarification_chips": [], "reason": "",
        "target_view": "bi_views.v_bi_txn_summary", "metric_focus": "Settled GPV",
        "date_window_label": "Last 30 days", "preferred_chart_type": "bar",
        "currency": "", "filters": [], **overrides,
    }


def _reply(plan, *, finished="stop"):
    return httpx.Response(200, json={
        "choices": [{"finish_reason": finished, "message": {"content": json.dumps(plan)}}],
        "usage": {"prompt_tokens_details": {"cached_tokens": 16}},
    })


async def _ask(router, tenant=TENANT, question="Show 30-day USD volume", model_id=None):
    return await router.generate_sql_plan(
        tenant_id=tenant, static_system_prompt="BI catalog", conversation_history=[],
        dynamic_tail_prompt="", user_question=question, model_id=model_id,
    )


@pytest.mark.asyncio
async def test_synthetic_opt_in_and_context_screening_prevent_outbound_requests() -> None:
    def forbidden(_: httpx.Request):
        pytest.fail("No request is permitted for these inputs")

    enabled = _settings()
    transport = httpx.MockTransport(forbidden)
    for settings, tenant in (
        (replace(enabled, llm_mode="off"), TENANT),
        (replace(enabled, groq_api_key=""), TENANT),
        (enabled, uuid.uuid4()),
    ):
        with pytest.raises(LlmRouterError) as blocked:
            await _ask(FreeCloudLlmRouter(settings, transport=transport), tenant)
        assert blocked.value.code == "not_configured"

    with pytest.raises(LlmRouterError) as blocked:
        await _ask(FreeCloudLlmRouter(enabled, transport=transport), question="Card 4111111111111111")
    assert blocked.value.code == "sensitive_context"


@pytest.mark.asyncio
async def test_one_strict_planning_request_and_local_redaction() -> None:
    calls = []

    def provider(request: httpx.Request):
        calls.append(request)
        payload = json.loads(request.content)
        assert payload["response_format"]["json_schema"]["strict"] is True
        assert "private@example.com" not in request.content.decode()
        assert "fake-key" not in str(request.url)
        return _reply(_plan(currency="USD"))

    router = FreeCloudLlmRouter(_settings(), transport=httpx.MockTransport(provider))
    decision = await _ask(router, question="Show USD totals for private@example.com")
    assert decision.currency == "USD" and decision.cached_tokens == 16
    assert decision.latency_ms >= 0
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_models_are_tenant_scoped_and_each_call_uses_the_selected_model() -> None:
    calls = []

    def provider(request: httpx.Request):
        calls.append(json.loads(request.content)["model"])
        return _reply(_plan())

    alternate = "openai/gpt-oss-20b"
    settings = replace(_settings(), groq_sql_alternate_model=alternate)
    router = FreeCloudLlmRouter(settings, transport=httpx.MockTransport(provider))
    other_tenant = uuid.uuid4()
    assert router.models_for(TENANT) == (settings.groq_sql_model, alternate)
    assert router.models_for(other_tenant) == ()
    assert (await _ask(router, model_id=alternate)).model == alternate
    assert (await _ask(router)).model == settings.groq_sql_model
    for tenant, model in [(TENANT, "unconfigured-model"), (other_tenant, alternate)]:
        with pytest.raises(LlmRouterError) as blocked:
            await _ask(router, tenant, model_id=model)
        assert blocked.value.code == "not_configured"
    assert calls == [alternate, settings.groq_sql_model]


@pytest.mark.asyncio
@pytest.mark.parametrize("response,code", [
    (lambda: _reply(_plan(sql="")), "invalid_plan"),
    (lambda: _reply(_plan(status="unknown")), "invalid_plan"),
    (lambda: _reply(_plan(), finished="length"), "invalid_plan"),
    (lambda: httpx.Response(401, text="private diagnostic"), "credentials"),
    (lambda: httpx.Response(503, text="private diagnostic"), "unavailable"),
])
async def test_provider_failures_are_classified_and_sanitized(response, code) -> None:
    router = FreeCloudLlmRouter(_settings(), transport=httpx.MockTransport(lambda _: response()))
    with pytest.raises(LlmRouterError) as error:
        await _ask(router)
    assert error.value.code == code
    assert "private diagnostic" not in str(error.value)


@pytest.mark.asyncio
async def test_canary_records_success_and_timeout_without_exposing_plans() -> None:
    def timed_out(_: httpx.Request):
        raise httpx.ReadTimeout("private diagnostic")

    check = await check_provider(FreeCloudLlmRouter(_settings(), transport=httpx.MockTransport(timed_out)), TENANT)
    assert check.failure_code == "timeout"
    check = await check_provider(
        FreeCloudLlmRouter(_settings(), transport=httpx.MockTransport(lambda _: _reply(_plan()))), TENANT,
    )
    assert check.failure_code is None and check.latency_ms >= 0
