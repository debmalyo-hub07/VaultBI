"""Application configuration loaded cleanly from environment variables."""

from __future__ import annotations

import math
import os
import re
import uuid
from dataclasses import dataclass
from urllib.parse import urlsplit

from app.environment import load_project_environment

load_project_environment()

_DEV_JWT_PLACEHOLDER = "dev-only-change-this-jwt-secret-32chars-min"
_DEV_OTP_PLACEHOLDER = "dev-only-change-this-otp-secret-32chars-min"
CONSOLE_OTP_ENVIRONMENTS = frozenset({"development", "test"})


def _validate_origin(value: str, *, hosted: bool) -> None:
    try:
        origin = urlsplit(value)
        port = origin.port
    except ValueError:
        raise ValueError("Invalid origin.") from None
    if (
        origin.scheme not in {"http", "https"} or not origin.hostname
        or origin.username is not None or origin.path or "?" in value or "#" in value
        or "\\" in value or "*" in value or any(c.isspace() for c in value)
        or port == 0 or value.endswith(":")
        or (hosted and (
            not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+", origin.hostname)
            or origin.hostname.endswith(".localhost") or origin.hostname.split(".")[-1].isdigit()
            or not value.isascii() or not value.isprintable()
        ))
        or (origin.scheme == "http" and (hosted or origin.hostname not in {"localhost", "127.0.0.1"}))
    ):
        raise ValueError("Expected an HTTPS origin or localhost for development.")


@dataclass(frozen=True, repr=False)
class Settings:
    """Runtime settings for Auth, OTP delivery, and Neon database connections."""

    app_env: str
    default_tenant_id: uuid.UUID
    jwt_secret_key: str
    otp_hmac_secret: str
    access_token_ttl_minutes: int
    refresh_token_ttl_days: int
    otp_ttl_minutes: int
    otp_max_attempts: int
    otp_resend_cooldown_seconds: int
    cookie_secure: bool
    email_otp_provider: str
    gmail_sender_email: str
    gmail_oauth_client_id: str
    gmail_oauth_client_secret: str
    gmail_oauth_refresh_token: str
    brevo_api_key: str
    brevo_sender_email: str
    llm_mode: str = "off"
    llm_synthetic_tenants: frozenset[uuid.UUID] = frozenset()
    llm_timeout_seconds: float = 12.0
    groq_api_key: str = ""
    groq_sql_model: str = "openai/gpt-oss-120b"
    max_query_rows: int = 500
    statement_timeout_ms: int = 8000
    max_explain_cost: float = 50000.0
    max_plan_rows: int = 25000
    cors_origins: tuple[str, ...] = ("http://localhost:3000", "http://127.0.0.1:3000")
    groq_sql_alternate_model: str = ""
    app_public_origin: str = "http://localhost:3000"
    google_sign_in_client_id: str = ""
    google_sign_in_client_secret: str = ""
    planner_parallelism: int = 2
    planner_user_rpm: int = 4
    planner_tenant_rpm: int = 8
    planner_worker_rpm: int = 10
    workspace_invite_only: bool = False

    @property
    def google_sign_in_enabled(self) -> bool:
        return bool(self.google_sign_in_client_id and self.google_sign_in_client_secret)

    def __post_init__(self) -> None:
        if (min(self.statement_timeout_ms, self.max_query_rows) < 1
                or not math.isfinite(self.max_explain_cost)
                or min(self.max_explain_cost, self.max_plan_rows) < 0):
            raise ValueError("Invalid query timeout, row limit or planner threshold.")
        if min(self.planner_parallelism, self.planner_user_rpm, self.planner_tenant_rpm, self.planner_worker_rpm) < 1:
            raise ValueError("Planner concurrency and request budgets must be positive.")
        if self.llm_mode not in ("off", "synthetic_pilot"):
            raise ValueError("LLM_MODE must be off or synthetic_pilot.")
        if not 0 < self.llm_timeout_seconds <= 30:
            raise ValueError("LLM_TIMEOUT_SECONDS must be greater than zero and at most 30.")
        if not 1 <= self.access_token_ttl_minutes <= 15:
            raise ValueError("ACCESS_TOKEN_TTL_MINUTES must be between 1 and 15.")
        if not 1 <= self.refresh_token_ttl_days <= 30:
            raise ValueError("REFRESH_TOKEN_TTL_DAYS must be between 1 and 30.")
        if min(self.otp_ttl_minutes, self.otp_max_attempts) < 1 or self.otp_resend_cooldown_seconds < 0:
            raise ValueError("OTP lifetime and attempts must be positive and cooldown must be nonnegative.")
        _validate_origin(self.app_public_origin, hosted=self.app_env not in CONSOLE_OTP_ENVIRONMENTS)


def get_settings() -> Settings:
    """Build validated runtime settings from environment variables."""
    app_env = os.getenv("APP_ENV", "development").strip().lower()
    if app_env not in CONSOLE_OTP_ENVIRONMENTS | {"production", "preview", "staging"}:
        raise ValueError("Invalid APP_ENV.")
    invite_only = os.getenv("WORKSPACE_INVITE_ONLY", "false").strip().lower()
    if invite_only not in {"true", "false"}:
        raise ValueError("WORKSPACE_INVITE_ONLY must be true or false.")
    jwt_secret = os.getenv("JWT_SECRET_KEY", _DEV_JWT_PLACEHOLDER).strip()
    otp_secret = os.getenv("OTP_HMAC_SECRET", _DEV_OTP_PLACEHOLDER).strip()
    provider = os.getenv("EMAIL_OTP_PROVIDER", "console").strip().lower() or "console"

    hosted = app_env not in CONSOLE_OTP_ENVIRONMENTS
    public_origin = os.getenv("APP_PUBLIC_ORIGIN", "http://localhost:3000").strip().rstrip("/")
    default_origins = public_origin if hosted else "http://localhost:3000,http://127.0.0.1:3000"
    cors_origins = tuple(item.strip() for item in os.getenv("CORS_ORIGINS", default_origins).split(",") if item.strip())
    if provider == "console" and hosted:
        raise RuntimeError("EMAIL_OTP_PROVIDER=console is allowed only in development and test.")
    if hosted:
        placeholders = {_DEV_JWT_PLACEHOLDER, _DEV_OTP_PLACEHOLDER}
        if jwt_secret in placeholders or len(jwt_secret) < 32:
            raise RuntimeError("Hosted environments require a strong 32+ char JWT_SECRET_KEY.")
        if otp_secret in placeholders or len(otp_secret) < 32 or otp_secret == jwt_secret:
            raise RuntimeError("Hosted environments require a separate 32+ char OTP_HMAC_SECRET.")
        if not public_origin.startswith("https://"):
            raise RuntimeError("Hosted environments require an HTTPS APP_PUBLIC_ORIGIN.")
        required = {
            "brevo": ("BREVO_API_KEY", "BREVO_SENDER_EMAIL"),
            "gmail_api": ("GMAIL_SENDER_EMAIL", "GMAIL_OAUTH_CLIENT_ID", "GMAIL_OAUTH_CLIENT_SECRET", "GMAIL_OAUTH_REFRESH_TOKEN"),
        }
        if provider not in required or any(not os.getenv(name, "").strip() for name in required[provider]):
            raise RuntimeError("Hosted sign-in requires a configured email provider and sender.")
        if not cors_origins or public_origin not in cors_origins:
            raise ValueError("CORS_ORIGINS must include APP_PUBLIC_ORIGIN.")
        if bool(os.getenv("GOOGLE_SIGN_IN_CLIENT_ID", "").strip()) != bool(os.getenv("GOOGLE_SIGN_IN_CLIENT_SECRET", "").strip()):
            raise ValueError("Configure both Google sign-in credentials or neither.")
        if app_env == "production" and os.getenv("LLM_MODE", "off").strip().lower() != "off":
            raise ValueError("Production requires LLM_MODE=off.")
    for origin in cors_origins:
        _validate_origin(origin, hosted=hosted)

    cookie_secure_raw = os.getenv("COOKIE_SECURE", "").strip().lower()
    cookie_secure = (
        hosted or urlsplit(public_origin).scheme == "https" or os.getenv("CODESPACES") == "true"
        or cookie_secure_raw in ("1", "true", "yes")
    )

    tenant_raw = os.getenv("DEFAULT_TENANT_ID", "11111111-1111-4111-8111-111111111111").strip()
    return Settings(
        app_env=app_env,
        default_tenant_id=uuid.UUID(tenant_raw),
        jwt_secret_key=jwt_secret,
        otp_hmac_secret=otp_secret,
        access_token_ttl_minutes=int(os.getenv("ACCESS_TOKEN_TTL_MINUTES", "15")),
        refresh_token_ttl_days=int(os.getenv("REFRESH_TOKEN_TTL_DAYS", "30")),
        otp_ttl_minutes=int(os.getenv("OTP_TTL_MINUTES", "10")),
        otp_max_attempts=int(os.getenv("OTP_MAX_ATTEMPTS", "5")),
        otp_resend_cooldown_seconds=int(os.getenv("OTP_RESEND_COOLDOWN_SECONDS", "60")),
        cookie_secure=cookie_secure,
        email_otp_provider=provider,
        gmail_sender_email=os.getenv("GMAIL_SENDER_EMAIL", "").strip(),
        gmail_oauth_client_id=os.getenv("GMAIL_OAUTH_CLIENT_ID", "").strip(),
        gmail_oauth_client_secret=os.getenv("GMAIL_OAUTH_CLIENT_SECRET", "").strip(),
        gmail_oauth_refresh_token=os.getenv("GMAIL_OAUTH_REFRESH_TOKEN", "").strip(),
        brevo_api_key=os.getenv("BREVO_API_KEY", "").strip(),
        brevo_sender_email=os.getenv("BREVO_SENDER_EMAIL", "").strip(),
        llm_mode=os.getenv("LLM_MODE", "off").strip().lower(),
        llm_synthetic_tenants=frozenset(
            uuid.UUID(tenant.strip())
            for tenant in os.getenv("LLM_SYNTHETIC_TENANTS", "").split(",")
            if tenant.strip()
        ),
        llm_timeout_seconds=float(os.getenv("LLM_TIMEOUT_SECONDS", "12.0")),
        planner_parallelism=int(os.getenv("PLANNER_PARALLELISM", "2")),
        planner_user_rpm=int(os.getenv("PLANNER_USER_RPM", "4")),
        planner_tenant_rpm=int(os.getenv("PLANNER_TENANT_RPM", "8")),
        planner_worker_rpm=int(os.getenv("PLANNER_WORKER_RPM", "10")),
        groq_api_key=os.getenv("GROQ_API_KEY", "").strip(),
        groq_sql_model=os.getenv("GROQ_SQL_MODEL", "openai/gpt-oss-120b").strip() or "openai/gpt-oss-120b",
        groq_sql_alternate_model=os.getenv("GROQ_SQL_ALTERNATE_MODEL", "").strip(),
        max_query_rows=int(os.getenv("MAX_QUERY_ROWS", "500")),
        statement_timeout_ms=int(os.getenv("STATEMENT_TIMEOUT_MS", "8000")),
        max_explain_cost=float(os.getenv("MAX_EXPLAIN_COST", "50000")),
        max_plan_rows=int(os.getenv("MAX_PLAN_ROWS", "25000")),
        cors_origins=cors_origins,
        app_public_origin=public_origin,
        workspace_invite_only=invite_only == "true",
        google_sign_in_client_id=os.getenv("GOOGLE_SIGN_IN_CLIENT_ID", "").strip(),
        google_sign_in_client_secret=os.getenv("GOOGLE_SIGN_IN_CLIENT_SECRET", "").strip(),
    )
