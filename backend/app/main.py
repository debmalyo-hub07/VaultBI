"""FastAPI entrypoint for the Secure Fintech NL-to-BI Agent backend."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.admin_studio_routes import router as admin_studio_router
from app.api.auth_routes import router as auth_router
from app.api.chat_routes import router as chat_router
from app.config import get_settings
from app.db.connection import ActorPermissionChanged, connect_runtime


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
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
    app.include_router(chat_router)
    app.include_router(admin_studio_router)

    @app.exception_handler(ActorPermissionChanged)
    def actor_access_changed(_request: Request, error: ActorPermissionChanged) -> JSONResponse:
        return JSONResponse(status_code=403, content={"detail": str(error)})

    @app.get("/healthz", tags=["health"])
    def healthz() -> dict[str, str]:
        with connect_runtime() as conn:
            row = conn.execute("SELECT current_setting('server_version')").fetchone()
        version = str(row[0]) if row else "unknown"
        return {"status": "ok", "postgres_version": version}

    return app


app = create_app()
