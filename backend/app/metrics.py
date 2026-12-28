"""Worker-local metrics. Only fixed labels and numeric observations are retained."""

import asyncio
import math
import time
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from enum import StrEnum
from threading import Lock

import httpx
from psycopg_pool import PoolTimeout, TooManyRequests


class Service(StrEnum):
    API = "api"
    STREAM = "stream"
    DIAGNOSTICS = "diagnostics"
    HEALTH = "health"
    DIAGNOSTICS_CHECKOUT = "diagnostics_checkout"
    CHECKOUT = "database_checkout"
    GROQ = "groq"
    BREVO = "brevo"
    GMAIL = "gmail"


def http_service(scope) -> Service:
    """Classify only registered routes, including denied calls. Never trust client labels."""
    path = getattr(scope.get("route"), "path", None)
    if path == "/api/v1/admin/operations/metrics":
        return Service.DIAGNOSTICS
    if path in ("/livez", "/readyz", "/healthz"):
        return Service.HEALTH
    return Service.API


class Outcome(StrEnum):
    SUCCESS = "success"
    REJECTED = "rejected"
    FAILURE = "failure"
    INTERRUPTED = "interrupted"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    RATE_LIMITED = "rate_limited"


WINDOW = 1024
INCIDENT_LIMIT = 16
INCIDENT_SECONDS = 300
FAILURES = (Outcome.FAILURE, Outcome.TIMEOUT, Outcome.INTERRUPTED)


class _Series:
    def __init__(self):
        self.latencies = deque(maxlen=WINDOW)
        self.counts = dict.fromkeys(Outcome, 0)
        self.last = None
        self.at = None
        self.incidents = deque(maxlen=INCIDENT_LIMIT)
        self.failure = None
        self.recovery = None

    def observe(self, outcome, duration_ms):
        now = time.monotonic()
        self.latencies.append(duration_ms)
        self.counts[outcome] += 1
        self.last, self.at = outcome, now
        if outcome in FAILURES or outcome in (Outcome.REJECTED, Outcome.RATE_LIMITED):
            event = (now, outcome, datetime.now(timezone.utc).isoformat(timespec="milliseconds"))
            self.incidents.append(event)
            if outcome in FAILURES:
                self.failure = event
                self.recovery = None
        elif outcome == Outcome.SUCCESS and self.failure is not None and self.recovery is None:
            self.recovery = now

    def copy(self):
        return (self.counts.copy(), tuple(self.latencies), self.last, self.at,
                tuple(self.incidents), self.failure, self.recovery)


def _summary(counts, observations, last, at, incidents, failure, recovery, now):
    def event(item):
        timestamp, outcome, utc = item
        return {"at": utc, "outcome": outcome, "age_s": round(now - timestamp, 2)}

    durations = sorted(observations)
    total = sum(counts.values())
    failures = sum(counts[key] for key in FAILURES)
    rejected = counts[Outcome.REJECTED] + counts[Outcome.RATE_LIMITED]
    return {
        "total": total,
        "counts": counts,
        "rates": {key: round(count / total, 6) if total else None for key, count in (
            ("success", counts[Outcome.SUCCESS]), ("failure", failures),
            ("rejected", rejected), ("cancelled", counts[Outcome.CANCELLED]),
        )},
        "samples": len(durations),
        "latency_ms": {
            f"p{p}": round(durations[math.ceil(len(durations) * p / 100) - 1], 3) if durations else None
            for p in (50, 95, 99)
        },
        "incidents": [event(i) for i in reversed(incidents) if now - i[0] <= INCIDENT_SECONDS],
        "last_failure": event(failure) if failure is not None else None,
        "recovery_age_s": round(now - recovery, 2) if recovery is not None else None,
        "last_outcome": last,
        "last_observation_age_s": round(now - at, 2) if at is not None else None,
    }


class Metrics:
    def __init__(self):
        self._lock = Lock()
        self._started = time.monotonic()
        self._series = {service: _Series() for service in Service}

    def record(self, service: Service, outcome: Outcome, duration_ms: float) -> None:
        if not isinstance(service, Service) or not isinstance(outcome, Outcome):
            raise ValueError("Unsupported metric label")
        if not math.isfinite(duration_ms) or duration_ms < 0:
            raise ValueError("Invalid duration")
        with self._lock:
            self._series[service].observe(outcome, duration_ms)

    def snapshot(self, pool=None, *, queued=0):
        with self._lock:
            now = time.monotonic()
            samples = {key: s.copy() for key, s in self._series.items()}
        # Sorting and driver queries must not hold up other writers.
        result = {"scope": "worker", "uptime_s": round(now - self._started, 2),
                  "window": WINDOW, "pool": None}
        for key, values in samples.items():
            result[key] = _summary(*values, now)
        # Compute from the same locked snapshot so concurrent readers always reconcile.
        result["http_total"] = sum(result[key]["total"] for key in (
            Service.API, Service.DIAGNOSTICS, Service.HEALTH,
        ))
        if pool is not None:
            # Pool instrumentation can be unavailable while the driver is restarting.
            try:
                stats = pool.get_stats()
                size, free = stats["pool_size"], stats["pool_available"]
                capacity, waiting = pool.max_size, stats["requests_waiting"]
                if (all(type(n) is int for n in (size, free, capacity, waiting))
                        and capacity > 0 and 0 <= free <= size <= capacity and waiting >= 0):
                    busy = size - free
                    result["pool"] = {
                        "capacity": capacity, "size": size, "available": free,
                        "unavailable": busy, "utilization": round(busy / capacity, 4),
                        "waiting": waiting + queued,
                    }
            except Exception:
                # Return the other series without leaking driver exception details.
                pass
        return result


current: ContextVar[Metrics | None] = ContextVar("worker_metrics", default=None)


class ProviderError(RuntimeError):
    """Carry only the HTTP status for classifying unsuccessful submissions."""

    def __init__(self, message: str, *, status: int | None = None):
        super().__init__(message)
        self.status = status


class Observation:
    outcome = Outcome.SUCCESS

    def http_status(self, code: int):
        if code == 429:
            self.outcome = Outcome.RATE_LIMITED
        elif 400 <= code < 500:
            self.outcome = Outcome.REJECTED
        elif not 200 <= code < 300:
            self.outcome = Outcome.FAILURE


@contextmanager
def measure(service: Service, *, deadline=None):
    """Observe an actual operation without changing its result or retry policy."""
    metrics = current.get()
    if metrics is None:
        yield None
        return
    start = time.perf_counter()
    outcome = Outcome.FAILURE
    result = Observation()
    try:
        yield result
        outcome = result.outcome
    except ProviderError as exc:
        if exc.status is not None:
            result.http_status(exc.status)
            outcome = result.outcome if result.outcome != Outcome.SUCCESS else Outcome.FAILURE
        raise
    except TooManyRequests:
        outcome = Outcome.REJECTED
        raise
    except (TimeoutError, httpx.TimeoutException, PoolTimeout):
        outcome = Outcome.TIMEOUT
        raise
    except asyncio.CancelledError:
        outcome = Outcome.TIMEOUT if deadline and deadline.expired() else Outcome.CANCELLED
        raise
    finally:
        metrics.record(service, outcome, (time.perf_counter() - start) * 1000)
