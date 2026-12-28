"""Privacy-preserving operational events. No request or exception text is serialized."""

import asyncio
import json
import logging
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from enum import StrEnum

from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.metrics import Metrics, Outcome, Service, current, http_service


class Event(StrEnum):
    REQUEST = "http.request"
    LOCKED = "auth.challenge_locked"
    INVITE = "auth.invitation_prepared"
    DELIVERY = "email.delivery_failed"
    UNCONFIRMED = "email.delivery_unconfirmed"
    PASSWORD = "auth.password_notice_failed"
    STREAM = "chat.stream_failed"
    BUSY = "database.pool_timeout"
    QUEUE_FULL = "database.queue_full"
    DATABASE = "database.error"
    POOL = "database.pool_warning"


_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)
_log = logging.getLogger("vaultbi.operations")
_log.setLevel(logging.INFO)
_log.propagate = False
if not _log.handlers:
    _log.addHandler(logging.StreamHandler())


def _emit(event: Event, level: int, **fields: object) -> None:
    # Only call with internally constructed fields. Never attach exc_info or log arguments.
    record = {
        "time": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "level": logging.getLevelName(level),
        "event": event.value,
        "request_id": _request_id.get(),
        **fields,
    }
    payload = json.dumps(record, separators=(",", ":"), allow_nan=False)
    try:
        _log.log(level, payload)
    except Exception:
        # A failed operational sink must not interrupt requests or mask their errors.
        # Avoid retrying via the same logger or exposing the handler exception.
        return


def notice(event: Event) -> None:
    _emit(event, logging.INFO if event == Event.INVITE else logging.WARNING)


@contextmanager
def private_logging():
    """Suppress duplicate logs containing raw URLs or driver diagnostics while serving."""
    def suppress_raw(record: logging.LogRecord) -> bool:
        if record.name == "psycopg.pool" and record.levelno >= logging.WARNING:
            notice(Event.POOL)
        return False

    sources = [logging.getLogger(name) for name in (
        "uvicorn.access", "httpx", "httpx2", "psycopg.pool",
    )]
    for source in sources:
        source.addFilter(suppress_raw)
    try:
        yield
    finally:
        for source in sources:
            source.removeFilter(suppress_raw)


def _category(scope: Scope, service: Service) -> str:
    # Only inspect the registered template. A 404 can contain arbitrary path data.
    path = getattr(scope.get("route"), "path", "")
    if service == Service.HEALTH:
        return "health"
    for prefix, category in (
        ("/api/v1/auth/admin/", "admin_auth"),
        ("/api/v1/auth/", "authentication"),
        ("/api/v1/admin/", "administration"),
        ("/api/v1/chat/", "chat"),
        ("/api/v1/bi/", "analytics"),
    ):
        if path.startswith(prefix):
            return category
    return "other"


_OUTCOMES = {
    "completed": Outcome.SUCCESS, "client_error": Outcome.REJECTED,
    "denied": Outcome.REJECTED, "rate_limited": Outcome.RATE_LIMITED,
    "cancelled": Outcome.CANCELLED,
}


class RequestLog:
    """Log once after the response, including streamed responses, without buffering."""

    def __init__(self, app: ASGIApp, metrics: Metrics | None = None):
        self.metrics = metrics
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = uuid.uuid4().hex
        token = _request_id.set(request_id)
        context = current.set(self.metrics)
        started = time.perf_counter()
        status = None
        outcome = "incomplete"
        is_stream = ended = False

        async def forward(message: Message) -> None:
            nonlocal status, is_stream, ended
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                is_stream = headers.get("content-type", "").split(";")[0].strip().lower() == "text/event-stream"
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                ended = True

        try:
            await self.app(scope, receive, forward)
            if status is not None:
                if is_stream and not ended:
                    outcome = "incomplete"
                elif status >= 500:
                    outcome = "server_error"
                elif status == 429:
                    outcome = "rate_limited"
                elif status in (401, 403):
                    outcome = "denied"
                elif status >= 400:
                    outcome = "client_error"
                else:
                    outcome = "completed"
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        except Exception:
            outcome = "unexpected_error"
            if status is not None:
                # Headers are committed. Abort the stream without disclosing the original error.
                raise RuntimeError("Response interrupted") from None
            response = JSONResponse({"detail": "Internal service error."}, status_code=500,
                                    headers={"Cache-Control": "no-store"})
            await response(scope, receive, forward)
        finally:
            try:
                method = scope.get("method")
                if method not in ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"):
                    method = "OTHER"
                level = logging.INFO
                if outcome in ("server_error", "unexpected_error", "incomplete"):
                    level = logging.ERROR
                elif outcome in ("denied", "rate_limited"):
                    level = logging.WARNING
                duration = (time.perf_counter() - started) * 1000
                service = http_service(scope)
                if self.metrics is not None:
                    transport = _OUTCOMES.get(outcome, Outcome.FAILURE)
                    self.metrics.record(service, transport, duration)
                    if is_stream:
                        # The generator marks semantic errors without parsing or storing SSE payloads.
                        stream = transport
                        if not ended and transport != Outcome.CANCELLED:
                            stream = Outcome.INTERRUPTED
                        elif transport == Outcome.SUCCESS:
                            stream = scope.get("vaultbi.stream_outcome", Outcome.SUCCESS)
                        self.metrics.record(Service.STREAM, stream, duration)
                _emit(Event.REQUEST, level, category=_category(scope, service), method=method,
                      status=status, outcome=outcome, duration_ms=round(duration, 2))
            finally:
                current.reset(context)
                _request_id.reset(token)
