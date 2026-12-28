"""FastAPI entrypoint for the Secure Fintech NL-to-BI Agent backend."""

from __future__ import annotations

import os
from contextlib import AsyncExitStack, asynccontextmanager

import httpx
import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from psycopg_pool import PoolTimeout, TooManyRequests

from app.agent.llm_router import PlannerBudget
from app.api.admin_studio_routes import router as admin_studio_router
from app.api.auth_routes import router as auth_router
from app.api.chat_routes import router as chat_router
from app.api.google_auth_routes import router as google_auth_router
from app.auth.service import AuthServiceError
from app.metrics import Metrics
from app.operations import Event, RequestLog, notice, private_logging
from app.config import CONSOLE_OTP_ENVIRONMENTS, get_settings
from app.db.admission import CheckoutSlots
from app.db.connection import ActorPermissionChanged, connect_runtime, runtime_pool, validate_runtime_url


@asynccontextmanager
async def _lifespan(app: FastAPI):
    # Each worker owns its clients. Lifespan state is scoped to its event loop.
    async with AsyncExitStack() as stack:
        stack.enter_context(private_logging())
        state = {}
        settings = app.state.settings
        url = os.getenv("DATABASE_URL_RUNTIME", "").strip()
        if settings.app_env not in CONSOLE_OTP_ENVIRONMENTS:
            validate_runtime_url(url, production=settings.app_env == "production")
        if url:
            state["runtime_pool"] = stack.enter_context(runtime_pool(url))
            state["checkout_slots"] = CheckoutSlots(state["runtime_pool"].max_size)
        state["planner_budget"] = PlannerBudget(settings)
        if settings.llm_mode == "synthetic_pilot" and settings.groq_api_key:
            state["planner_client"] = await stack.enter_async_context(httpx.AsyncClient())
        yield state


def create_app() -> FastAPI:
    settings = get_settings()
    hosted = settings.app_env not in CONSOLE_OTP_ENVIRONMENTS
    app = FastAPI(
        openapi_url=None if hosted else "/openapi.json",
        lifespan=_lifespan,
        title="Secure Fintech NL-to-BI Agent API",
        version="0.5.0",
        description="Phase 5 Multi-Portal Auth, Live Telemetry, Admin BI Copilot & Model Training Studio API.",
    )
    app.state.settings = settings
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID", "X-Export-SHA256", "Content-Disposition", "x-vercel-ai-ui-message-stream"],
    )
    app.state.metrics = Metrics()
    app.add_middleware(RequestLog, metrics=app.state.metrics)
    app.include_router(auth_router)
    app.include_router(google_auth_router)
    app.include_router(chat_router)
    app.include_router(admin_studio_router)

    @app.exception_handler(TooManyRequests)
    @app.exception_handler(PoolTimeout)
    async def runtime_busy(request: Request, error: PoolTimeout | TooManyRequests) -> JSONResponse:
        notice(Event.QUEUE_FULL if isinstance(error, TooManyRequests) else Event.BUSY)
        return JSONResponse(status_code=503, headers={"Retry-After": "1"},
                            content={"detail": "The database is busy. Please retry shortly."})

    @app.exception_handler(ActorPermissionChanged)
    def actor_access_changed(_request: Request, error: ActorPermissionChanged) -> JSONResponse:
        return JSONResponse(status_code=403, content={"detail": str(error)})

    @app.exception_handler(AuthServiceError)
    async def account_error(_request: Request, error: AuthServiceError) -> JSONResponse:
        return JSONResponse(status_code=error.status_code, content={"detail": error.detail})

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
        # Validation details can include raw passwords, role approval codes and query text.
        return JSONResponse(status_code=422, content={"detail": "Check the fields and try again."})

    @app.exception_handler(psycopg.Error)
    async def database_error(_request: Request, _error: psycopg.Error) -> JSONResponse:
        notice(Event.DATABASE)
        return JSONResponse(status_code=503, content={"detail": "Database service unavailable."})

    @app.get("/livez", tags=["health"])
    async def livez() -> JSONResponse:
        return JSONResponse({"status": "ok"}, headers={"Cache-Control": "no-store"})

    @app.get("/healthz", tags=["health"])
    @app.get("/readyz", tags=["health"])
    def readyz(request: Request) -> JSONResponse:
        pool = getattr(request.state, "runtime_pool", None)
        try:
            with connect_runtime(pool, timeout=2) as conn:
                conn.execute("SET LOCAL statement_timeout = '2s'")
                row = conn.execute(
                    """SELECT to_regclass('auth_core.admin_invitations') IS NOT NULL,
                       to_regclass('agent_core.studio_published_guidance') IS NOT NULL,
                       to_regclass('auth_core.admin_signins') IS NOT NULL
                       AND to_regclass('auth_core.admin_security_events') IS NOT NULL
                       AND to_regclass('auth_core.request_budgets') IS NOT NULL
                       AND EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='auth_core'
                                   AND table_name='refresh_sessions' AND column_name='device')
                       AND EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid=to_regclass('auth_core.users')
                                   AND tgname='cancel_pending_signins' AND tgenabled IN ('O','A')),
                       to_regclass('auth_core.membership_events') IS NOT NULL
                       AND EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='auth_core'
                                   AND table_name='users' AND column_name='membership_revision'),
                       to_regclass('auth_core.password_recovery') IS NOT NULL
                       AND to_regprocedure('auth_core.rotate_password(uuid,uuid,text,text,uuid,text)') IS NOT NULL
                       AND EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid=to_regclass('auth_core.users')
                                   AND tgname='cancel_recovery' AND tgenabled IN ('O','A')),
                       to_regclass('auth_core.workspace_invitations') IS NOT NULL
                       AND to_regprocedure('auth_core.match_workspace_invite(uuid,text,uuid)') IS NOT NULL,
                       to_regclass('auth_core.access_history') IS NOT NULL"""
                ).fetchone()
                ready = bool(row and all(row))
        except (RuntimeError, psycopg.Error, PoolTimeout):
            ready = False
        return JSONResponse(
            {"status": "ok" if ready else "unavailable"},
            status_code=200 if ready else 503,
            headers={"Cache-Control": "no-store"},
        )

    return app


app = create_app()
