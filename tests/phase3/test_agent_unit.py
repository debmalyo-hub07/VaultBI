"""Provider isolation, message ordering and deterministic math."""

from __future__ import annotations

import decimal
import uuid

import httpx
import pytest

from app.agent.catalog import build_static_semantic_prompt
from app.agent.formatter import (
    build_inline_vega_lite_spec,
    compute_deterministic_metrics,
)
from app.agent.llm_router import FreeCloudLlmRouter, LlmRouterError, build_cached_messages
from app.config import Settings


def _test_settings() -> Settings:
    return Settings(
        app_env="test",
        default_tenant_id=uuid.UUID("11111111-1111-4111-8111-111111111111"),
        jwt_secret_key="test-jwt-secret-key-at-least-32-chars!!",
        otp_hmac_secret="test-otp-hmac-secret-at-least-32-chars!",
        access_token_ttl_minutes=15,
        refresh_token_ttl_days=7,
        otp_ttl_minutes=10,
        otp_max_attempts=5,
        otp_resend_cooldown_seconds=0,
        cookie_secure=False,
        email_otp_provider="console",
        gmail_sender_email="",
        gmail_oauth_client_id="",
        gmail_oauth_client_secret="",
        gmail_oauth_refresh_token="",
        brevo_api_key="",
        brevo_sender_email="",
        llm_mode="synthetic_pilot",
        llm_synthetic_tenants=frozenset({uuid.UUID("11111111-1111-4111-8111-111111111111")}),
        groq_api_key="test-groq-key",
    )


def test_prompt_caching_message_order_static_prefix_first() -> None:
    static_prefix = build_static_semantic_prompt("executive_viewer")
    # executive_viewer must only see v_bi_exec_kpis in its static prompt
    assert "bi_views.v_bi_exec_kpis" in static_prefix
    assert "bi_views.v_bi_compliance_risk" not in static_prefix

    msgs = build_cached_messages(
        static_system_prompt=static_prefix,
        conversation_history=[
            {"role": "user", "content": "Show GPV by currency"},
            {"role": "assistant", "content": "Returned 3 currencies."},
        ],
        dynamic_tail_prompt="GOLDEN_SQL_EXAMPLES:\n- select kpi",
        user_question="Filter to EUR only",
    )
    assert msgs[0]["role"] == "system"
    assert msgs[0]["content"] == static_prefix
    assert msgs[1]["content"] == "Show GPV by currency"
    assert msgs[-1]["role"] == "user"
    assert "GOLDEN_SQL_EXAMPLES" in msgs[-1]["content"]
    assert "Filter to EUR only" in msgs[-1]["content"]


@pytest.mark.asyncio
async def test_groq_rate_limit_has_no_failover_and_hides_upstream_details() -> None:
    hosts = []

    def provider(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        return httpx.Response(429, json={"error": {"message": "private provider diagnostic"}})

    settings = _test_settings()
    router = FreeCloudLlmRouter(settings, transport=httpx.MockTransport(provider))
    with pytest.raises(LlmRouterError) as caught:
        await router.generate_sql_plan(
            tenant_id=settings.default_tenant_id, static_system_prompt="Test planner",
            conversation_history=[], dynamic_tail_prompt="", user_question="Show GPV last 30 days",
        )
    assert caught.value.code == "rate_limited"
    assert "private provider diagnostic" not in str(caught.value)
    assert hosts == ["api.groq.com"]


def test_zero_llm_math_decimal_multi_currency_and_vega_spec() -> None:
    cols = ["currency", "minor_unit_exponent", "gpv_minor", "gross_amount_usd", "settled_txns"]
    rows = [
        ("USD", 2, 125050, decimal.Decimal("1250.50"), 12),
        ("JPY", 0, 50000, decimal.Decimal("333.33"), 5),
        ("KWD", 3, 2500, decimal.Decimal("8.10"), 2),
    ]
    res = compute_deterministic_metrics(cols, rows)
    assert res.row_count == 3
    assert res.currency_totals["USD"]["gpv_major"] == "1,250.50"
    assert res.currency_totals["JPY"]["gpv_major"] == "50,000"
    assert res.currency_totals["KWD"]["gpv_major"] == "2.500"
    assert res.metrics_payload["usd_totals"]["gross_amount_usd"] == "1591.93"

    vega = build_inline_vega_lite_spec(cols, rows, title="GPV by Currency", preferred_chart_type="auto")
    assert vega is not None
    assert vega["$schema"] == "https://vega.github.io/schema/vega-lite/v5.json"
    assert len(vega["data"]["values"]) == 3


def test_chat_sse_stream_and_dlp_block_use_explicit_transactions() -> None:
    from fastapi.testclient import TestClient

    from app.agent.llm_router import PromptGuardResult, SqlGenerationDecision
    from app.api.auth_routes import (
        AuthenticatedUser,
        get_current_chat_actor,
        get_current_user,
        get_db_conn,
        get_settings_dep,
    )
    from app.api.chat_routes import get_llm_router
    from app.main import create_app

    class _FakeCur:
        description = None

        def fetchone(self) -> tuple[int]:
            return (10,)

        def fetchall(self) -> list[tuple[object, ...]]:
            return []

    class _StrictTxConn:
        def __init__(self) -> None:
            self.in_tx = False

        def transaction(self):  # type: ignore[no-untyped-def]
            outer = self

            class _Tx:
                def __enter__(self) -> "_Tx":
                    assert not outer.in_tx, "Nested implicit transaction detected!"
                    outer.in_tx = True
                    return self

                def __exit__(self, *args: object) -> None:
                    outer.in_tx = False

            return _Tx()

        def execute(self, sql: str, params: object = None) -> _FakeCur:
            assert self.in_tx, f"conn.execute called outside explicit conn.transaction(): {sql[:80]}"
            return _FakeCur()

    class _ClarifyRouter(FreeCloudLlmRouter):
        async def check_prompt_guard(self, text: str) -> PromptGuardResult:
            return PromptGuardResult(blocked=False, source="test", score=0.0)

        async def generate_sql_plan(self, **kwargs: object) -> SqlGenerationDecision:
            return SqlGenerationDecision(
                status="clarify",
                sql="",
                clarification_question="Which KPI?",
                clarification_chips=("Settled GPV", "Approval Rate"),
                reason="",
                target_view="bi_views.v_bi_exec_kpis",
                metric_focus="",
                date_window_label="",
                preferred_chart_type="auto",
                provider="groq",
                model="openai/gpt-oss-120b",
            )

    cfg = _test_settings()
    strict_conn = _StrictTxConn()
    app = create_app()
    app.dependency_overrides[get_settings_dep] = lambda: cfg
    app.dependency_overrides[get_db_conn] = lambda: strict_conn
    test_actor = AuthenticatedUser(
        user_id=uuid.uuid4(),
        tenant_id=cfg.default_tenant_id,
        username="tester",
        email="tester@example.com",
        role="finance_analyst",
        is_verified=True,
        is_active=True,
    )
    app.dependency_overrides[get_current_user] = lambda: test_actor
    app.dependency_overrides[get_current_chat_actor] = lambda: test_actor
    app.dependency_overrides[get_llm_router] = lambda: _ClarifyRouter(cfg)

    client = TestClient(app)

    # 1. Ambiguous prompt -> data-clarification
    r1 = client.post("/api/v1/chat/stream", json={"question": "Show top merchants"})
    assert r1.status_code == 200
    assert '"type": "data-clarification"' in r1.text
    assert '"Settled GPV"' in r1.text

    # 2. Raw PAN in prompt -> blocked at Level-0 DLP
    r2 = client.post("/api/v1/chat/stream", json={"question": "Lookup card 4111111111111111"})
    assert r2.status_code == 200
    assert '"level": "L0_DLP"' in r2.text
    assert "4111111111111111" not in r2.text

    # 3. Verify get_active_user_by_id also respects explicit conn.transaction() (prevents SAVEPOINT SET LOCAL ROLE leaks)
    from app.auth.service import get_active_user_by_id

    uid = uuid.uuid4()
    strict_conn.execute = lambda sql, params=None: type(  # type: ignore[method-assign]
        "_UserCur",
        (),
        {
            "fetchone": lambda self: (
                assert_tx(strict_conn),
                uid,
                cfg.default_tenant_id,
                "tester",
                "tester@example.com",
                "finance_analyst",
                True,
                True,
            )[1:]
        },
    )()

    def assert_tx(c: _StrictTxConn) -> None:
        assert c.in_tx, "get_active_user_by_id ran outside conn.transaction()!"

    loaded = get_active_user_by_id(strict_conn, uid)  # type: ignore[arg-type]
    assert loaded.username == "tester"
    assert not strict_conn.in_tx


def test_least_disclosure_plain_english_and_10_golden_examples() -> None:
    from app.agent.formatter import explain_sql_plain_english
    from app.agent.golden_seed import GOLDEN_EXAMPLES

    assert len(GOLDEN_EXAMPLES) == 10
    summary = explain_sql_plain_english(
        referenced_views=("bi_views.v_bi_txn_summary", "bi_views.v_bi_exec_kpis"),
        limit_applied=500,
        row_count=12,
    )
    assert "bi_views." not in summary
    assert "v_bi_" not in summary
    assert "Transactions & Settlements" in summary
    assert "Executive KPI Cohorts" in summary
