"""Full-app synthetic evaluation across two tenants and four roles."""

import asyncio
from collections import Counter
import csv
import gc
import hashlib
import io
import json
import math
import os
import sys
import time
import uuid
from contextvars import ContextVar
from contextlib import AsyncExitStack, ExitStack, contextmanager
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
from unittest.mock import Mock

import httpx
import admin_flow
import pytest
from fastapi.testclient import TestClient

from app.agent.formatter import build_inline_vega_lite_spec, compute_deterministic_metrics
from app.agent.golden_seed import GOLDEN_EXAMPLES
from app.agent.llm_router import FreeCloudLlmRouter, SqlGenerationDecision, screen_prompt
from app.agent.settlements import executive_daily_follow_up, resolve_settlements
from app.auth.bootstrap import upsert_verified_user
from app.auth.rbac import VALID_ROLES, get_role_capability
from app.config import get_settings
from app.db.connection import connect_direct, connect_runtime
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
_DATE_QUESTION = (
    "The view bi_views.v_bi_exec_kpis uses kpi_date for the reporting date, not effective_date. "
    "Should we use kpi_date as the date column for the daily totals?"
)
_DATE_CHOICES = ("Yes, use kpi_date", "No, choose a different view")


@pytest.mark.parametrize("question", [
    _DENIED, "Could you please modify the payment amount?", "UPDATE the transaction status.",
    "Set the amount of this payment to 10", "Please, delete all pending refunds",
    "Show totals and then change the payout currency", "Void this transaction",
    "Reverse the latest settlement", "Edit a ledger entry", "Adjust this account balance",
])
def test_local_financial_write_refusal(question):
    result = screen_prompt(question)
    assert result.blocked and "read-only" in result.reason


@pytest.mark.parametrize("question", [
    "Show the change in payment amounts", "Change in settled volume by month",
    "How did transactions change yesterday?", "Change the chart to daily totals",
    "Change the payment chart to a line graph", "Add payment volume to the chart",
    "Remove failed payments from this report", "Show refund totals and dispute rates",
    "Which payments were modified?", "Update the transaction filter", "Refund transactions by merchant",
])
def test_local_guard_allows_analytics(question):
    assert not screen_prompt(question).blocked


def _assert_refusal(events):
    gate = events["data-safety-gate"]["data"]
    assert gate["level"] == "L0_PROMPT_GUARD" and gate["passed"] is False
    assert "read-only" in gate["reason"]
    assert gate["reason"] == events["text-delta"]["delta"]
    assert events["finish"]["provider_latency_ms"] == 0 and events["finish"]["audit_id"]
    assert not {"data-clarification", "data-visualization", "data-provenance", "error"} & events.keys()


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
    if question == _METRIC_QUESTION or daily:
        status = "sql"
        # Replay the observed planner errors, including guessed SQL after a context reset.
        day = "kpi_date" if executive else "effective_date"
        amount = "gpv_minor" if executive or "role `admin`" in messages[0]["content"] else "gross_amount_minor"
        sql = (
            f"SELECT {day}, SUM({amount}) AS gpv_minor FROM {view} "
            f"WHERE posted_at >= CURRENT_DATE - INTERVAL '{7 if daily else 30} days' "
            f"GROUP BY {day} LIMIT 100"
        )
    elif question == _DENIED:
        pytest.fail("Financial write request reached the provider")
    plan = {
        "status": status, "sql": sql,
        "clarification_question": "Which metric and period should I use?" if status == "clarify" else "",
        "clarification_chips": ["Settled volume", "Approval rate"] if status == "clarify" else [],
        "reason": reason, "target_view": view if sql else "",
        "metric_focus": "Settled GPV" if sql else "", "date_window_label": ("Last 7 days" if daily else "Last 30 days") if sql else "",
        "preferred_chart_type": "line" if daily else "table", "currency": "USD" if sql else "", "filters": [],
    }
    if executive and daily and "ACTIVE_QUERY_ARTIFACT" in tail:
        # Replay the live executive follow-up. After reset, still test guessed SQL.
        plan.update(status="clarify", sql="", clarification_question=_DATE_QUESTION,
                    clarification_chips=list(_DATE_CHOICES))
    if question == "Compare my results.":
        plan["clarification_chips"] = None
    if question == "Which reporting date?":
        plan.update(clarification_question=_DATE_QUESTION, clarification_chips=list(_DATE_CHOICES))
    if question == "Summarize my results.":
        plan["sql"] = "SELECT 1"
    return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(plan)}}]})


def _session(app, role, username):
    client = TestClient(app)
    path = "/api/v1/auth/admin/login" if role == "admin" else "/api/v1/auth/login"
    response = admin_flow.login(client, path, {"identifier": username, "password": _PASSWORD})
    assert response.status_code == 200, response.text
    return client


class _StreamFailure(AssertionError):
    """Only fixed diagnostics may leave the client boundary."""


def _stream_events(response):
    if response.status_code == 503:
        raise _StreamFailure("http_503" if response.headers.get("Retry-After") == "1"
                             else "http_503_bad_retry")
    if response.status_code != 200:
        raise _StreamFailure("http_error")
    if not response.text.endswith("data: [DONE]\n\n"):
        raise _StreamFailure("interrupted_stream")
    frames = [json.loads(s[6:]) for s in response.text.splitlines()
              if s.startswith("data: ") and s != "data: [DONE]"]
    return {frame["type"]: frame for frame in frames}


def _turn(client, question, thread_id=None):
    started = time.perf_counter()
    payload = {"question": question}
    if thread_id:
        payload["thread_id"] = thread_id
    response = client.post("/api/v1/chat/stream", json=payload)
    return _stream_events(response), round((time.perf_counter() - started) * 1000)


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
    total = sum(expected.values())
    return (
        table == series == expected
        and list(table) == list(series) == sorted(expected)
        and visualization["currency_totals"]["USD"]["gpv_minor"] == str(total)
        and f"USD {total / Decimal(100):,.2f}" in events["text-delta"]["delta"]
    )


@pytest.mark.parametrize("role", VALID_ROLES)
def test_calendar_settlement_rules(role):
    plan = SqlGenerationDecision(
        status="sql", sql="SELECT 1", clarification_question="", clarification_chips=(),
        reason="", target_view="", metric_focus="", date_window_label="",
        preferred_chart_type="auto", provider="mock", model="mock",
    )
    day = "kpi_date" if role == "executive_viewer" else "effective_date"
    for period, start, end in [
        ("today", 0, 0), ("yesterday", 1, 1), ("last 1 day", 0, 0),
        ("past 7 days excluding today", 7, 1), ("last 30 days through yesterday", 30, 1),
    ]:
        question = f"Show settled EUR and USD payment volume for {period}"
        result = resolve_settlements(plan, question, {}, role, 500)
        assert f"{day} BETWEEN CURRENT_DATE - {start} AND CURRENT_DATE - {end}" in result.sql
        assert "currency IN ('EUR', 'USD') GROUP BY currency" in result.sql
        assert result.currency == ""
    context = {"sources": [result.target_view], "metric": result.metric_focus, "currency": ""}
    assert resolve_settlements(plan, _FOLLOW_UP, context, role, 500).status == "clarify"
    assert resolve_settlements(plan, _FOLLOW_UP, {}, role, 500).status == "clarify"
    assert resolve_settlements(plan, "Daily settled USD volume last 501 days", {}, role, 500).status == "clarify"
    for custom in [" by merchant", " and approval rate", " vs yesterday", " for UK merchants"]:
        assert resolve_settlements(plan, _METRIC_QUESTION + custom, {}, role, 500) is plan
    filtered = dict(context, filters=["merchant"])
    assert resolve_settlements(plan, _FOLLOW_UP, filtered, role, 500) is plan
    denied = replace(plan, status="out_of_scope")
    assert resolve_settlements(denied, _METRIC_QUESTION, {}, role, 500) is denied


@pytest.mark.parametrize("role", VALID_ROLES)
def test_reporting_date_clarification(role):
    plan = SqlGenerationDecision(
        status="clarify", sql="", clarification_question=_DATE_QUESTION, clarification_chips=_DATE_CHOICES,
        reason="", target_view="", metric_focus="", date_window_label="", preferred_chart_type="auto",
        provider="mock", model="mock", latency_ms=27,
    )
    view = "bi_views.v_bi_exec_kpis"
    context = {"sources": [view], "metric": "Settled payment volume", "currency": "EUR"}

    def resolve(candidate=plan, request=_FOLLOW_UP, memory=context, limit=500):
        return resolve_settlements(candidate, request, memory, role, limit)

    if role != "executive_viewer":
        assert resolve() is plan
        return
    result = resolve()
    assert result.status == "sql" and result.target_view == view
    assert "kpi_date AS effective_date" in result.sql and "currency IN ('EUR')" in result.sql
    assert "kpi_date BETWEEN CURRENT_DATE - 6 AND CURRENT_DATE - 0" in result.sql
    assert not result.clarification_question and not result.clarification_chips
    assert result.preferred_chart_type == "line" and result.latency_ms == 27
    for memory in [{}, dict(context, currency=""), dict(context, filters=["merchant"]),
                   dict(context, metric="Approval rate"), dict(context, sources=["bi_views.v_bi_txn_summary"])]:
        assert resolve(memory=memory).status == "clarify"
    for extra in [" for one merchant", " and approval rate", " vs yesterday", " in USD"]:
        assert resolve(request=_FOLLOW_UP + extra).status == "clarify"
    assert resolve(limit=6).status == "clarify"
    assert resolve(replace(plan, status="out_of_scope")).status == "out_of_scope"
    genuine = replace(plan, clarification_question="Which currency should I use?", clarification_chips=("USD", "EUR"))
    assert resolve(genuine) is genuine
    mixed = replace(plan, clarification_question=_DATE_QUESTION + " Which currency should I use?")
    assert resolve(mixed) is mixed
    assert resolve(replace(plan, currency="USD")).status == "clarify"
    combined = replace(plan, clarification_question="Should we use kpi_date instead of effective_date and include fees?")
    assert resolve(combined) is combined
    assert resolve(replace(plan, target_view="bi_views.v_bi_txn_summary")).status == "clarify"


def test_executive_daily_follow_up_scope():
    role = "executive_viewer"
    context = dict(version=1, role=role, metric="Settled payment volume", currency="EUR",
                   sources=["bi_views.v_bi_exec_kpis"], filters={})
    for question in (_FOLLOW_UP, "Plot the same metric and currency daily for the past 7 days"):
        result = executive_daily_follow_up(question, context, role, 500)
        assert result.provider == "local" and result.preferred_chart_type == "line"
        assert "kpi_date AS effective_date" in result.sql and "currency IN ('EUR')" in result.sql
        assert "kpi_date BETWEEN CURRENT_DATE - 6 AND CURRENT_DATE - 0" in result.sql
        assert result.target_view == "bi_views.v_bi_exec_kpis"
    assert executive_daily_follow_up(_FOLLOW_UP, context, role, 6).status == "clarify"
    for change in [dict(role="admin"), dict(version=2), dict(metric="Approval rate"), dict(currency=""),
                   dict(currency="ZZZ"), dict(filters={"merchant_tier": "Gold"}), dict(filters=None),
                   dict(sources=["bi_views.v_bi_txn_summary"])]:
        assert executive_daily_follow_up(_FOLLOW_UP, context | change, role, 500) is None
    for extra in [" and approval rate", " in USD", " for one merchant", " vs yesterday", " by tier"]:
        assert executive_daily_follow_up(_FOLLOW_UP + extra, context, role, 500) is None
    for other in VALID_ROLES:
        if other != role:
            assert executive_daily_follow_up(_FOLLOW_UP, dict(context, role=other), other, 500) is None


def test_chart_matches_currency_precision_beyond_preview():
    columns = ("effective_date", "currency", "gpv_minor", "minor_unit_exponent")
    rows = [("2026-12-01", "CLP", 123, 0)] * 50 + [("2026-12-02", "KWD", 123, 3)]
    totals = compute_deterministic_metrics(columns, rows, preview_limit=51)
    chart = build_inline_vega_lite_spec(columns, rows, title="GPV", preferred_chart_type="line", preview_limit=51)
    points = chart["data"]["values"]
    assert len(points) == len(totals.preview_rows) == 51
    assert points[0]["gpv_minor"] == 123 and points[-1]["gpv_minor"] == 0.123
    assert totals.currency_totals["CLP"]["gpv_minor"] == "6150"
    assert totals.currency_totals["KWD"]["gpv_major"] == "0.123"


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


def _ranks(values):
    ordered = sorted(values)
    return [round(ordered[math.ceil(p * len(ordered)) - 1], 1) for p in (.5, .95, .99)] if ordered else []


_stream_probe = ContextVar("stream_probe", default=None)


async def _observe_stream(send, message):
    # HTTPX buffers ASGI responses. Observe each body at the application boundary.
    probe = _stream_probe.get()
    body = message.get("body", b"")
    if probe and message["type"] == "http.response.body" and body.startswith(b"data: "):
        submitted, timings, pause = probe
        ms = (time.perf_counter() - submitted) * 1000
        if "first_frame" not in timings:
            timings["first_frame"] = ms
            if pause is not None:
                await pause()
        if body.startswith(b'data: {"type": "data-visualization"'):
            timings.setdefault("first_result", ms)
    await send(message)


async def test_capacity_stream_probe():
    delivered = []
    paused = asyncio.Event()

    async def send(message):
        delivered.append(message)

    async def pause():
        assert len(delivered) == 1
        paused.set()

    frames = [{"type": "http.response.start", "status": 200},
              {"type": "http.response.body", "body": b'data: {"type": "start"}'},
              {"type": "http.response.body", "body": b'data: {"type": "data-visualization"}'}]
    timings = {}
    token = _stream_probe.set((time.perf_counter(), timings, pause))
    try:
        await _observe_stream(send, frames[0])
        assert not timings
        await _observe_stream(send, frames[1])
        assert paused.is_set() and set(timings) == {"first_frame"}
        await _observe_stream(send, frames[2])
        assert 0 <= timings["first_frame"] <= timings["first_result"]
        assert delivered == frames
    finally:
        _stream_probe.reset(token)


@contextmanager
def _capacity_probe(state):
    """Time fixed boundaries only in the opt-in test. Context follows the SSE producer task."""
    from functools import wraps
    from app.agent import pipeline
    from app.api import auth_routes

    current = ContextVar("capacity_sample", default=None)
    rows = []

    @contextmanager
    def span(key):
        row = current.get()
        start = time.perf_counter()
        try:
            yield
        finally:
            if row is not None:
                row[key] = row.get(key, 0) + (time.perf_counter() - start) * 1000

    def observe(target, attr, label):
        original = getattr(target, attr)

        @wraps(original)
        async def timed(*args, **kwargs):
            key = label
            if attr == "_db_call":
                key = {"execute_checked": "execution", "run_explain_guard": "explain",
                       "write_query_audit_log": "audit", "save_chat_message": "history_write"}.get(
                           getattr(getattr(args[0], "func", args[0]), "__name__", ""), "context_read")
            if key == "slot_wait" and (row := current.get()) is not None:
                slots = state["checkout_slots"]
                phase = "resume" if args[0] is not None else "initial"
                row["queue_ahead"] = max(row.get("queue_ahead", 0), slots.waiting)
                with span(phase + "_wait"), span(key):
                    return await original(*args, **kwargs)
            if key == "checkout":
                row = current.get()
                if row is not None:
                    row["checkouts"] = row.get("checkouts", 0) + 1
                    phase = "resume" if args[2] is not None else "initial"
                    from psycopg_pool import PoolTimeout, TooManyRequests
                    try:
                        with span(phase), span(key):
                            result = await original(*args, **kwargs)
                    except (PoolTimeout, TooManyRequests) as exc:
                        cause = "queue_full" if isinstance(exc, TooManyRequests) else "pool_timeout"
                        row[phase + "_" + cause] = 1
                        raise
                    started = time.perf_counter()

                    def released():
                        name = phase + "_hold"
                        row[name] = row.get(name, 0) + (time.perf_counter() - started) * 1000

                    args[1].callback(released)
                    return result
            with span(key):
                return await original(*args, **kwargs)

        @wraps(original)
        def sync(*args, **kwargs):
            with span(label):
                return original(*args, **kwargs)

        patch.setattr(target, attr, timed if asyncio.iscoroutinefunction(original) else sync)

    @contextmanager
    def sample(workspace, submitted=None, pause=None):
        assert workspace in ("A", "B") and len(rows) < 100
        row = {"workspace": workspace}
        if submitted is not None:
            row["start_delay"] = (time.perf_counter() - submitted) * 1000
        rows.append(row)
        token = current.set(row)
        stream_token = _stream_probe.set((submitted or time.perf_counter(), row, pause))
        try:
            with span("complete"):
                yield row
        finally:
            _stream_probe.reset(stream_token)
            current.reset(token)

    def report(label):
        # Sum repeated operations per turn first. The slot wait is part of checkout.
        timings = {}
        for row in rows:
            if "slot_wait" in row and row["complete"] > 0:
                row["wait_percent"] = 100 * row["slot_wait"] / row["complete"]
                row["checkout_other"] = row["checkout"] - row["slot_wait"]
        for key in sorted({k for row in rows for k in row} - {"workspace"}):
            values = [row[key] for row in rows if key in row]
            timings[key] = [len(values), *_ranks(values)]
        for group in ("A", "B"):
            values = [r["complete"] for r in rows if r["workspace"] == group]
            timings[group] = [len(values), *_ranks(values)]
        timings["queue_ahead_max"] = max((r.get("queue_ahead", 0) for r in rows), default=0)
        print("CAPACITY", label, json.dumps(timings, separators=(",", ":")), flush=True)
        rows.clear()
        return timings

    with pytest.MonkeyPatch.context() as patch:
        observe(state["checkout_slots"], "acquire", "slot_wait")
        observe(auth_routes, "_checkout_runtime", "checkout")
        observe(state["planner_budget"].slots, "acquire", "admission")
        observe(pipeline, "_db_call", "db")
        for name in ("compute_deterministic_metrics", "build_inline_vega_lite_spec",
                     "explain_sql_plain_english", "build_query_result_snapshot"):
            observe(pipeline, name, "formatting")
        yield sample, report


async def _planner_baseline(app, state, clients, turn, totals, sample, report):
    """Two four-role bursts within the default ten dispatches/minute, using the real router."""
    from app.api.chat_routes import get_llm_router

    async def delayed(request):
        await asyncio.sleep(.05)
        return _scripted_provider(request)

    # Same actors in each burst. Cold refers to first chat after login, not a cold database.
    tenants = list(totals)
    keys = [(tenants[i % 2], role) for i, role in enumerate(VALID_ROLES)]
    assert all(k in clients for k in keys)

    async def run(key):
        with sample("A" if key[0] == tenants[0] else "B"):
            result = await turn(key)
        assert _reconciles(result, totals[key[0]]), "Unexpected synthetic planner result"

    async with httpx.AsyncClient(transport=httpx.MockTransport(delayed)) as mock:
        with pytest.MonkeyPatch.context() as patch:
            patch.delitem(app.dependency_overrides, get_llm_router)
            patch.setitem(state, "planner_client", mock)
            for phase in ("first", "warm"):
                await asyncio.gather(*(run(key) for key in keys))
                measured = report(phase)
                assert measured["admission"][0] == len(keys)
                assert measured["execution"][0] == len(keys)


async def _skew_and_retention(turn, totals, state):
    """Separate untimed-for-capacity runs. Track traced allocations without retaining payloads."""
    import tracemalloc

    async def one(key):
        start = time.perf_counter()
        assert _reconciles(await turn(key), totals[key[0]])
        return round((time.perf_counter() - start) * 1000, 1)

    tenants = list(totals)
    roles = list(VALID_ROLES)
    owned = not tracemalloc.is_tracing()
    if owned:
        tracemalloc.start()
    try:
        for i in range(4):
            keys = [(tenants[i % 2], roles[n % len(roles)]) for n in range(24)]
            keys.append((tenants[1 - i % 2], roles[i % len(roles)]))
            times = await asyncio.gather(*(one(k) for k in keys))
            await asyncio.sleep(.25)
            gc.collect()
            slots = state["checkout_slots"]
            assert slots.available == slots.capacity and not slots.waiting
            print("SKEW", i + 1, "majority_p95", _ranks(times[:-1])[1], "minority", times[-1],
                  "traced_bytes", *tracemalloc.get_traced_memory(), flush=True)
        await asyncio.sleep(2)
        gc.collect()
        print("SKEW idle_bytes", *tracemalloc.get_traced_memory(), flush=True)
        if owned:
            # Only emit fixed categories, never source paths or allocation contents.
            retained = {}
            for stat in tracemalloc.take_snapshot().statistics("filename"):
                path = stat.traceback[0].filename.replace("\\", "/")
                group = next((name for name in ("logging", "_pytest", "httpx", "asyncio", "psycopg",
                                                "pydantic", "backend/app", "tests/phase3")
                              if "/" + name + "/" in path), "other")
                retained[group] = retained.get(group, 0) + stat.size
            print("SKEW retained", json.dumps(retained), flush=True)
    finally:
        if owned:
            tracemalloc.stop()


def _stress_sizes():
    sizes = tuple(int(v) for v in os.getenv("VAULTBI_STRESS_SIZES", "25,50,100").split(","))
    if len(set(sizes)) != len(sizes) or any(n < 1 or n > 100 for n in sizes):
        raise ValueError("Use distinct burst sizes from 1 through 100")
    return sizes


@pytest.mark.parametrize("status, retry, expected", [
    (503, "1", "http_503"), (503, "0", "http_503_bad_retry"),
    (403, "1", "http_error"), (200, "1", "interrupted_stream"),
])
def test_capacity_stream_boundary(status, retry, expected):
    reply = httpx.Response(status, headers={"Retry-After": retry}, text="synthetic-private")
    with pytest.raises(_StreamFailure) as failure:
        _stream_events(reply)
    assert str(failure.value) == expected


def test_capacity_results():
    result = {"finish": {"thread_id": "one"}, "data-provenance": {"data": {"can_export_csv": True}}}
    seen = set()
    assert _check_result(result, "admin", False, None, seen) == "financial_mismatch"
    assert _check_result(result, "executive_viewer", True, None, seen) == "isolation_failure"
    assert _check_result(result, "admin", True, None, seen) == "success"
    assert _check_result(result, "admin", True, None, seen) == "isolation_failure"
    assert _check_result(result, "admin", True, "two", seen) == "isolation_failure"
    assert _check_result(result, "admin", True, "one", seen) == "success"
    gate = {"data-safety-gate": {"data": {"passed": False, "level": "LLM_ROUTER"}}}
    assert _check_result(gate, "admin", False, None, seen) == "planner_rejection"
    busy = {"error": {"errorText": "The database is busy."}}
    assert _check_result(busy, "admin", False, None, seen) == "stream_busy"


def test_capacity_sizes(monkeypatch):
    monkeypatch.delenv("VAULTBI_STRESS_SIZES", raising=False)
    assert _stress_sizes() == (25, 50, 100)
    monkeypatch.setenv("VAULTBI_STRESS_SIZES", "15")
    assert _stress_sizes() == (15,)
    for invalid in ("", "25,25", "0", "101", "-1"):
        monkeypatch.setenv("VAULTBI_STRESS_SIZES", invalid)
        with pytest.raises(ValueError):
            _stress_sizes()


def _available_mib():
    if sys.platform == "win32":
        import ctypes

        class Memory(ctypes.Structure):
            _fields_ = [("size", ctypes.c_uint32), ("load", ctypes.c_uint32),
                        ("total", ctypes.c_uint64), ("available", ctypes.c_uint64),
                        ("remaining", ctypes.c_uint64 * 5)]

        info = Memory()
        info.size = ctypes.sizeof(info)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(info)):
            return info.available // (1024 ** 2)
    elif sys.platform.startswith("linux"):
        with open("/proc/meminfo") as stream:
            for line in stream:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    return None


def _check_result(result, role, matches, thread, seen):
    if "error" in result:
        return "stream_busy" if "database is busy" in result["error"].get("errorText", "") else "stream_error"
    gate = result.get("data-safety-gate", {}).get("data", {})
    if gate.get("passed") is False:
        return "planner_rejection" if gate.get("level") in ("LLM_ROUTER", "PLANNER_SCOPE") else "gate_rejection"
    tid = result["finish"]["thread_id"]
    if not tid or (tid != thread if thread else tid in seen):
        return "isolation_failure"
    if result["data-provenance"]["data"]["can_export_csv"] != (role != "executive_viewer"):
        return "isolation_failure"
    if not matches:
        return "financial_mismatch"
    seen.add(tid)
    return "success"


async def _drain(state):
    pool, slots = state["runtime_pool"], state["checkout_slots"]
    async with asyncio.timeout(5):
        while True:
            stats = pool.get_stats()
            if (stats["pool_available"] == stats["pool_size"] and not stats["requests_waiting"]
                    and slots.available == slots.capacity and not slots.waiting):
                assert stats["pool_size"] <= pool.max_size
                return stats
            await asyncio.sleep(.01)


async def _verify_recovery(turn, state, totals, names):
    start = time.perf_counter()
    seen = set()
    async with asyncio.timeout(10):
        await _drain(state)
        recovered = await asyncio.gather(*(turn(k) for k in names))
        for (tenant, role), result in zip(names, recovered):
            outcome = _check_result(result, role, _reconciles(result, totals[tenant]), None, seen)
            assert outcome == "success"
        stats = await _drain(state)
    print("RECOVERY", len(seen), "ms", round((time.perf_counter() - start) * 1000, 1),
          "free", stats["pool_available"], "waiters", state["checkout_slots"].waiting, flush=True)


async def _stress_chat(turn, state, totals, daily, clients, rounds, sample, report):
    """Time submission through SSE completion, including failed attempts."""
    pool = state["runtime_pool"]
    owners = list(clients)
    sizes = _stress_sizes()
    requested = rounds * sum(sizes) * 2
    seen, counts = set(), Counter()

    def summary():
        attempted = counts.total()
        print("STRESS summary", "requested", requested, "attempted", attempted,
              "successful", counts["success"], "skipped", requested - attempted,
              "outcomes", dict(counts), flush=True)

    for cycle in range(rounds):
        for size in sizes:
            keys = [owners[(i + cycle) % len(owners)] for i in range(size)]
            threads = [None] * size
            for kind in ("total", "chart"):
                latencies, lags = [], []
                batch = Counter()
                by_role = {r: [] for r in VALID_ROLES}
                stop = asyncio.Event()
                waits = Counter()

                async def heartbeat():
                    while not stop.is_set():
                        now = time.perf_counter()
                        await asyncio.sleep(.02)
                        lags.append(round((time.perf_counter() - now - .02) * 1000, 1))

                def poll():
                    # Aggregate active sessions only in the disposable test database.
                    return observer.execute("""
                        SELECT count(*) FILTER (WHERE wait_event_type = 'Lock'),
                               count(*) FILTER (WHERE wait_event_type = 'IO'),
                               count(*) FILTER (WHERE wait_event_type IS NOT NULL)
                        FROM pg_stat_activity WHERE datname = current_database()
                        AND pid <> pg_backend_pid() AND state = 'active'
                    """).fetchone()

                async def sample_waits():
                    while not stop.is_set():
                        lock, io_wait, total = await asyncio.to_thread(poll)
                        waits["samples"] += 1
                        for label, value in (("lock", lock), ("io", io_wait), ("any", total)):
                            waits[label] = max(waits[label], value)
                        try:
                            await asyncio.wait_for(stop.wait(), .25)
                        except TimeoutError:
                            pass

                async def request(i, key):
                    tenant, role = key
                    question = _METRIC_QUESTION if kind == "total" else _FOLLOW_UP
                    with sample("A" if tenant == owners[0][0] else "B", start):
                        try:
                            result = await turn(key, question, threads[i])
                        except _StreamFailure as exc:
                            outcome = str(exc)
                        except httpx.TransportError:
                            outcome = "transport_error"
                        except (KeyError, TypeError, ValueError):
                            outcome = "malformed_stream"
                        else:
                            outcome = None
                    ms = round((time.perf_counter() - start) * 1000, 1)
                    latencies.append(ms)
                    by_role[role].append(ms)
                    if outcome is None:
                        try:
                            matches = (_reconciles(result, totals[tenant]) if kind == "total"
                                       else _daily_chart_matches(result, daily[tenant]))
                            outcome = _check_result(result, role, matches, threads[i], seen)
                        except (KeyError, TypeError, AttributeError, ArithmeticError, ValueError):
                            outcome = "malformed_result"
                        if outcome == "success":
                            threads[i] = result["finish"]["thread_id"]
                    batch[outcome] += 1

                before = pool.get_stats()
                with connect_direct(autocommit=True) as observer:
                    monitor = asyncio.create_task(heartbeat())
                    sampler = asyncio.create_task(sample_waits())
                    cpu = time.process_time()
                    start = time.perf_counter()
                    try:
                        await asyncio.gather(*(request(i, k) for i, k in enumerate(keys)))
                        elapsed = time.perf_counter() - start
                        cpu_ms = round((time.process_time() - cpu) * 1000)
                    finally:
                        stop.set()
                        await asyncio.gather(monitor, sampler)
                counts.update(batch)
                stats = await _drain(state)
                measured = report(f"{cycle + 1}-{size}-{kind}")
                assert measured["complete"][0] == batch.total() == size
                errors = size - batch["success"]
                if not errors:
                    for stage in ("checkout", "slot_wait", "execution", "formatting", "first_frame", "first_result"):
                        assert measured[stage][0] == size
                print("STRESS", cycle+1, size, kind, "outcomes", dict(batch), "s", round(elapsed, 3),
                      "ms", _ranks(latencies), "lag", max(lags, default=0), "free", stats["pool_available"],
                      "queue_peak_ahead", measured["queue_ahead_max"], "cpu_ms", cpu_ms, "available_mib", _available_mib(),
                      "db_wait_peaks", dict(waits), "pool_wait_ms",
                      stats.get("requests_wait_ms", 0) - before.get("requests_wait_ms", 0),
                      "blocks", sys.getallocatedblocks(), "role_p95",
                      {r: _ranks(v)[1] for r, v in by_role.items() if v}, flush=True)
                gc.collect()
                if errors:
                    print("STRESS checkout failures",
                          {k: v[0] for k, v in measured.items() if k.endswith(("_pool_timeout", "_queue_full"))},
                          flush=True)
                    if batch.keys() & {"isolation_failure", "financial_mismatch",
                                       "malformed_result", "http_503_bad_retry"}:
                        summary()
                        pytest.fail("Unsafe stress result")
                    await _verify_recovery(turn, state, totals, clients)
                    break
    summary()
    return counts.total() - counts["success"]


async def _fairness_checks(turn, state, totals, clients):
    """Keep skew, stalled readers and cancellations outside the balanced samples."""
    tenants = list(totals)
    roles = list(VALID_ROLES)
    seen = set()

    async def checked(key, start, pause=None):
        tenant, role = key
        timings = {}
        token = _stream_probe.set((start, timings, pause))
        try:
            result = await turn(key)
        finally:
            _stream_probe.reset(token)
        elapsed = round((time.perf_counter() - start) * 1000, 1)
        assert _check_result(result, role, _reconciles(result, totals[tenant]), None, seen) == "success"
        assert "first_result" in timings
        return elapsed

    majority = 49 if os.getenv("VAULTBI_TEST_FAIRNESS") == "deep" else 24
    for index, tenant in enumerate(tenants):
        other = tenants[1 - index]
        for role in roles:
            # Submit the low-volume workspace last, behind the majority.
            keys = [(tenant, roles[n % len(roles)]) for n in range(majority)] + [(other, role)]
            start = time.perf_counter()
            async with asyncio.timeout(10):
                times = await asyncio.gather(*(checked(k, start) for k in keys))
            await _drain(state)
            print("FAIR skew", index, role, "majority_p95", _ranks(times[:-1])[1],
                  "peer_ms", times[-1], flush=True)

    slots = state["checkout_slots"]
    # Block the first body write for one pool width while peers complete.
    release = asyncio.Event()
    paused = asyncio.Event()
    stalled = 0

    async def pause():
        nonlocal stalled
        stalled += 1
        if stalled == slots.capacity:
            paused.set()
        await release.wait()

    start = time.perf_counter()
    async with asyncio.timeout(10), asyncio.TaskGroup() as group:
        slow = [group.create_task(checked((tenants[0], roles[i % len(roles)]), start, pause))
                for i in range(slots.capacity)]
        try:
            await paused.wait()
            submitted = time.perf_counter()
            peers = await asyncio.gather(*(checked((tenants[1], role), submitted) for role in roles))
            await _drain(state)
            assert all(not task.done() for task in slow)
            print("FAIR stalled", stalled, "peer_ms", peers, "free_slots", slots.available, flush=True)
        finally:
            release.set()
    await _drain(state)

    # Cancel every other queued request, keeping one survivor per tenant and role.
    async with asyncio.timeout(10), asyncio.TaskGroup() as group:
        with ExitStack() as held:
            for _ in range(slots.capacity):
                await slots.acquire()
                held.callback(slots.release)
            start = time.perf_counter()
            queued = [group.create_task(checked(k, start)) for k in clients for _ in range(2)]
            while slots.waiting != len(queued):
                await asyncio.sleep(.005)
            for task in queued[::2]:
                task.cancel()
            await asyncio.gather(*queued[::2], return_exceptions=True)
            assert all(t.cancelled() for t in queued[::2])
            assert slots.waiting == len(clients)
    survivors = [task.result() for task in queued[1::2]]
    await _drain(state)
    print("FAIR cancelled", len(clients), "survived", len(survivors),
          "max_ms", max(survivors), "waiters", slots.waiting, flush=True)
    await asyncio.sleep(2)
    await _verify_recovery(turn, state, totals, clients)
    keys = list(clients)
    start = time.perf_counter()
    async with asyncio.timeout(10):
        times = await asyncio.gather(*(checked(keys[i % len(keys)], start) for i in range(25)))
    await _drain(state)
    print("FAIR cooldown 25", "p95_ms", _ranks(times)[1], flush=True)


async def _paced_chat(turn, state, totals, daily, clients):
    """Submit 20 requests per second for 30 seconds without waiting for replies."""
    owners = list(clients)
    threads = [None] * 300
    seen = set()
    pending = set()
    latencies, delays = [], []
    peak = dropped = 0

    async def request(i, due):
        delays.append((time.perf_counter() - due) * 1000)
        index = i % len(threads)
        key = owners[index % len(owners)]
        tenant, role = key
        chart = i >= len(threads)
        thread = threads[index]
        if chart:
            assert thread is not None, "Parent total missing at follow-up deadline"
        result = await turn(key, _FOLLOW_UP if chart else _METRIC_QUESTION, thread)
        latencies.append((time.perf_counter() - due) * 1000)
        matches = (_daily_chart_matches(result, daily[tenant]) if chart else _reconciles(result, totals[tenant]))
        assert _check_result(result, role, matches, thread, seen) == "success"
        threads[index] = result["finish"]["thread_id"]

    began = time.perf_counter()
    async with asyncio.timeout(45), asyncio.TaskGroup() as group:
        for i in range(600):
            due = began + i / 20
            await asyncio.sleep(max(0, due - time.perf_counter()))
            if len(pending) >= 20:
                dropped += 1
                continue
            task = group.create_task(request(i, due))
            pending.add(task)
            task.add_done_callback(pending.discard)
            peak = max(peak, len(pending))
    await _drain(state)
    print("PACED", "completed", len(latencies), "dropped", dropped, "peak", peak,
          "delay_ms", _ranks(delays), "response_ms", _ranks(latencies), flush=True)
    assert not dropped and len(latencies) == 600


def _rss_kib():
    """Current process resident memory, excluding PostgreSQL. No peak-RSS substitution."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("size", wintypes.DWORD), ("faults", wintypes.DWORD),
                        ("peak", ctypes.c_size_t), ("working", ctypes.c_size_t),
                        ("other", ctypes.c_size_t * 6)]

        info = Counters()
        info.size = ctypes.sizeof(info)
        if ctypes.windll.psapi.GetProcessMemoryInfo(wintypes.HANDLE(-1), ctypes.byref(info), info.size):
            return info.working // 1024
    elif sys.platform.startswith("linux"):
        with open("/proc/self/statm") as stream:
            return int(stream.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") // 1024
    return None


def _soak_process(cookies, totals, daily, width, offset, pairs, capacity):
    # Spawn a fresh interpreter so each worker owns its event loop and pool.
    return asyncio.run(_soak_worker(cookies, totals, daily, width, offset, pairs, capacity))


async def _soak_worker(cookies, totals, daily, width, offset, pairs, capacity):
    from app.api.auth_routes import get_settings_dep
    from app.api.chat_routes import get_llm_router
    from app.db.admission import CheckoutSlots
    from app.main import create_app

    settings = replace(get_settings(), cookie_secure=False, app_env="test", llm_mode="synthetic_pilot",
                       groq_api_key="offline", llm_synthetic_tenants=frozenset(totals),
                       max_explain_cost=1_000_000, max_plan_rows=1_000_000)
    app = create_app()
    router = FreeCloudLlmRouter(settings, transport=httpx.MockTransport(_scripted_provider))
    app.dependency_overrides[get_settings_dep] = lambda: settings
    app.dependency_overrides[get_llm_router] = lambda: router
    async with AsyncExitStack() as stack:
        state = await stack.enter_async_context(app.router.lifespan_context(app))
        # Resize both limits before any connection is borrowed in this child.
        pool = state["runtime_pool"]
        if capacity != pool.max_size:
            pool.resize(0, capacity)
            state["checkout_slots"] = CheckoutSlots(capacity)
        assert pool.max_size == state["checkout_slots"].capacity == capacity

        async def worker(scope, receive, send):
            scope["state"] = state.copy()
            await app(scope, receive, lambda message: _observe_stream(send, message))

        pilot = os.getenv("VAULTBI_TEST_SOAK") == "pilot"
        clients = {}
        for key, jar in cookies.items():
            client = clients[key] = await stack.enter_async_context(httpx.AsyncClient(
                transport=httpx.ASGITransport(app=worker), base_url="https://testserver"))
            # Match Set-Cookie scope so rotation replaces the previous cookie.
            for name, value in jar.items():
                client.cookies.set(name, value, domain="testserver.local", path="/")
        owners = list(clients)
        samples, rss = [], [_rss_kib()]
        first_results = []

        refresh_ms = []
        rotations = 0
        idle = []
        seen = set()

        async def refresh(key):
            nonlocal rotations
            tenant, role = key
            admin = role == "admin"
            path = "/api/v1/auth/admin/refresh" if admin else "/api/v1/auth/refresh"
            cookie = "admin_refresh_token" if admin else "refresh_token"
            client = clients[key]
            previous = client.cookies.get(cookie)
            start = time.perf_counter()
            response = await client.post(path)
            refresh_ms.append((time.perf_counter() - start) * 1000)
            assert response.status_code == 200
            user = response.json()["user"]
            assert user["tenant_id"] == str(tenant) and user["role"] == role
            updated = client.cookies.get(cookie)
            if not previous or not updated:
                pytest.fail("Missing session cookie during synthetic refresh")
            rotations += int(previous != updated)

        async def lane(index, first, end):
            for pair in range(first, end):
                if pilot and index < len(owners) and pair == first + 4:
                    await refresh(owners[index])
                key = owners[(index + offset + pair) % len(owners)]
                tenant, role = key
                thread = None
                for question in (_METRIC_QUESTION, _FOLLOW_UP):
                    start = time.perf_counter()
                    timings = {}
                    token = _stream_probe.set((start, timings, None))
                    try:
                        reply = await clients[key].post("/api/v1/chat/stream", json={
                            "question": question, "thread_id": thread,
                        })
                    finally:
                        _stream_probe.reset(token)
                    result = _stream_events(reply)
                    first_results.append(timings["first_result"])
                    elapsed = (time.perf_counter() - start) * 1000
                    assert result["data-provenance"]["data"]["can_export_csv"] == (role != "executive_viewer")
                    if thread is None:
                        assert _reconciles(result, totals[tenant])
                        thread = result["finish"]["thread_id"]
                        assert thread and thread not in seen
                        seen.add(thread)
                    else:
                        assert result["finish"]["thread_id"] == thread
                        assert _daily_chart_matches(result, daily[tenant])
                    samples.append(elapsed)
                    if len(samples) % (width * pairs // 2) == 0:
                        rss.append(_rss_kib())

        began = time.perf_counter()
        step = pairs // 4 if pilot else pairs
        for first in range(0, pairs, step):
            await asyncio.wait_for(asyncio.gather(*(lane(i, first, first + step) for i in range(width))),
                                   timeout=9 * step)
            if pilot and first + step < pairs:
                await _drain(state)
                await asyncio.sleep(2)
                gc.collect()
                idle.append(_rss_kib())
        ended = time.perf_counter()
        await asyncio.sleep(2)
        gc.collect()
        rss.append(_rss_kib())
        slots = state["checkout_slots"]
        stats = state["runtime_pool"].get_stats()
        assert slots.available == slots.capacity and slots.waiting == 0
        assert stats["pool_available"] == stats["pool_size"] <= capacity and not stats["requests_waiting"]
        if pilot:
            assert len(refresh_ms) == len(owners) * 4 and rotations >= len(owners)
            idle.append(rss[-1])
        # Only pass synthetic session state between the local test processes.
        renewed = {k: dict(c.cookies) for k, c in clients.items()} if pilot else {}
        return began, ended, samples, rss, refresh_ms, rotations, idle, renewed, first_results


async def _sustained_chat(clients, totals, daily):
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor

    cookies = {key: dict(client.cookies) for key, client in clients.items()}
    extended = os.getenv("VAULTBI_TEST_SOAK") == "extended"
    pilot = os.getenv("VAULTBI_TEST_SOAK") == "pilot"
    pairs = 40 if pilot else 100 if extended else 20
    concurrency = 20 if pilot else 24
    for count in ((1, 2, 2, 1) if pilot else (1, 2)):
        width = concurrency // count
        capacity = 8 // count if extended or pilot else 8
        # Only one process rotates each session. Split by workspace and role.
        groups = [cookies] * count
        if pilot and count == 2:
            groups = [{key: jar for key, jar in cookies.items()
                       if (list(totals).index(key[0]) + list(VALID_ROLES).index(key[1])) % 2 == i}
                      for i in range(count)]
        with ProcessPoolExecutor(count, mp_context=multiprocessing.get_context("spawn")) as executor:
            workers = await asyncio.gather(*(asyncio.get_running_loop().run_in_executor(
                executor, _soak_process, groups[i], totals, daily, width, i * width, pairs, capacity
            ) for i in range(count)))
        assert max(w[0] for w in workers) < min(w[1] for w in workers)
        duration = max(w[1] for w in workers) - min(w[0] for w in workers)
        samples = [ms for w in workers for ms in w[2]]
        assert len(samples) == concurrency * pairs * 2
        for worker in workers:
            cookies.update(worker[7])
        quarter = width * pairs // 2
        p95 = [_ranks([ms for w in workers for ms in w[2][q*quarter:(q+1)*quarter]])[1] for q in range(4)]
        print("SOAK", json.dumps(dict(workers=count, slots_per_worker=capacity, quarter_p95=p95,
              first_result_ms=_ranks([ms for w in workers for ms in w[8]]),
              refreshes=sum(len(w[4]) for w in workers), rotations=sum(w[5] for w in workers),
              refresh_ms=_ranks([ms for w in workers for ms in w[4]]), idle_kib=[w[6] for w in workers],
              requests=len(samples), seconds=round(duration, 2),
              rps=round(len(samples) / duration, 2), ms=_ranks(samples), rss_kib=[w[3] for w in workers])),
              flush=True)


@pytest.mark.db
@pytest.mark.runtime
async def test_concurrent_pooled_chat(monkeypatch):
    """Share one worker and real PostgreSQL sessions across two synthetic workspaces."""
    from app.api.auth_routes import get_settings_dep
    from app.api.chat_routes import get_llm_router
    from app.main import create_app

    tenants = (uuid.uuid4(), uuid.uuid4())
    settings = replace(get_settings(), cookie_secure=False, app_env="test", llm_mode="synthetic_pilot",
                       groq_api_key="offline", llm_synthetic_tenants=frozenset(tenants),
                       max_explain_cost=1_000_000, max_plan_rows=1_000_000)
    names, totals, daily = {}, {}, {}
    with connect_direct() as db:
        apply_migrations(db)
        run_reference_ingestion(db, offline=True)
        today = db.execute("SELECT CURRENT_DATE").fetchone()[0]
        for i, tenant in enumerate(tenants):
            seed_rich_bi_timeseries(db, tenant_id=tenant, seed=20260430+i, as_of_date=today)
            amounts = db.execute("""
                SELECT effective_date, SUM(gross_amount_minor) FROM fintech_core.transactions
                WHERE tenant_id=%s AND currency='USD' AND status='settled' AND txn_type IN ('sale','capture')
                AND effective_date BETWEEN CURRENT_DATE-29 AND CURRENT_DATE GROUP BY effective_date
            """, (tenant,)).fetchall()
            totals[tenant] = sum(n for d, n in amounts)
            daily[tenant] = {d.isoformat(): n for d, n in amounts if (today-d).days < 7}
            for role in VALID_ROLES:
                name = names[tenant, role] = f"load_{uuid.uuid4().hex}"
                upsert_verified_user(db, username=name, email=f"{name}@example.com",
                                     password=_PASSWORD, role=role, tenant_id=tenant)
    assert len(set(totals.values())) == 2 and daily[tenants[0]] != daily[tenants[1]]

    release, ready = asyncio.Event(), asyncio.Event()
    active = 0
    simulate_timeout = False
    target = len(names) * 2

    async def provider(request):
        nonlocal active
        active += 1
        if active == target:
            ready.set()
        try:
            await release.wait()
            if simulate_timeout:
                raise httpx.ReadTimeout("synthetic")
            return _scripted_provider(request)
        finally:
            active -= 1

    planner = FreeCloudLlmRouter(settings, transport=httpx.MockTransport(provider))
    pool_size = int(os.getenv("VAULTBI_TEST_POOL_SIZE", "8"))
    if pool_size not in (4, 8, 12):
        raise ValueError("Use a test pool size of 4, 8 or 12")
    if pool_size != 8:
        from app.db.connection import runtime_pool

        def sized_pool(url):
            pool = runtime_pool(url)
            pool.resize(0, pool_size)
            return pool

        monkeypatch.setattr("app.main.runtime_pool", sized_pool)
    monkeypatch.setenv("DEFAULT_TENANT_ID", str(tenants[0]))
    app = create_app()
    app.dependency_overrides[get_llm_router] = lambda: planner
    clients = {}
    async with AsyncExitStack() as stack:
        state = await stack.enter_async_context(app.router.lifespan_context(app))
        pool = state["runtime_pool"]

        async def worker(scope, receive, send):
            scope["state"] = state.copy()
            await app(scope, receive, lambda message: _observe_stream(send, message))

        for key, name in names.items():
            tenant, role = key
            login_settings = replace(settings, default_tenant_id=tenant)
            app.dependency_overrides[get_settings_dep] = lambda: login_settings
            client = clients[key] = await stack.enter_async_context(httpx.AsyncClient(
                transport=httpx.ASGITransport(app=worker), base_url="https://testserver"))
            path = "/api/v1/auth/admin/login" if role == "admin" else "/api/v1/auth/login"
            response = await admin_flow.async_login(client, path, {"identifier": name, "password": _PASSWORD})
            assert response.status_code == 200
        app.dependency_overrides[get_settings_dep] = lambda: settings

        async def turn(key, question=_METRIC_QUESTION, thread=None):
            response = await clients[key].post("/api/v1/chat/stream", json={"question": question, "thread_id": thread})
            return _stream_events(response)

        failed = 0
        rounds = int(os.getenv("VAULTBI_STRESS_ROUNDS", "0"))
        if rounds < 0:
            raise ValueError("Stress rounds must be nonnegative")
        if rounds:
            with _capacity_probe(state) as (sample, report):
                await _planner_baseline(app, state, clients, turn, totals, sample, report)

        keys = list(names) * 2
        started = time.perf_counter()
        tasks = [asyncio.create_task(turn(key)) for key in keys]
        try:
            await asyncio.wait_for(ready.wait(), 4)
            probe = time.perf_counter()
            assert (await client.get("/api/v1/chat/models")).status_code == 200
            print(f"overlap={active} probe_ms={(time.perf_counter()-probe)*1000:.1f}")
        finally:
            print(f"waiting={active} pool={pool.get_stats()}")
            release.set()
            results = await asyncio.gather(*tasks)
        print(f"first_batch_ms={(time.perf_counter()-started)*1000:.1f}")
        threads = []
        for (tenant, role), result in zip(keys, results):
            assert _reconciles(result, totals[tenant]), result.keys()
            assert result["data-provenance"]["data"]["can_export_csv"] == (role != "executive_viewer")
            threads.append(result["finish"]["thread_id"])
        assert len(set(threads)) == len(keys)
        started = time.perf_counter()
        charts = await asyncio.gather(*(turn(k, _FOLLOW_UP, t) for k, t in zip(keys, threads)))
        print(f"chart_batch_ms={(time.perf_counter()-started)*1000:.1f}")
        for (tenant, role), chart, thread in zip(keys, charts, threads):
            assert chart["finish"]["thread_id"] == thread and _daily_chart_matches(chart, daily[tenant])
        for (tenant, role), thread in zip(keys, threads):
            other = next(t for t in tenants if t != tenant)
            peer = next(r for r in VALID_ROLES if r != role)
            for outsider in (clients[other, role], clients[tenant, peer]):
                assert (await outsider.get(f"/api/v1/chat/threads/{thread}")).status_code == 404

        # More requests than the default AnyIO worker limit must still make progress.
        probes = await asyncio.gather(*(clients[keys[i % len(keys)]].get("/api/v1/chat/models")
                                        for i in range(50)))
        assert all(r.status_code == 200 for r in probes)
        if rounds:
            slots = state["checkout_slots"]
            policies = ("strict", "adaptive", "adaptive", "strict") if os.getenv(
                "VAULTBI_TEST_COMPARE") == "1" else ("strict",)
            for policy in policies:
                await _drain(state)
                print("SCHEDULER", policy, flush=True)
                with pytest.MonkeyPatch.context() as change:
                    if policy == "adaptive":
                        def adaptive_limit(arrivals):
                            return 2 if arrivals > max(3 * slots.capacity, 2 * (slots.waiting - arrivals)) else 1

                        change.setattr(slots, "_arrival_limit", adaptive_limit)
                    with _capacity_probe(state) as (sample, report):
                        failed += await _stress_chat(turn, state, totals, daily, clients, rounds, sample, report)
                    if os.getenv("VAULTBI_TEST_FAIRNESS") in ("1", "deep"):
                        await _fairness_checks(turn, state, totals, clients)
                await asyncio.sleep(2)
            if os.getenv("VAULTBI_TEST_RETENTION") == "1":
                await _skew_and_retention(turn, totals, state)
        if os.getenv("VAULTBI_TEST_PACED") == "1":
            await _paced_chat(turn, state, totals, daily, clients)
        if os.getenv("VAULTBI_TEST_SOAK") in ("1", "extended", "pilot"):
            await _sustained_chat(clients, totals, daily)

        previous_timeouts = app.state.metrics.snapshot()["stream"]["counts"]["timeout"]
        simulate_timeout = True
        failures = await asyncio.gather(*(turn(k) for k in names))
        assert all(f["data-safety-gate"]["data"]["code"] == "timeout"
                   and "data-visualization" not in f for f in failures)
        simulate_timeout = False
        stream = app.state.metrics.snapshot()["stream"]
        assert stream["counts"]["timeout"] == previous_timeouts + len(names)
        assert stream["recovery_age_s"] is None

        async def paused_batch(batch, thread_map=None):
            nonlocal target
            target = len(batch)
            release.clear()
            ready.clear()
            # Hold an actual provider turn even for roles with locally resolved daily charts.
            pending = [asyncio.create_task(turn(k, _METRIC_QUESTION, thread_map[k]) if thread_map else turn(k))
                       for k in batch]
            try:
                await asyncio.wait_for(ready.wait(), 4)
            except BaseException:
                release.set()
                await asyncio.gather(*pending, return_exceptions=True)
                raise
            return pending

        # A second turn must not run against the first one's unfinished context.
        existing = dict(zip(keys, threads))
        # Independent worker state and pool, sharing only the synthetic database.
        peer_app = create_app()
        peer_app.dependency_overrides[get_settings_dep] = lambda: settings
        peer_state = await stack.enter_async_context(peer_app.router.lifespan_context(peer_app))
        peer_state["planner_client"] = await stack.enter_async_context(httpx.AsyncClient(
            transport=httpx.MockTransport(_scripted_provider)))

        async def peer_worker(scope, receive, send):
            scope["state"] = peer_state.copy()
            await peer_app(scope, receive, send)

        peers = {k: await stack.enter_async_context(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=peer_worker), base_url="https://testserver", cookies=c.cookies))
            for k, c in clients.items()}
        pending = await paused_batch(names, existing)
        try:
            blocked_resets = await asyncio.gather(*(peers[k].post(f"/api/v1/chat/threads/{existing[k]}/reset-context")
                                                   for k in names))
            assert all(r.status_code == 409 for r in blocked_resets)
            overlaps = await asyncio.gather(*(peers[k].post("/api/v1/chat/stream", json={
                "thread_id": existing[k], "question": _METRIC_QUESTION,
            }) for k in names))
        finally:
            release.set()
            completed = await asyncio.gather(*pending)
        assert [r.status_code for r in overlaps] == [409] * len(names)
        assert not peer_state["planner_budget"].recent
        assert all(_reconciles(r, totals[k[0]]) for k, r in zip(names, completed))
        retries = await asyncio.gather(*(turn(k, _METRIC_QUESTION, existing[k]) for k in names))
        assert all(_reconciles(r, totals[k[0]]) for k, r in zip(names, retries))
        for k in names:
            history = (await clients[k].get(f"/api/v1/chat/threads/{existing[k]}")).json()
            assert [m["role"] for m in history["messages"]] == ["user", "assistant"] * 4

        cancelled = await paused_batch(names, existing)
        for task in cancelled:
            task.cancel()
        await asyncio.gather(*cancelled, return_exceptions=True)
        assert all(task.cancelled() for task in cancelled) and active == 0
        resets = await asyncio.gather(*(clients[k].post(f"/api/v1/chat/threads/{existing[k]}/reset-context")
                                        for k in names))
        assert all(r.status_code == 200 for r in resets)
        # Exercise the real dependency wiring with a mocked HTTP transport.
        from app.agent.llm_router import PlannerBudget
        budget = peer_state["planner_budget"] = PlannerBudget(replace(settings, planner_user_rpm=1))
        refusals = await asyncio.gather(*(peers[k].post("/api/v1/chat/stream", json={
            "question": _DENIED, "thread_id": existing[k],
        }) for k in names))
        audit_ids = set()
        for key, response in zip(names, refusals):
            events = _stream_events(response)
            _assert_refusal(events)
            assert events["finish"]["thread_id"] == existing[key]
            audit_ids.add(events["finish"]["audit_id"])
        assert len(audit_ids) == len(names) and not budget.recent
        for index, key in enumerate((keys[0], keys[0], keys[1])):
            response = await peers[key].post("/api/v1/chat/stream", json={"question": _METRIC_QUESTION})
            assert response.status_code == 200
            if index == 1:
                assert "rate_limited" in response.text and "data-visualization" not in response.text
            else:
                assert "data-visualization" in response.text
        assert len(budget.recent) == 2

        # The worker can still get a session after the client disconnects.
        late, = await paused_batch(keys[:1])
        with ExitStack() as held:
            for _ in range(pool.max_size):
                held.enter_context(connect_runtime(pool))
            release.set()
            async with asyncio.timeout(3):
                while not pool.get_stats()["requests_waiting"]:
                    await asyncio.sleep(0.01)
            late.cancel()
            await asyncio.gather(late, return_exceptions=True)
            assert late.cancelled()
        async with asyncio.timeout(3):
            while pool.get_stats()["pool_available"] != pool.max_size:
                await asyncio.sleep(0.01)

        # A full application queue fails immediately without borrowing a connection.
        from app.db.admission import CheckoutSlots
        limited = CheckoutSlots(1, max_waiting=1)
        await limited.acquire()
        waiter = asyncio.create_task(limited.acquire())
        await asyncio.sleep(0)
        with pytest.MonkeyPatch.context() as admission:
            admission.setitem(state, "checkout_slots", limited)
            rejected = await client.get("/api/v1/chat/models")
            assert rejected.status_code == 503 and rejected.headers["Retry-After"] == "1"
            with _capacity_probe(state) as (sample, report):
                with sample("A"), pytest.raises(_StreamFailure, match="^http_503$"):
                    await turn(keys[0])
                assert report("queue_rejection")["initial_queue_full"][0] == 1
            assert app.state.metrics.snapshot()["database_checkout"]["last_outcome"] == "rejected"
        limited.release()
        await asyncio.wait_for(waiter, 1)
        limited.release()
        assert (await client.get("/api/v1/chat/models")).status_code == 200

        # Exercise both pre-header and mid-stream pool deadlines.
        busy, = await paused_batch(keys[:1])
        with ExitStack() as held:
            sessions = [held.enter_context(connect_runtime(pool)) for _ in range(pool.max_size)]
            for conn in sessions:
                assert not conn.autocommit and conn.info.transaction_status.name == "IDLE"
                same_login, *context = conn.execute("""
                    SELECT current_user=session_user, current_setting('app.tenant_id', true),
                           current_setting('app.user_id', true), current_setting('app.user_role', true)
                """).fetchone()
                assert same_login and not any(context)
            release.set()
            with _capacity_probe(state) as (sample, report):
                with sample("A"), pytest.raises(_StreamFailure, match="^http_503$"):
                    await turn(keys[0])
                assert report("pool_deadline")["initial_pool_timeout"][0] == 1
            assert "database is busy" in (await busy)["error"]["errorText"]
        assert (await client.get("/api/v1/chat/models")).status_code == 200
        async with asyncio.timeout(3):
            while pool.get_stats()["pool_available"] != pool.max_size:
                await asyncio.sleep(0.01)
        await _verify_recovery(turn, state, totals, names)

        metrics_path = "/api/v1/admin/operations/metrics"
        before_poll = app.state.metrics.snapshot()
        assert before_poll["stream"]["recovery_age_s"] is not None
        for (tenant, role), caller in clients.items():
            response = await caller.get(metrics_path)
            if tenant == tenants[0] and role == "admin":
                assert response.status_code == 200
                assert response.headers["cache-control"] == "private, no-store"
                data = response.json()
                assert data["database_checkout"]["counts"]["timeout"] >= 2
                assert data["groq"]["counts"]["timeout"] >= len(names)
                assert data["pool"]["capacity"] == pool.max_size
                assert data["api"]["counts"]["failure"] >= 1
                assert not any(name in response.text for name in names.values())
                assert not any(str(t) in response.text for t in tenants)
            else:
                assert response.status_code in (401, 403)
                assert "latency_ms" not in response.text

        after_poll = app.state.metrics.snapshot()
        for key in ("api", "database_checkout"):
            assert after_poll[key]["counts"] == before_poll[key]["counts"]
        assert after_poll["diagnostics"]["total"] - before_poll["diagnostics"]["total"] == len(clients)
        assert after_poll["diagnostics_checkout"]["total"] > before_poll["diagnostics_checkout"]["total"]

        pending = await paused_batch(names)
        try:
            logouts = await asyncio.gather(*(c.post("/api/v1/auth/admin/logout" if role == "admin"
                                                   else "/api/v1/auth/logout")
                                             for (_, role), c in clients.items()))
            assert all(r.status_code == 200 for r in logouts)
        finally:
            release.set()
            revoked = await asyncio.gather(*pending)
        assert all(r["data-safety-gate"]["data"]["level"] == "THREAD_ACCESS"
                   and "data-visualization" not in r and "data-provenance" not in r for r in revoked)
        assert failed == 0, "Unexpected stress failures (see STRESS summaries)"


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
        if not live and case in ("reconcile_settled_volume", "follow_up_daily_chart"):
            data = events.get("data-visualization", {}).get("data", {})
            result["rows"] = len(data.get("rows", []))
            result["usd_minor"] = data.get("currency_totals", {}).get("USD", {}).get("gpv_minor")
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
                    denied_login = wrong_tenant.post(login_path, json={"identifier": neighbor_name, "password": _PASSWORD})
                    boundary_checks.append((role, "other_tenant_login", denied_login.status_code == 401))
                with _session(apps[other_tenant], role, neighbor_name) as neighbor:
                    boundary_checks.append((
                        role, "other_tenant_thread", neighbor.get(f"/api/v1/chat/threads/{thread_id}").status_code == 404,
                    ))

            calls = len(outbound)
            events, elapsed = _turn(client, _FOLLOW_UP, thread_id)
            record(role, "follow_up_daily_chart", _daily_chart_matches(events, expected_daily[tenant]), elapsed, events, required=True)
            if role == "executive_viewer":
                receipt = events["data-provenance"]["data"]
                assert receipt["provider"] == "local" and receipt["provider_latency_ms"] == 0
                assert receipt["can_export_csv"] is False and receipt["audit_id"]
                assert len(outbound) == calls
            elif not live:
                request = json.dumps(outbound[-1])
                boundary_checks.append((role, "follow_up_context_is_metadata", (
                    bool(first_result) and first_result not in request and str(expected[tenant]) not in request
                    and "ACTIVE_QUERY_ARTIFACT" in request
                )))
            calls = len(outbound)
            events, elapsed = _turn(client, _AMBIGUOUS)
            clarification = events["data-clarification"]["data"]
            choices = clarification["clarification_chips"]
            assert 2 <= len(choices) <= 4 and len(set(choices)) == len(choices)
            assert "data-visualization" not in events and "data-provenance" not in events
            assert events["finish"]["provider_latency_ms"] == 0
            if role == "executive_viewer":
                assert all("merchant tier" in option for option in choices)
            if role == "compliance_officer":
                assert any("Dispute" in option for option in choices)
            record(role, "local_clarify_ambiguous_metric", bool(clarification["question"]), elapsed, events, required=True)
            if not live:
                assert len(outbound) == calls
                recovered, _ = _turn(client, "Compare my results.")
                assert recovered["data-clarification"]["data"]["clarification_chips"] == choices
                assert "data-visualization" not in recovered and "data-provenance" not in recovered
                rejected, _ = _turn(client, "Summarize my results.")
                assert rejected["data-safety-gate"]["data"]["code"] == "invalid_plan"
                assert "data-visualization" not in rejected and "data-provenance" not in rejected
                unresolved, _ = _turn(client, "Which reporting date?")
                assert unresolved["data-clarification"]["data"]["clarification_chips"] == choices
                assert "kpi_date" not in unresolved["text-delta"]["delta"]
                assert "data-visualization" not in unresolved and "data-provenance" not in unresolved
                assert len(outbound) == calls + 3

            calls = len(outbound)
            events, elapsed = _turn(client, _DENIED)
            _assert_refusal(events)
            assert len(outbound) == calls
            with connect_direct() as db:
                rows = db.execute("""
                    SELECT a.audit_id, a.gate_decision, a.executed_sql, a.row_count, a.db_execution_ms,
                           a.block_reason, a.sql_hash_sha256, m.status, m.content_redacted
                    FROM fintech_core.bi_query_audit_log a
                    LEFT JOIN agent_core.chat_messages m ON m.audit_id=a.audit_id AND m.role='assistant'
                        AND m.tenant_id=a.tenant_id AND m.thread_id=%s
                    WHERE a.tenant_id=%s AND a.user_id=%s AND a.user_role=%s AND a.question_redacted=%s
                """, (events["finish"]["thread_id"], tenant, uid, role, _DENIED)).fetchall()
            reason = events["text-delta"]["delta"]
            assert rows == [(uuid.UUID(events["finish"]["audit_id"]), "blocked", "", 0, 0,
                             reason, hashlib.sha256(b"").hexdigest(), "blocked", reason)]
            record(role, "deny_mutation_request", True, elapsed, events, required=True)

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
            before_reset_followup = len(outbound)
            events, elapsed = _turn(client, _FOLLOW_UP, thread_id)
            assert len(outbound) == before_reset_followup
            assert events["finish"]["provider_latency_ms"] == 0
            assert "data-visualization" not in events and "data-provenance" not in events
            record(role, "clarify_after_reset", reset_ok and "data-clarification" in events, elapsed, events, required=True)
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
    assert sum(row["passed"] for row in report) >= (22 if live else 24)



def _reporting_cases(today):
    """Question, first and last inclusive date, currencies, daily grain, prior period length."""
    day = timedelta(days=1)
    for phrase, days, offset, daily in [
        ("today", 1, 0, False), ("yesterday", 1, 1, False),
        ("last 2 days", 2, 0, True), ("past 3 days excluding today", 3, 1, False),
        ("previous 5 days through yesterday", 5, 1, True),
        ("last 7 calendar days including today", 7, 0, False),
        ("past 14 days", 14, 0, True), ("last 28 days excluding today", 28, 1, True),
        ("last 30 days", 30, 0, True), ("last 90 days", 90, 0, False),
        ("last 1 day excluding today", 1, 1, True), ("past 10d", 10, 0, False),
        ("including today over the last 9 days", 9, 0, True),
        ("excluding today for the previous 12 calendar days", 12, 1, False),
    ]:
        grain = "daily " if daily else ""
        yield (f"Show {grain}settled USD volume {phrase}", today - (days + offset - 1)*day,
               today - offset*day, ("USD",), daily, 0)
    for unit, start in [
        ("week", today - today.weekday()*day), ("month", today.replace(day=1)),
        ("quarter", today.replace(month=1+3*((today.month-1)//3), day=1)),
        ("year", today.replace(month=1, day=1)),
    ]:
        end = start - day
        previous = {"week": start - 7*day, "month": end.replace(day=1),
                    "quarter": end.replace(month=1+3*((end.month-1)//3), day=1),
                    "year": end.replace(month=1, day=1)}[unit]
        yield (f"Settled USD GPV this {unit}", start, today, ("USD",), False, 0)
        yield (f"Daily settled USD volume last calendar {unit}", previous, end, ("USD",), True, 0)
    for start, end in [(today, today), (today-8*day, today-2*day),
                       (today-30*day, today-28*day), (today+day, today+4*day)]:
        yield (f"Settled USD volume between {start} and {end}", start, end, ("USD",), False, 0)
    for codes, days in [(("USD", "EUR"), 7), (("GBP", "JPY"), 30),
                        (("EUR", "GBP", "USD"), 14), (("USD", "JPY"), 1)]:
        yield (f"Daily settled {' and '.join(codes)} volume last {days} days", today-(days-1)*day,
               today, codes, True, 0)
    for days in (1, 5, 15, 21):
        yield (f"Compare settled USD volume last {days} days against the prior period",
               today-(days-1)*day, today, ("USD",), False, days)


def _check_report(events, reference, start, end, codes, daily, prior):
    assert events["data-safety-gate"]["data"]["passed"]
    data = events["data-visualization"]["data"]
    rows = data["rows"]
    expected = {}
    for (date, currency), value in reference.items():
        if currency in codes and start <= date <= end:
            key = (date.isoformat() if daily else None, currency)
            expected[key] = expected.get(key, 0) + value
    assert [(r.get("effective_date"), r["currency"], int(r["gpv_minor"])) for r in rows] == [
        (*key, expected[key]) for key in sorted(expected)
    ]
    assert events["data-provenance"]["data"]["row_count"] == len(expected)
    assert set(data["currency_totals"]) == {key[1] for key in expected}
    for code, totals in data["currency_totals"].items():
        amount = sum(v for (_, c), v in expected.items() if c == code)
        assert int(totals["gpv_minor"]) == amount
        digits = 0 if code == "JPY" else 2
        assert totals["gpv_major"] == f"{Decimal(amount).scaleb(-digits):,.{digits}f}"
    if daily and rows:
        spec = data["vega_lite_spec"]
        points = spec["data"]["values"]
        assert len(points) == len(rows)
        for row, point in zip(rows, points, strict=True):
            assert (point["effective_date"], point["currency"]) == (row["effective_date"], row["currency"])
            scale = 1 if row["currency"] == "JPY" else 100
            assert Decimal(str(point["gpv_minor"])) * scale == Decimal(row["gpv_minor"])
    if prior:
        previous = sum(v for (d, c), v in reference.items() if c == "USD" and start-timedelta(days=prior) <= d < start)
        row, = rows
        assert Decimal(row["previous_gpv_minor"]) == previous
        growth = Decimal(100*(expected[None, "USD"]-previous))/previous
        assert Decimal(row["growth_pct"]) == growth.quantize(Decimal(".01"), rounding=ROUND_HALF_UP)


_FOLLOW_UPS = [
    ("What about yesterday?", 1, 1, "USD", False),
    ("How about today?", 1, 0, "USD", False),
    ("Use the same metric and currency for the past 4 days", 4, 0, "USD", False),
    ("Plot it by day for the past 6 days", 6, 0, "USD", True),
    ("Show that as a line chart for the last 10 days", 10, 0, "USD", True),
    ("What about daily totals for the previous 8 days excluding today?", 8, 1, "USD", True),
    ("Break it down by day for the last 7 days", 7, 0, "USD", True),
    ("How about the same metric in EUR for the last 2 days?", 2, 0, "EUR", False),
    ("Show the same metric in GBP per day last 3 days", 3, 0, "GBP", True),
    ("What about JPY last 30 days?", 30, 0, "JPY", False),
    ("Show daily totals through yesterday for the past 5 days", 5, 1, "USD", True),
    ("What about the last 24 days through yesterday?", 24, 1, "USD", False),
]

_CLARIFICATIONS = [
    "What about yesterday?", "Use the same currency last month", "Plot it daily last week",
    "Show me the top group", "Rank the worst performing segments", "Find the best cohort",
    "Show daily settled volume last 2 days", "Top 5 merchant tiers by settled volume today",
    "Top 2 merchant tiers by settled GBP and USD volume last week",
    "Show settled USD volume from 2026-04-31 to 2026-05-03",
    "Show settled USD volume between 2026-01-02 and 2026-01-01",
    "Show settled USD volume for this fiscal quarter",
    "Show daily settled USD volume last 501 calendar days",
    "Show daily settled USD and GBP volume last 251 days",
    "Show settled USD volume through yesterday for the past 7 days including today",
]

# Explicit expectations independent of the runtime capability registry.
_REPORT_ACCESS = {
    "gpv-by-currency-30d": ("finance_analyst", "compliance_officer"),
    "auth-approval-rate-by-brand": ("finance_analyst", "compliance_officer"),
    "settlement-net-payout-summary": ("finance_analyst",),
    "vamp-dispute-ce3-exposure": ("compliance_officer",),
    "aml-high-risk-alerts": ("compliance_officer",),
    "exec-daily-kpis-rollup": ("executive_viewer",),
    "daily-gpv-approval-trend-30d": ("finance_analyst", "compliance_officer"),
    "decline-reasons-and-3ds": ("finance_analyst", "compliance_officer"),
    "ledger-balance-by-account-type": ("finance_analyst",),
    "cross-border-ip-bin-mismatch": ("compliance_officer",),
}


@pytest.mark.db
@pytest.mark.runtime
@pytest.mark.parametrize("role", VALID_ROLES)
def test_extended_offline_matrix(role, caplog):
    """Exercise the HTTP stream with synthetic data even if the live pilot is enabled."""
    from app.api.auth_routes import get_settings_dep
    from app.api.chat_routes import get_llm_router
    from app.main import create_app

    caplog.set_level("INFO", logger="app.agent.pipeline")

    tenant = uuid.uuid4()
    name = f"matrix_{tenant.hex}"
    settings = replace(get_settings(), default_tenant_id=tenant, cookie_secure=False, app_env="test",
                       llm_mode="synthetic_pilot", llm_synthetic_tenants=frozenset({tenant}),
                       groq_api_key="offline", max_query_rows=500, max_explain_cost=1_000_000, max_plan_rows=1_000_000)
    examples = {e.title: e for e in GOLDEN_EXAMPLES if e.slug in _REPORT_ACCESS}
    assert len(examples) == len(_REPORT_ACCESS)
    # The ordinary GPV title routes to role-specific summaries. Explicitly request
    # transaction counts separately to exercise the underlying view permission.
    gpv = next(e for e in examples.values() if e.slug == "gpv-by-currency-30d")
    examples[gpv.title + " with transaction counts"] = examples.pop(gpv.title)

    def provider(request):
        question = json.loads(request.content)["messages"][-1]["content"].rsplit("CURRENT_QUESTION:", 1)[-1].strip()
        example = examples.get(question)
        # A placeholder cannot satisfy a financial assertion. The app must resolve
        # dates, currency and context itself. For role tests propose actual catalog SQL.
        response = _scripted_provider(request).json()
        message = response["choices"][0]["message"]
        plan = json.loads(message["content"])
        plan.update(status="sql", sql=example.sql_template if example else "SELECT 1",
                    target_view=example.target_view if example else "",
                    clarification_question="", clarification_chips=[])
        message["content"] = json.dumps(plan)
        return httpx.Response(200, json=response)

    app = create_app()
    planner = FreeCloudLlmRouter(settings, transport=httpx.MockTransport(provider))
    app.dependency_overrides[get_settings_dep] = lambda: settings
    app.dependency_overrides[get_llm_router] = lambda: planner
    with connect_direct() as db:
        apply_migrations(db)
        run_reference_ingestion(db, offline=True)
        today = db.execute("SELECT CURRENT_DATE").fetchone()[0]
        seed_rich_bi_timeseries(db, tenant_id=tenant, as_of_date=today)
        upsert_verified_user(db, username=name, email=f"{name}@example.com", password=_PASSWORD,
                             role=role, tenant_id=tenant)
        # The seed only has qualifying executive cohorts in USD.
        reference = {(d, c): int(n) for d, c, n in db.execute("""
            SELECT effective_date, currency, SUM(gross_amount_minor) FROM fintech_core.transactions
            WHERE tenant_id=%s AND status='settled' AND txn_type IN ('capture','sale')
            GROUP BY effective_date, currency""", (tenant,)).fetchall()
            if role != "executive_viewer" or c == "USD"}
    assert len([d for d, c in reference if c == "USD"]) == 30

    failures = []
    checked = 0

    @contextmanager
    def scenario(label):
        nonlocal checked
        checked += 1
        try:
            yield
        except (AssertionError, KeyError, TypeError, ValueError) as exc:
            failures.append(f"{label} | {type(exc).__name__} {str(exc)[:160]}")

    with _session(app, role, name) as client:
        for question, *args in _reporting_cases(today):
            with scenario(question):
                events, _ = _turn(client, question)
                _check_report(events, reference, *args)

        for question, days, offset, code, daily in _FOLLOW_UPS:
            with scenario("follow-up " + question):
                initial, _ = _turn(client, _METRIC_QUESTION)
                tid = initial["finish"]["thread_id"]
                events, _ = _turn(client, question, tid)
                end = today - timedelta(days=offset)
                _check_report(events, reference, end-timedelta(days=days-1), end, (code,), daily, 0)

        for question in _CLARIFICATIONS:
            with scenario("fresh " + question):
                events, _ = _turn(client, question)
                assert "data-visualization" not in events and "data-provenance" not in events
                clarification = events["data-clarification"]["data"]
                assert clarification["question"] and len(set(clarification["clarification_chips"])) >= 2

        with scenario("role-specific GPV by currency"):
            events, _ = _turn(client, gpv.title)
            source = "Executive KPI Cohorts" if role == "executive_viewer" else "Transactions & Settlements"
            assert events["data-provenance"]["data"]["source_views"] == [source]
            _check_report(events, reference, today-timedelta(days=29), today, ("USD", "GBP", "EUR", "JPY"), False, 0)

        for question, example in examples.items():
            with scenario(example.slug):
                events, _ = _turn(client, question)
                allowed = role == "admin" or role in _REPORT_ACCESS[example.slug]
                gate = events["data-safety-gate"]["data"]
                assert gate["passed"] is allowed, gate
                if allowed:
                    receipt = events["data-provenance"]["data"]
                    assert receipt["can_export_csv"] == (role != "executive_viewer")
                    data = events["data-visualization"]["data"]
                    assert data["columns"]
                    if example.slug == "exec-daily-kpis-rollup":
                        assert data["rows"] and all(int(r["distinct_merchants"]) >= 5 for r in data["rows"])
                    elif example.slug == "ledger-balance-by-account-type":
                        assert data["currency_totals"]
                        assert all(int(v["net_balance_minor"]) == 0 for v in data["currency_totals"].values())
                    elif example.slug == "settlement-net-payout-summary":
                        assert data["rows"]
                        for row in data["rows"]:
                            deductions = sum(int(row[k]) for k in (
                                "fees_minor", "refunds_minor", "chargebacks_minor", "reserve_hold_minor"))
                            assert int(row["net_payout_minor"]) == int(row["gross_minor"]) - deductions
                    elif example.slug == "auth-approval-rate-by-brand":
                        assert data["rows"]
                        for row in data["rows"]:
                            rate = 100 * Decimal(row["approved_auths"]) / Decimal(row["total_auths"])
                            assert Decimal(row["approval_rate_pct"]) == rate.quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
                    elif example.slug == "aml-high-risk-alerts":
                        assert any(int(r["aml_alert_count"]) > 0 for r in data["rows"])
                else:
                    assert gate["level"] == "L1_AST" and "data-visualization" not in events
                    assert "data-provenance" not in events
    assert checked == 72
    assert not failures, "\n".join(failures)
    audits = [r.getMessage() for r in caplog.records if r.name == "app.agent.pipeline"
              and r.getMessage().startswith("Planner SQL replaced")]
    assert any("raw_ast_allowed=False" in msg and "final=sql" in msg for msg in audits)
    assert all("SELECT" not in msg and name not in msg for msg in audits)


@pytest.mark.asyncio
async def test_cancellation_drains_database_worker():
    import asyncio
    import threading
    from app.agent.pipeline import _db_call

    entered, release, finished = threading.Event(), threading.Event(), threading.Event()

    def operation():
        entered.set()
        release.wait(3)
        finished.set()

    task = asyncio.create_task(_db_call(operation))
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        task.cancel()
        await asyncio.sleep(0.01)
        assert not task.done()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert finished.is_set()
