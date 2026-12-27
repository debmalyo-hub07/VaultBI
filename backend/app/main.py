"""FastAPI entrypoint for the Secure Fintech NL-to-BI Agent backend."""

from __future__ import annotations

import asyncio
import os
from contextlib import AsyncExitStack, asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from psycopg_pool import PoolTimeout

from app.agent.llm_router import PlannerBudget
from app.api.admin_studio_routes import router as admin_studio_router
from app.api.auth_routes import router as auth_router
from app.api.chat_routes import router as chat_router
from app.api.google_auth_routes import router as google_auth_router
from app.auth.service import AuthServiceError
from app.config import get_settings
from app.db.connection import ActorPermissionChanged, connect_runtime, runtime_pool


@asynccontextmanager
async def _lifespan(app: FastAPI):
    # Each worker owns its clients. Lifespan state is scoped to its event loop.
    async with AsyncExitStack() as stack:
        state = {}
        if url := os.getenv("DATABASE_URL_RUNTIME", "").strip():
            state["runtime_pool"] = stack.enter_context(runtime_pool(url))
            state["checkout_slots"] = asyncio.Semaphore(state["runtime_pool"].max_size)
        settings = get_settings()
        state["planner_budget"] = PlannerBudget(settings)
        if settings.llm_mode == "synthetic_pilot" and settings.groq_api_key:
            state["planner_client"] = await stack.enter_async_context(httpx.AsyncClient())
        yield state


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        lifespan=_lifespan,
        title="Secure Fintech NL-to-BI Agent API",
        version="0.5.0",
        description="Phase 5 Multi-Portal Auth, Live Telemetry, Admin BI Copilot & Model Training Studio API.",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Export-SHA256", "Content-Disposition", "x-vercel-ai-ui-message-stream"],
    )
    app.include_router(auth_router)
    app.include_router(google_auth_router)
    app.include_router(chat_router)
    app.include_router(admin_studio_router)

    @app.exception_handler(PoolTimeout)
    async def runtime_busy(request: Request, error: PoolTimeout) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": "The database is busy. Please retry shortly."})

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

    @app.get("/healthz", tags=["health"])
    def healthz() -> dict[str, str]:
        with connect_runtime() as conn:
            row = conn.execute(
                """SELECT current_setting('server_version'), to_regclass('auth_core.admin_invitations') IS NOT NULL,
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
        if row is None or not row[1]:
            raise HTTPException(status_code=503, detail="Account access migration 008 is required.")
        if not row[2]:
            raise HTTPException(status_code=503, detail="Model Studio migration 009 is required.")
        if not row[3]:
            raise HTTPException(status_code=503, detail="Account security migration 013 is required.")
        if not row[4]:
            raise HTTPException(status_code=503, detail="Workspace membership migration 014 is required.")
        if not row[5]:
            raise HTTPException(status_code=503, detail="Password recovery migration 015 is required.")
        if not row[6]:
            raise HTTPException(status_code=503, detail="Workspace invitations migration 016 is required.")
        if not row[7]:
            raise HTTPException(status_code=503, detail="Access history migration 017 is required.")
        return {"status": "ok", "postgres_version": row[0]}

    return app


app = create_app()
