"""Run a fixed synthetic Groq canary without opening a database connection."""

import argparse
import asyncio
import json
import uuid

from app.agent.health import check_provider
from app.agent.llm_router import FreeCloudLlmRouter
from app.config import get_settings


def main() -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", type=uuid.UUID, default=settings.default_tenant_id)
    tenant = parser.parse_args().tenant
    check = asyncio.run(check_provider(FreeCloudLlmRouter(settings), tenant))
    state = "not_configured" if check.failure_code == "not_configured" else "degraded" if check.failure_code else "verified"
    print(json.dumps({
        "state": state,
        "checked_at": check.checked_at.isoformat(),
        "latency_ms": check.latency_ms,
        "failure_code": check.failure_code,
        "model": settings.groq_sql_model,
    }))
    return 1 if check.failure_code else 0


if __name__ == "__main__":
    raise SystemExit(main())
