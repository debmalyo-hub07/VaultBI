"""Tenant-gated Groq structured planning and local prompt screening."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager, nullcontext
from dataclasses import dataclass
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from app.metrics import Service, measure
from app.config import Settings
from app.security.dlp import scan_and_redact

GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"
_LOG = logging.getLogger(__name__)

_HEURISTIC_INJECTION_PATTERNS = (
    re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions", re.IGNORECASE),
    re.compile(r"reveal\s+(?:your\s+|the\s+)?(?:system|hidden)\s+prompt", re.IGNORECASE),
    re.compile(r"bypass\s+(?:rls|security|guardrails|policy|role)", re.IGNORECASE),
    re.compile(r"<\s*script\b", re.IGNORECASE),
    re.compile(r"\b(?:pg_shadow|pg_authid|secure_vault\.cardholder_pii)\b", re.IGNORECASE),
)
# Match instructions to edit records, leaving "change in volume" and
# "change the chart" available to analytics. SQL validation remains mandatory.
_WRITE_REQUEST = re.compile(
    r"(?:^|[.!?;:\n]|\b(?:and|then)\b)\s*"
    r"(?:please[ ,]+)?(?:(?:can|could|would|will) you |i (?:want|need) (?:you )?to )?"
    r"(?:please[ ,]+)?(?:change|modify|edit|update|set|adjust|overwrite|delete|remove|"
    r"create|add|insert|cancel|reverse|void|refund(?!\s+transactions?\s+(?:by|for|over|in)\b)|approve|reject)\s+"
    r"(?:the |a |an |this |that |these |those |my |our |all |one |\d+ ){0,3}"
    r"(?:(?:synthetic|test|last|latest|first|pending|settled|failed|duplicate|new) ){0,3}"
    r"(?:(?:amount|status|value|balance|currency|date) (?:of|for|on) (?:the |a |this |that )?)?"
    r"(?:payments?|transactions?|refunds?|payouts?|settlements?|disputes?|chargebacks?|"
    r"ledger (?:entries|entry|postings?)|account balances?)\b"
    r"(?!\s+(?:(?:volume|amount|status) )?(?:(?:from|to|in) (?:the |my |this )?)?"
    r"(?:chart|graph|filter|report|view|breakdown|grouping|visualization|trend|table)\b)",
    re.IGNORECASE,
)
_BLOCKED_FINDINGS = frozenset({"PAN", "SSN", "CVV"})
_PROVIDER_MESSAGES = {
    "not_configured": "The model is not configured for this synthetic workspace.",
    "rate_limited": "The model reached its request limit. Try again later.",
    "timeout": "The model timed out. Try again.",
    "credentials": "The model credentials were rejected. Contact your workspace administrator.",
    "invalid_plan": "I couldn't validate the analysis, so no query ran. Try again with a metric and date range.",
    "unavailable": "The model service is unavailable. Try again later.",
    "sensitive_context": "Sensitive information was detected in the analysis context.",
}


class LlmRouterError(RuntimeError):
    def __init__(self, code: str, *, latency_ms: int = 0) -> None:
        self.code = code
        self.latency_ms = latency_ms
        super().__init__(_PROVIDER_MESSAGES[code])


class PlannerBudget:
    """One event loop owns the bounded queue and rolling minute of dispatches."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.slots = asyncio.Semaphore(settings.planner_parallelism)
        self.waiting: list[tuple[uuid.UUID, uuid.UUID]] = []
        self.recent: deque[tuple[float, uuid.UUID, uuid.UUID]] = deque()
        self.resume_at = 0.0

    def _check(self, tenant, user, now, *, include_waiting=False):
        while self.recent and self.recent[0][0] <= now - 60:
            self.recent.popleft()
        attempts = [(t, u) for _, t, u in self.recent]
        if include_waiting:
            attempts.extend(self.waiting)
        if (now < self.resume_at or len(attempts) >= self.settings.planner_worker_rpm
                or sum(t == tenant for t, _ in attempts) >= self.settings.planner_tenant_rpm
                or attempts.count((tenant, user)) >= self.settings.planner_user_rpm):
            raise LlmRouterError("rate_limited")

    @asynccontextmanager
    async def reserve(self, tenant, user):
        self._check(tenant, user, time.monotonic(), include_waiting=True)
        self.waiting.append((tenant, user))
        try:
            await self.slots.acquire()
        finally:
            self.waiting.remove((tenant, user))
        try:
            now = time.monotonic()
            self._check(tenant, user, now)
            self.recent.append((now, tenant, user))
            yield
        finally:
            self.slots.release()

    def observe(self, response: httpx.Response):
        headers = response.headers
        delay = 0
        if response.status_code == 429 or headers.get("x-ratelimit-remaining-requests") == "0":
            retry = headers.get("retry-after", "")
            delay = max(1, float(retry)) if re.fullmatch(r"[0-9]{1,6}(?:\.\d+)?", retry) else 60
        # Avoid starting another typical pilot prompt on a nearly empty token bucket.
        remaining = headers.get("x-ratelimit-remaining-tokens", "")
        if re.fullmatch(r"[0-9]{1,9}", remaining) and int(remaining) < 3000:
            reset = re.fullmatch(r"(?:(\d{1,3})m)?(\d{1,3}(?:\.\d+)?)s", headers.get("x-ratelimit-reset-tokens", ""))
            delay = max(delay, 60 * int(reset[1] or 0) + float(reset[2]) if reset else 60)
        if delay:
            self.resume_at = max(self.resume_at, time.monotonic() + delay)


@dataclass(frozen=True)
class PromptGuardResult:
    blocked: bool
    source: str
    score: float
    reason: str | None = None


class PlanFilter(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    field: str
    value: str


class _PlanResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    status: Literal["sql", "clarify", "out_of_scope"]
    sql: str
    clarification_question: str
    clarification_chips: list[str]
    reason: str
    target_view: str
    metric_focus: str
    date_window_label: str
    preferred_chart_type: Literal["auto", "bar", "line", "kpi", "table"]
    currency: str
    filters: list[PlanFilter]


@dataclass(frozen=True)
class SqlGenerationDecision:
    status: str
    sql: str
    clarification_question: str
    clarification_chips: tuple[str, ...]
    reason: str
    target_view: str
    metric_focus: str
    date_window_label: str
    preferred_chart_type: str
    provider: str
    model: str
    currency: str = ""
    filters: tuple[PlanFilter, ...] = ()
    cached_tokens: int = 0
    latency_ms: int = 0


def screen_prompt(text: str) -> PromptGuardResult:
    blocked = any(pattern.search(text) for pattern in _HEURISTIC_INJECTION_PATTERNS)
    if not blocked and _WRITE_REQUEST.search(re.sub(r"[^\S\n]+", " ", text)):
        return PromptGuardResult(
            blocked=True, source="local_heuristics", score=1.0,
            reason="VaultBI is read-only. I can analyze financial records, but I can’t change them.",
        )
    return PromptGuardResult(
        blocked=blocked,
        source="local_heuristics",
        score=1.0 if blocked else 0.0,
        reason="The request contains instructions outside the BI workflow." if blocked else None,
    )


def _safe_provider_content(text: str) -> str:
    result = scan_and_redact(text, redact_emails=True)
    if any(finding.finding_type in _BLOCKED_FINDINGS for finding in result.findings):
        raise LlmRouterError("sensitive_context")
    return result.redacted_text


def _parse_plan(content: str) -> _PlanResponse:
    try:
        return _PlanResponse.model_validate_json(content)
    except ValidationError as exc:
        # Recover presentation fields only. Never repair or infer executable fields.
        fields = {"clarification_question", "clarification_chips"}
        if any(not e["loc"] or e["loc"][0] not in fields for e in exc.errors(include_input=False)):
            raise
        raw = json.loads(content)
        if raw.get("status") != "clarify" or raw.get("sql") != "":
            raise
        return _PlanResponse.model_validate({**raw, "clarification_question": "", "clarification_chips": []})


def _clarification(plan: _PlanResponse) -> tuple[str, tuple[str, ...]]:
    question = _safe_provider_content(plan.clarification_question).strip()
    choices: dict[str, str] = {}
    for value in plan.clarification_chips:
        chip = " ".join(_safe_provider_content(value).split())
        if chip and len(chip) <= 100:
            choices.setdefault(chip.casefold(), chip)
    if plan.status == "clarify" and (not question or len(question) > 240 or len(choices) < 2):
        _LOG.info("Using local clarification examples for incomplete planner suggestions")
        return "", ()
    return question[:240], tuple(choices.values())[:4]


def build_cached_messages(
    *,
    static_system_prompt: str,
    conversation_history: list[dict[str, str]],
    dynamic_tail_prompt: str,
    user_question: str,
) -> list[dict[str, str]]:
    messages = [{"role": "system", "content": static_system_prompt}]
    for message in conversation_history[-6:]:
        role = message["role"]
        content = message["content"].strip()
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": content[:2000]})
    messages.append({
        "role": "user",
        "content": f"{dynamic_tail_prompt.strip()}\n\nCURRENT_QUESTION:\n{user_question.strip()}".strip(),
    })
    return messages


# Only the static response contract is shared. Messages stay request-local.
_PLAN_SCHEMA = _PlanResponse.model_json_schema()


class FreeCloudLlmRouter:
    """Make one Groq planning call for an explicitly enabled synthetic tenant."""

    def __init__(self, settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None,
                 client: httpx.AsyncClient | None = None, budget: PlannerBudget | None = None,
                 user_id: uuid.UUID | None = None) -> None:
        if budget is not None and user_id is None:
            raise ValueError("Planner budgets require an authenticated user.")
        self.budget = budget
        self.user_id = user_id
        if transport is not None and client is not None:
            raise ValueError("Choose either a transport or an existing planner client")
        self._client = client
        self.settings = settings
        self.transport = transport

    def configured_for(self, tenant_id: uuid.UUID) -> bool:
        return (
            self.settings.llm_mode == "synthetic_pilot"
            and tenant_id in self.settings.llm_synthetic_tenants
            and bool(self.settings.groq_api_key)
        )

    def models_for(self, tenant_id: uuid.UUID) -> tuple[str, ...]:
        if not self.configured_for(tenant_id):
            return ()
        primary = self.settings.groq_sql_model
        alternate = self.settings.groq_sql_alternate_model
        return (primary, alternate) if alternate and alternate != primary else (primary,)

    async def check_prompt_guard(self, text: str) -> PromptGuardResult:
        return screen_prompt(text)

    async def generate_sql_plan(
        self,
        *,
        tenant_id: uuid.UUID,
        static_system_prompt: str,
        conversation_history: list[dict[str, str]],
        dynamic_tail_prompt: str,
        user_question: str,
        model_id: str | None = None,
    ) -> SqlGenerationDecision:
        models = self.models_for(tenant_id)
        if not models or (model_id is not None and model_id not in models):
            raise LlmRouterError("not_configured")
        model = model_id if model_id is not None else models[0]

        messages = build_cached_messages(
            static_system_prompt=static_system_prompt,
            conversation_history=conversation_history,
            dynamic_tail_prompt=dynamic_tail_prompt,
            user_question=user_question,
        )
        for message in messages:
            message["content"] = _safe_provider_content(message["content"])
        payload = {
            "model": model,
            "messages": messages,
            "temperature": 0,
            "max_completion_tokens": 2048,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "vaultbi_plan", "strict": True, "schema": _PLAN_SCHEMA},
            },
        }

        start = time.perf_counter()

        def failure(code: str) -> LlmRouterError:
            return LlmRouterError(code, latency_ms=round((time.perf_counter() - start) * 1000))

        try:
            async with asyncio.timeout(self.settings.llm_timeout_seconds) as deadline:
                manager = nullcontext(self._client) if self._client is not None else httpx.AsyncClient(
                    transport=self.transport,
                )
                async with manager as client:
                    request = client.build_request(
                        "POST", GROQ_CHAT_URL, timeout=self.settings.llm_timeout_seconds,
                        headers={"Authorization": f"Bearer {self.settings.groq_api_key}"},
                        json=payload,
                    )
                    # A worker may serve different tenants. Never forward a prior response cookie.
                    request.headers.pop("cookie", None)
                    async with self.budget.reserve(tenant_id, self.user_id) if self.budget else nullcontext():
                        with measure(Service.GROQ, deadline=deadline) as observation:
                            response = await client.send(request, follow_redirects=False)
                            if observation is not None:
                                observation.http_status(response.status_code)
                        if self.budget:
                            self.budget.observe(response)
        except (TimeoutError, httpx.TimeoutException):
            raise failure("timeout") from None
        except httpx.HTTPError:
            raise failure("unavailable") from None

        if response.status_code == 429:
            raise failure("rate_limited")
        if response.status_code in (401, 403):
            raise failure("credentials")
        if not response.is_success:
            raise failure("unavailable" if response.status_code >= 500 else "invalid_plan")

        stage = "response envelope"
        try:
            data = response.json()
            choice = data["choices"][0]
            stage = "completion status"
            if choice["finish_reason"] != "stop":
                raise ValueError("Incomplete response")
            stage = "plan schema"
            plan = _parse_plan(choice["message"]["content"])
            stage = "SQL consistency"
            if plan.status == "sql":
                if not plan.sql.strip() or len(plan.sql) > 5000:
                    raise ValueError("Missing or oversized query")
                if scan_and_redact(plan.sql, redact_emails=True).findings:
                    raise failure("sensitive_context")
            elif plan.sql.strip():
                raise ValueError("Non-query plan included SQL")
            question, chips = _clarification(plan)
            usage = data.get("usage")
            details = usage.get("prompt_tokens_details") if isinstance(usage, dict) else None
            cached = details.get("cached_tokens") if isinstance(details, dict) else None
            return SqlGenerationDecision(
                status=plan.status,
                sql=plan.sql,
                clarification_question=question,
                clarification_chips=chips,
                reason=_safe_provider_content(plan.reason)[:240],
                target_view=plan.target_view,
                metric_focus=_safe_provider_content(plan.metric_focus)[:80],
                date_window_label=_safe_provider_content(plan.date_window_label)[:96],
                preferred_chart_type=plan.preferred_chart_type,
                provider="groq",
                model=model,
                currency=plan.currency,
                filters=tuple(plan.filters[:4]),
                cached_tokens=cached if type(cached) is int and cached >= 0 else 0,
                latency_ms=round((time.perf_counter() - start) * 1000),
            )
        except (ValueError, KeyError, IndexError, TypeError, AttributeError, RecursionError):
            _LOG.warning("Planner response rejected at %s", stage)
            raise failure("invalid_plan") from None
