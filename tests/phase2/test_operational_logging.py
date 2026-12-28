"""Offline privacy checks for request logs, ASGI errors and diagnostic output."""
import asyncio
import io
import json
import logging
import uuid

import httpx
import psycopg
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.responses import StreamingResponse

from app.auth import test_otp as diagnostic
from app.main import create_app
from app.operations import Event, notice


@pytest.fixture
def records():
    logger = logging.getLogger("vaultbi.operations")
    previous = logger.handlers
    stream = io.StringIO()
    logger.handlers = [logging.StreamHandler(stream)]
    try:
        yield lambda: [json.loads(line) for line in stream.getvalue().splitlines()]
    finally:
        logger.handlers = previous


@pytest.fixture
def api():
    app = create_app()

    @app.post("/api/v1/auth/admin/probe/{status}")
    async def probe(status: int):
        if status == 500:
            raise ValueError("private-marker")
        if status == 503:
            raise psycopg.OperationalError("private-marker")
        raise HTTPException(status)

    @app.get("/api/v1/chat/probe/{value}")
    async def stream(value: str):
        async def generate():
            yield value
            await asyncio.sleep(0)
            notice(Event.STREAM)
            yield "done"
        return StreamingResponse(generate())

    return app


@pytest.mark.parametrize("status,outcome", [
    (401, "denied"), (403, "denied"), (429, "rate_limited"),
    (500, "unexpected_error"), (503, "server_error"),
])
def test_request_privacy(api, records, status, outcome):
    spoofed = uuid.uuid4().hex
    with TestClient(api) as client:
        response = client.post(
            f"/api/v1/auth/admin/probe/{status}?code=private-marker",
            json={"password": "private-marker", "otp": "987654", "email": "private-marker@example.test"},
            headers={"Authorization": "Bearer private-marker", "Cookie": "secret=private-marker",
                     "X-Request-ID": spoofed, "Origin": "http://localhost:3000"},
        )
    assert response.status_code == status
    assert "private-marker" not in response.text
    request_id = response.headers["x-request-id"]
    assert uuid.UUID(request_id).version == 4 and request_id != spoofed
    rows = records()
    assert all(row["request_id"] == request_id for row in rows)
    if status == 503:
        assert rows[0]["event"] == "database.error"
    if status == 500:
        assert response.headers["cache-control"] == "no-store"
    row = rows[-1]
    assert set(row) == {"request_id", "time", "event", "level", "category", "status",
                        "method", "duration_ms", "outcome"}
    assert row["category"] == "admin_auth" and row["status"] == status
    assert row["outcome"] == outcome and row["duration_ms"] >= 0
    assert "private-marker" not in str(rows) and spoofed not in str(rows)


def test_unknown_path_method_and_validation(api, records):
    with TestClient(api) as client:
        assert client.request("PRIVATE", "/private-marker").status_code == 404
        assert client.post("/api/v1/auth/admin/probe/private-marker").status_code == 422
    rows = records()
    assert rows[0]["category"] == "other" and rows[0]["method"] == "OTHER"
    assert "private-marker" not in str(rows)


@pytest.mark.asyncio
async def test_concurrent_stream_scope_isolation(api, records):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api), base_url="http://test") as client:
        responses = await asyncio.gather(*(client.get(f"/api/v1/chat/probe/private-marker{i}") for i in range(25)))
    notice(Event.INVITE)
    rows = records()
    assert rows[-1]["request_id"] is None
    assert "private-marker" not in str(rows)
    assert len({response.headers["x-request-id"] for response in responses}) == 25
    for i, response in enumerate(responses):
        assert response.text == f"private-marker{i}done"
        events = [r for r in rows if r["request_id"] == response.headers["x-request-id"]]
        assert [r["event"] for r in events] == ["chat.stream_failed", "http.request"]
        assert events[-1]["category"] == "chat"


def test_access_filters_restore_on_shutdown(api, records, caplog):
    loggers = [logging.getLogger(name) for name in ("uvicorn.access", "httpx", "httpx2", "psycopg.pool")]
    previous = [list(logger.filters) for logger in loggers]
    with TestClient(api):
        for logger in loggers:
            logger.warning("private-marker")
    assert "private-marker" not in caplog.text + str(records())
    assert any(row["event"] == "database.pool_warning" for row in records())
    assert previous == [logger.filters for logger in loggers]


@pytest.mark.parametrize("error", [None, diagnostic.EmailDeliveryError("private-marker"), httpx.ReadTimeout("private-marker")])
def test_diagnostic_does_not_print_address_or_receipt(monkeypatch, capsys, error):
    class Sender:
        def send_otp(self, **kwargs):
            if error:
                raise error
            return "private-marker"

    monkeypatch.setattr(diagnostic, "get_email_otp_sender", lambda settings: Sender())
    assert diagnostic.main(["--to", "private-marker@example.test"]) == int(error is not None)
    output = capsys.readouterr()
    assert "private-marker" not in output.out + output.err


@pytest.mark.asyncio
async def test_stream_error_after_headers_does_not_send_a_second_response(records):
    import traceback

    from app.operations import RequestLog

    sent = []

    async def send(message):
        sent.append(message)

    async def broken(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        raise RuntimeError("private-marker")

    with pytest.raises(RuntimeError, match="Response interrupted") as error:
        await RequestLog(broken)({"type": "http", "method": "GET"}, None, send)
    assert len(sent) == 1
    assert "private-marker" not in "".join(traceback.format_exception(error.value)) + str(records())
    assert records()[0]["outcome"] == "unexpected_error"


@pytest.mark.asyncio
async def test_cancellation_releases_correlation_context(records):
    from app.operations import RequestLog

    async def cancelled(scope, receive, send):
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await RequestLog(cancelled)({"type": "http", "method": "POST"}, None, None)
    notice(Event.BUSY)
    request, subsequent = records()
    assert request["outcome"] == "cancelled" and request["status"] is None
    assert request["request_id"] and subsequent["request_id"] is None


def test_cors_exposes_generated_id_and_credentials_stay_out_of_logs(api, records):
    from app.auth.email_otp import ConsoleEmailOtpSender

    with TestClient(api) as client:
        response = client.get("/livez", headers={"origin": "http://localhost:3000"})
    assert "x-request-id" in response.headers["access-control-expose-headers"].lower()
    ConsoleEmailOtpSender().send_admin_invitation(
        to_email="private-marker@example.test", link="https://example.test/#private-marker")
    request, invite = records()
    assert request["category"] == "health" and request["outcome"] == "completed"
    assert invite["event"] == "auth.invitation_prepared"
    assert "private-marker" not in str(records()) and "example.test" not in str(records())


def test_window_and_percentiles():
    from app.metrics import Metrics, Outcome, Service, WINDOW

    metrics = Metrics()
    empty = metrics.snapshot()
    assert empty["pool"] is None and empty["api"]["rates"]["success"] is None
    assert empty["groq"]["latency_ms"]["p99"] is None
    for n in range(1, 101):
        metrics.record(Service.API, Outcome.SUCCESS, n)
    assert metrics.snapshot()["api"]["latency_ms"] == {"p50": 50, "p95": 95, "p99": 99}
    for _ in range(WINDOW):
        metrics.record(Service.API, Outcome.REJECTED, 3.125)
    api = metrics.snapshot()["api"]
    assert api["samples"] == WINDOW and api["total"] == WINDOW + 100
    assert api["latency_ms"]["p99"] == 3.125
    assert api["counts"]["success"] == 100
    assert api["rates"]["rejected"] == pytest.approx(WINDOW / (WINDOW + 100))
    with pytest.raises(ValueError):
        metrics.record("private-marker", Outcome.SUCCESS, 1)
    with pytest.raises(ValueError):
        metrics.record(Service.API, Outcome.SUCCESS, float("nan"))


def test_concurrent_metrics_writers():
    from concurrent.futures import ThreadPoolExecutor
    from app.metrics import Metrics, Outcome, Service, WINDOW

    metrics = Metrics()

    def write_batch(_):
        for _ in range(500):
            metrics.record(Service.CHECKOUT, Outcome.SUCCESS, 10)
        row = metrics.snapshot()["database_checkout"]
        assert row["samples"] == min(row["total"], WINDOW)

    with ThreadPoolExecutor(8) as workers:
        list(workers.map(write_batch, range(32)))
    assert metrics.snapshot()["database_checkout"]["total"] == 16000


def test_request_metrics_are_per_app_and_private(api, records):
    with TestClient(api) as client:
        for status in (401, 429, 500):
            client.post(f"/api/v1/auth/admin/probe/{status}?secret=private-marker")
        client.get("/livez")
    snapshot = api.state.metrics.snapshot()
    assert snapshot["api"]["rates"] == {"success": 0.25, "failure": 0.25, "rejected": 0.5, "cancelled": 0}
    assert snapshot["api"]["counts"]["rate_limited"] == 1
    assert create_app().state.metrics.snapshot()["api"]["total"] == 0
    assert "private-marker" not in str(snapshot)
    assert all(row["request_id"] not in str(snapshot) for row in records())


def test_mock_mail_outcomes(monkeypatch):
    from app.auth.email_otp import BrevoRestOtpSender, GmailRestOtpSender, EmailDeliveryError
    from app.metrics import Metrics, current

    metrics = Metrics()
    sender = BrevoRestOtpSender("private-marker", "sender@example.test")
    gmail = GmailRestOtpSender("sender@example.test", "client", "secret", "refresh")
    token = current.set(metrics)
    try:
        def send(sender):
            sender.send_security_alert(to_email="recipient@example.test")

        def post(self, url, **kwargs):
            if "oauth2" in url:
                return httpx.Response(200, json={"access_token": "private-marker"})
            return httpx.Response(202, json={"id": "private-marker"})

        monkeypatch.setattr(httpx.Client, "post", post)
        send(sender)
        send(gmail)
        monkeypatch.setattr(httpx.Client, "post", lambda *a, **kw: httpx.Response(500))
        with pytest.raises(EmailDeliveryError):
            send(sender)
        for code in (403, 429):
            monkeypatch.setattr(httpx.Client, "post", lambda *a, **kw: httpx.Response(code))
            for provider in (sender, gmail):
                with pytest.raises(EmailDeliveryError) as failure:
                    send(provider)
                assert failure.value.status == code

        def timeout(*a, **kw):
            raise httpx.ReadTimeout("private-marker")
        monkeypatch.setattr(httpx.Client, "post", timeout)
        with pytest.raises(httpx.ReadTimeout):
            send(gmail)
    finally:
        current.reset(token)
    data = metrics.snapshot()
    for provider in ("gmail", "brevo"):
        assert data[provider]["counts"]["rate_limited"] == data[provider]["counts"]["rejected"] == 1
    assert data["brevo"]["counts"]["success"] == data["brevo"]["counts"]["failure"] == 1
    assert data["gmail"]["counts"]["success"] == data["gmail"]["counts"]["timeout"] == 1
    assert "private-marker" not in str(data) and "example.test" not in str(data)


@pytest.mark.asyncio
async def test_provider_status_and_unchanged_errors():
    from dataclasses import replace
    from app.agent.llm_router import FreeCloudLlmRouter, LlmRouterError
    from app.config import get_settings
    from app.metrics import Metrics, current

    tenant = uuid.uuid4()
    cfg = replace(get_settings(), llm_mode="synthetic_pilot", groq_api_key="offline",
                  llm_synthetic_tenants=frozenset([tenant]))
    metrics = Metrics()
    token = current.set(metrics)
    try:
        for status, code in [(429, "rate_limited"), (403, "credentials"), (503, "unavailable")]:
            async def provider(request):
                return httpx.Response(status)
            router = FreeCloudLlmRouter(cfg, transport=httpx.MockTransport(provider))
            with pytest.raises(LlmRouterError) as caught:
                await router.generate_sql_plan(tenant_id=tenant, static_system_prompt="BI",
                    conversation_history=[], dynamic_tail_prompt="", user_question="private-marker")
            assert caught.value.code == code
    finally:
        current.reset(token)
    row = metrics.snapshot()["groq"]
    assert row["total"] == 3 and row["counts"]["rate_limited"] == 1
    assert row["counts"]["failure"] == row["counts"]["rejected"] == 1
    assert row["latency_ms"]["p99"] >= 0 and "private-marker" not in str(row)


@pytest.mark.parametrize("stats", [None, {}, {"pool_size": 2, "pool_available": 3, "requests_waiting": 0}])
def test_pool_observation_failure_preserves_other_metrics(stats):
    from app.metrics import Metrics, Outcome, Service

    class Pool:
        max_size = 5

        def get_stats(self):
            if stats is None:
                raise RuntimeError("private-marker")
            return stats

    metrics = Metrics()
    metrics.record(Service.GROQ, Outcome.TIMEOUT, 100)
    snapshot = metrics.snapshot(Pool())
    assert snapshot["pool"] is None
    assert snapshot["groq"]["counts"]["timeout"] == 1
    assert "private-marker" not in json.dumps(snapshot)


def test_broken_log_sink_does_not_interrupt_requests(api, monkeypatch):
    def broken(record):
        raise OSError("private-marker")

    with TestClient(api) as client:
        monkeypatch.setattr(logging.getLogger("vaultbi.operations"), "handle", broken)
        for status in (403, 500, 503):
            response = client.post(f"/api/v1/auth/admin/probe/{status}")
            assert response.status_code == status
            assert "private-marker" not in response.text
            assert response.headers["x-request-id"]
