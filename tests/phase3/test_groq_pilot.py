"""Strict single-provider contract checked without PostgreSQL or an API key."""

import asyncio
import json
import uuid
from dataclasses import replace

import httpx
import pytest

from app.agent.health import check_provider
from app.agent.llm_router import FreeCloudLlmRouter, LlmRouterError, PlannerBudget
from app.config import get_settings

TENANT = uuid.UUID("11111111-1111-4111-8111-111111111111")


@pytest.mark.asyncio
async def test_queued_request_observes_cooldown_after_first_call():
    cfg = replace(_settings(), planner_parallelism=1)
    budget = PlannerBudget(cfg)
    first = asyncio.Event()
    release = asyncio.Event()
    calls = []

    async def provider(request):
        calls.append(1)
        first.set()
        await release.wait()
        return httpx.Response(429, headers={"retry-after": "7.5"})

    router = FreeCloudLlmRouter(cfg, transport=httpx.MockTransport(provider), budget=budget, user_id=uuid.uuid4())
    task = asyncio.create_task(_ask(router))
    await asyncio.wait_for(first.wait(), 2)
    queued = asyncio.create_task(_ask(router))
    await asyncio.sleep(0)
    assert len(budget.waiting) == 1
    release.set()
    errors = await asyncio.gather(task, queued, return_exceptions=True)
    assert all(isinstance(e, LlmRouterError) and e.code == "rate_limited" for e in errors)
    assert len(calls) == 1 and not budget.waiting and not budget.slots.locked()


@pytest.mark.asyncio
async def test_planner_queue_cancel_and_scoped_limits():
    cfg = replace(_settings(), planner_parallelism=1, planner_user_rpm=1, planner_tenant_rpm=2,
                  planner_worker_rpm=3)
    budget = PlannerBudget(cfg)
    first, second, other = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def dispatch(tenant, user):
        async with budget.reserve(tenant, user):
            return True

    async with budget.reserve(TENANT, first):
        queued = asyncio.create_task(dispatch(TENANT, second))
        await asyncio.sleep(0)
        assert not queued.done() and budget.waiting == [(TENANT, second)]
        with pytest.raises(LlmRouterError):
            await dispatch(TENANT, second)
        queued.cancel()
        with pytest.raises(asyncio.CancelledError):
            await queued
        assert not budget.waiting
    with pytest.raises(LlmRouterError):
        await dispatch(TENANT, first)
    assert await dispatch(TENANT, second)
    with pytest.raises(LlmRouterError):
        await dispatch(TENANT, uuid.uuid4())
    assert await dispatch(other, first)
    with pytest.raises(LlmRouterError):
        await dispatch(other, second)
    assert not budget.waiting and not budget.slots.locked()
    budget._check(TENANT, first, budget.recent[-1][0] + 61)
    assert not budget.recent


@pytest.mark.asyncio
@pytest.mark.parametrize("status,headers", [
    (429, {"retry-after": "8"}), (429, {"retry-after": "bad"}),
    (200, {"x-ratelimit-remaining-tokens": "100", "x-ratelimit-reset-tokens": "1m2.5s"}),
])
async def test_planner_backpressure_prevents_second_send(status, headers):
    calls = []
    cfg = _settings()
    budget = PlannerBudget(cfg)

    def provider(request):
        calls.append(1)
        response = _reply(_plan()) if status == 200 else httpx.Response(status)
        response.headers.update(headers)
        return response

    router = FreeCloudLlmRouter(cfg, transport=httpx.MockTransport(provider), budget=budget, user_id=uuid.uuid4())
    if status == 429:
        with pytest.raises(LlmRouterError) as exc:
            await _ask(router)
        assert exc.value.code == "rate_limited"
    else:
        assert (await _ask(router)).status == "sql"
    with pytest.raises(LlmRouterError) as exc:
        await _ask(router)
    assert exc.value.code == "rate_limited" and len(calls) == 1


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
async def test_shared_planner_client_is_request_scoped_for_auth_and_cookies():
    calls = []

    def provider(request):
        assert "cookie" not in request.headers
        calls.append(request.headers["authorization"])
        response = _reply(_plan())
        response.headers["set-cookie"] = "previous=synthetic; Path=/"
        return response

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as client:
        for key in ("first", "second"):
            router = FreeCloudLlmRouter(replace(_settings(), groq_api_key=key), client=client)
            assert (await _ask(router)).status == "sql"
            assert not client.is_closed
        with pytest.raises(LlmRouterError) as denied:
            await _ask(router, tenant=uuid.uuid4())
        assert denied.value.code == "not_configured"
    assert calls == ["Bearer first", "Bearer second"]
    assert client.is_closed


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
@pytest.mark.parametrize("chips", [None, [], ["  "], ["USD"], ["USD", " usd "], [123, "EUR"], "USD"])
async def test_broken_suggestions_request_local_examples(chips):
    plan = _plan(status="clarify", sql="", clarification_question="Which currency?", clarification_chips=chips)
    router = FreeCloudLlmRouter(_settings(), transport=httpx.MockTransport(lambda _: _reply(plan)))
    decision = await _ask(router)
    assert decision.status == "clarify" and decision.sql == ""
    assert not decision.clarification_chips and not decision.clarification_question


@pytest.mark.asyncio
async def test_clean_suggestions_preserve_order_and_ignore_broken_usage_metadata():
    plan = _plan(status="clarify", sql="", clarification_question=" Which currency? ",
                 clarification_chips=["USD", " usd", " ", " EUR ", "GBP", "JPY", "CAD"])
    response = httpx.Response(200, json={**_reply(plan).json(), "usage": {"prompt_tokens_details": "bad"}})
    router = FreeCloudLlmRouter(_settings(), transport=httpx.MockTransport(lambda _: response))
    decision = await _ask(router)
    assert decision.clarification_chips == ("USD", "EUR", "GBP", "JPY")
    assert decision.clarification_question == "Which currency?"
    assert decision.cached_tokens == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("response", [
    lambda: httpx.Response(200, text="private diagnostic"),
    lambda: httpx.Response(200, json={"choices": []}),
    lambda: _reply(_plan(status="clarify", sql="private diagnostic", clarification_chips=None)),
    lambda: _reply(_plan(status="clarify", sql="", unknown="private diagnostic", clarification_chips=None)),
    lambda: _reply(_plan(clarification_chips=None)),
    lambda: _reply(_plan(status="out_of_scope", sql="private diagnostic")),
])
async def test_broken_contract_cannot_trigger_recovery_or_leak_payload(response, caplog):
    router = FreeCloudLlmRouter(_settings(), transport=httpx.MockTransport(lambda _: response()))
    with pytest.raises(LlmRouterError) as error:
        await _ask(router)
    assert error.value.code == "invalid_plan"
    assert "Planner response rejected at" in caplog.text
    assert "private diagnostic" not in caplog.text + str(error.value)


@pytest.mark.asyncio
async def test_sensitive_suggestion_cannot_be_hidden_by_truncation():
    plan = _plan(status="clarify", sql="", clarification_question="Which currency?",
                 clarification_chips=["USD", "EUR", "GBP", "JPY", "4111111111111111"])
    router = FreeCloudLlmRouter(_settings(), transport=httpx.MockTransport(lambda _: _reply(plan)))
    with pytest.raises(LlmRouterError) as error:
        await _ask(router)
    assert error.value.code == "sensitive_context"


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
