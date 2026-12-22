"""FastAPI entrypoint for the Secure Fintech NL-to-BI Agent backend."""

from __future__ import annotations

import asyncio
import os
from contextlib import AsyncExitStack, asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import request_validation_exception_handler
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
        if (request.url.path.startswith(("/api/v1/auth/", "/api/v1/admin/invitations"))
                or request.url.path.endswith("/remove-admin-access")
                or request.url.path.startswith(("/api/v1/admin/model/guidance", "/api/v1/admin/model/sources"))):
            return JSONResponse(status_code=422, content={"detail": "Check the fields and try again."})
        return await request_validation_exception_handler(request, error)

    @app.get("/healthz", tags=["health"])
    def healthz() -> dict[str, str]:
        with connect_runtime() as conn:
            row = conn.execute(
                """SELECT current_setting('server_version'), to_regclass('auth_core.admin_invitations') IS NOT NULL,
                   to_regclass('agent_core.studio_published_guidance') IS NOT NULL"""
            ).fetchone()
        if row is None or not row[1]:
            raise HTTPException(status_code=503, detail="Account access migration 008 is required.")
        if not row[2]:
            raise HTTPException(status_code=503, detail="Model Studio migration 009 is required.")
        return {"status": "ok", "postgres_version": row[0]}

    return app


app = create_app()
