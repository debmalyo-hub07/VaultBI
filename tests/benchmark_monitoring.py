"""Offline ASGI overhead benchmark. Run from the repo root with PYTHONPATH=backend."""

import asyncio
import logging
import os
from statistics import median
from time import perf_counter_ns

from starlette.responses import Response

from app.metrics import Metrics
from app.operations import RequestLog


async def discard(message):
    pass


async def endpoint(scope, receive, send):
    # Fresh headers on each invocation, without routing, I/O or database latency.
    await Response(status_code=204)(scope, receive, send)


async def batch(app, count):
    scope = {"type": "http", "method": "GET"}
    start = perf_counter_ns()
    for _ in range(count):
        await app(scope, None, discard)
    return (perf_counter_ns() - start) / count / 1000


async def benchmark():
    metrics = Metrics()
    apps = [endpoint, RequestLog(endpoint), RequestLog(endpoint, metrics)]
    samples = [[], [], []]
    logger = logging.getLogger("vaultbi.operations")
    original = logger.handlers
    with open(os.devnull, "w") as sink:
        logger.handlers = [logging.StreamHandler(sink)]
        try:
            for app in apps:
                await batch(app, 500)
            for turn in range(15):
                for offset in range(3):
                    index = (turn + offset) % 3
                    samples[index].append(await batch(apps[index], 2000))
        finally:
            logger.handlers = original
    assert metrics.snapshot()["api"]["total"] == 30500
    print("Median microseconds per request, 15 rotating batches of 2000")
    for label, values in zip(("bare", "logging", "logging + metrics"), samples):
        print(label, round(median(values), 3))
    print("Median paired metrics delta", round(median(b - a for a, b in zip(*samples[1:])), 3))


if __name__ == "__main__":
    asyncio.run(benchmark())
