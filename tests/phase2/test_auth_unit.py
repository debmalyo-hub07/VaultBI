"""Offline unit tests for Argon2id, JWTs, 4-role RBAC capabilities, and HTTPS Email OTP senders."""

from __future__ import annotations

import base64
import uuid
from dataclasses import replace
from email import policy
from email.parser import BytesParser

import httpx
import jwt
import pytest
from fastapi import HTTPException

from app.auth.email_otp import BrevoRestOtpSender, ConsoleEmailOtpSender, EmailDeliveryError, GmailRestOtpSender, get_email_otp_sender
from app.auth.rbac import ROLE_CAPABILITIES, get_role_capability
from app.auth.security import (
    create_access_token,
    decode_access_token,
    generate_numeric_otp,
    hash_password,
    hmac_sha256_hex,
    verify_password,
)
from app.auth.service import AuthServiceError, AuthenticatedUser, _otp_provider_health, email_for_verification, verification_reference
from app.config import Settings, get_settings


def test_verification_reference_has_an_expiry_and_contains_no_email(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "development")
    settings = get_settings()
    user_id = uuid.uuid4()
    token = verification_reference(user_id, settings)
    claims = jwt.decode(token, settings.otp_hmac_secret, algorithms=["HS256"])
    assert set(claims) == {"sub", "purpose", "exp"}
    assert claims["sub"] == str(user_id)
    assert claims["purpose"] == "email-verification"
    unrelated = jwt.encode({**claims, "purpose": "other"}, settings.otp_hmac_secret, algorithm="HS256")
    with pytest.raises(AuthServiceError, match="Verification link expired"):
        email_for_verification(None, unrelated, settings)


def test_console_admin_invitation_keeps_the_secret_out_of_logs(caplog, capsys) -> None:
    secret = "console-invitation-secret"
    with caplog.at_level("INFO"):
        ConsoleEmailOtpSender().send_admin_invitation(
            to_email="admin@example.test", link=f"https://example.test/admin/accept-invitation#{secret}",
        )
    assert secret not in caplog.text
    assert secret not in capsys.readouterr().out


def test_argon2id_password_hashing_and_verification() -> None:
    hashed = hash_password("StrongFintechPass!2026")
    assert hashed.startswith("$argon2")
    assert verify_password("StrongFintechPass!2026", hashed) is True
    assert verify_password("WrongPassword!2026", hashed) is False


def test_jwt_roundtrip_and_tamper_rejection() -> None:
    uid = uuid.uuid4()
    tid = uuid.uuid4()
    sid = uuid.uuid4()
    token = create_access_token(
        user_id=uid,
        tenant_id=tid,
        username="analyst1",
        role="finance_analyst",
        secret_key="a" * 32,
        expires_minutes=15,
        session_id=sid,
        portal="user",
    )
    decoded = decode_access_token(token, secret_key="a" * 32)
    assert decoded["sub"] == str(uid)
    assert decoded["tenant_id"] == str(tid)
    assert decoded["role"] == "finance_analyst"
    assert decoded["sid"] == str(sid)
    assert decoded["portal"] == "user"

    with pytest.raises(jwt.PyJWTError):
        decode_access_token(token, secret_key="b" * 32)
    for claim in ("exp", "iat", "sub", "tenant_id", "portal", "jti"):
        incomplete = {k: v for k, v in decoded.items() if k != claim}
        with pytest.raises(jwt.MissingRequiredClaimError):
            decode_access_token(jwt.encode(incomplete, "a" * 32, algorithm="HS256"), secret_key="a" * 32)


def test_4_role_rbac_capabilities_enforced_deterministically() -> None:
    assert set(ROLE_CAPABILITIES.keys()) == {
        "admin",
        "finance_analyst",
        "compliance_officer",
        "executive_viewer",
    }

    exec_cap = get_role_capability("executive_viewer")
    assert exec_cap.db_role == "bi_exec_role"
    assert exec_cap.allowed_views == ("bi_views.v_bi_exec_kpis",)
    assert exec_cap.can_export_csv is False
    assert exec_cap.can_manage_roles is False

    fin_cap = get_role_capability("finance_analyst")
    assert "bi_views.v_bi_ledger_postings" in fin_cap.allowed_views
    assert "bi_views.v_bi_compliance_risk" not in fin_cap.allowed_views
    assert fin_cap.can_manage_roles is False

    comp_cap = get_role_capability("compliance_officer")
    assert "bi_views.v_bi_vamp_disputes" in comp_cap.allowed_views
    assert "bi_views.v_bi_ledger_postings" not in comp_cap.allowed_views
    assert "approve_compliance_scan" in comp_cap.allowed_tools

    admin_cap = get_role_capability("admin")
    assert admin_cap.can_manage_roles is True
    assert admin_cap.can_trigger_ingestion is False

    with pytest.raises(ValueError):
        get_role_capability("super_hacker")


def test_otp_generation_and_hmac_uniqueness() -> None:
    code = generate_numeric_otp(6)
    assert len(code) == 6 and code.isdigit()
    h1 = hmac_sha256_hex("secret", f"user-1:{code}")
    h2 = hmac_sha256_hex("secret", f"user-2:{code}")
    assert len(h1) == 64
    assert h1 != h2


def test_production_guard_blocks_placeholder_secrets_and_console_otp(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("JWT_SECRET_KEY", "dev-only-change-this-jwt-secret-32chars-min")
    with pytest.raises(RuntimeError):
        get_settings()

    monkeypatch.setenv("JWT_SECRET_KEY", "x" * 40)
    monkeypatch.setenv("OTP_HMAC_SECRET", "y" * 40)
    monkeypatch.setenv("EMAIL_OTP_PROVIDER", "console")
    with pytest.raises(RuntimeError):
        get_settings()


@pytest.mark.parametrize("app_env", ["staging", "preview"])
def test_console_otp_is_blocked_in_hosted_environments(monkeypatch: pytest.MonkeyPatch, app_env: str) -> None:
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("EMAIL_OTP_PROVIDER", "console")
    settings = get_settings()
    assert isinstance(get_email_otp_sender(settings), ConsoleEmailOtpSender)

    monkeypatch.setenv("APP_ENV", app_env)
    with pytest.raises(RuntimeError, match="only in development and test"):
        get_settings()
    hosted_settings = replace(settings, app_env=app_env, app_public_origin="https://pilot.example.test")
    with pytest.raises(EmailDeliveryError, match="only in development and test"):
        get_email_otp_sender(hosted_settings)
    assert not _otp_provider_health(hosted_settings)["configured"]


def test_gmail_diagnostics_report_a_sanitized_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.api.admin_studio_routes import admin_test_otp_delivery

    def timeout(*args, **kwargs):
        raise httpx.ReadTimeout("internal transport details")

    monkeypatch.setattr(httpx.Client, "post", timeout)
    monkeypatch.setenv("APP_ENV", "test")
    settings = replace(
        get_settings(), email_otp_provider="gmail_api", gmail_sender_email="sender@example.test",
        gmail_oauth_client_id="mock-client", gmail_oauth_client_secret="mock-secret", gmail_oauth_refresh_token="mock-token",
    )
    assert _otp_provider_health(settings)["configured"]
    admin = AuthenticatedUser(uuid.uuid4(), uuid.uuid4(), "pilot_admin", "admin@example.test", "admin", True, True, True)
    with pytest.raises(HTTPException) as error:
        admin_test_otp_delivery(admin_user=admin, settings=settings)
    assert error.value.status_code == 502
    assert error.value.detail == "Could not reach the email provider. Try again shortly."


def test_gmail_and_brevo_https_port_443_senders(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict]] = []

    def fake_post(self: httpx.Client, url: str, **kwargs: object) -> httpx.Response:
        calls.append((url, kwargs))
        if "oauth2.googleapis.com" in url:
            return httpx.Response(200, json={"access_token": "ya29.mock"})
        if "gmail.googleapis.com" in url:
            return httpx.Response(200, json={"id": "msg_123"})
        if "api.brevo.com" in url:
            return httpx.Response(201, json={"messageId": "<brevo-1>"})
        return httpx.Response(404)

    monkeypatch.setattr(httpx.Client, "post", fake_post)

    gmail_sender = GmailRestOtpSender(
        sender_email="sender@example.com",
        client_id="cid",
        client_secret="csec",
        refresh_token="rtok",
    )
    receipt = gmail_sender.send_otp(
        to_email="user@example.com",
        username="alice",
        otp_code="123456",
        expires_minutes=10,
    )
    assert receipt == "gmail:msg_123"
    assert calls[0][0] == "https://oauth2.googleapis.com/token"
    assert calls[1][0] == "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
    raw_mime = base64.urlsafe_b64decode(calls[1][1]["json"]["raw"])
    message = BytesParser(policy=policy.default).parsebytes(raw_mime)
    assert message["From"].addresses[0].display_name == "VaultBI Security"
    assert message.get_content_type() == "multipart/alternative"
    for part in ("plain", "html"):
        assert "123456" in message.get_body((part,)).get_content()

    brevo_sender = BrevoRestOtpSender(api_key="xkeysib-demo", sender_email="noreply@example.com")
    brevo_receipt = brevo_sender.send_otp(
        to_email="bob@example.com",
        username="bob",
        otp_code="654321",
        expires_minutes=10,
    )
    assert brevo_receipt == "brevo:<brevo-1>"
    assert calls[2][0] == "https://api.brevo.com/v3/smtp/email"
    assert calls[2][1]["headers"]["api-key"] == "xkeysib-demo"
    payload = calls[2][1]["json"]
    assert payload["sender"] == {"name": "VaultBI Security", "email": "noreply@example.com"}
    assert "VaultBI" in payload["subject"] and "654321" not in payload["subject"]
    for field in ("textContent", "htmlContent"):
        assert "654321" in payload[field] and "10 minutes" in payload[field]

    brevo_sender.send_otp(
        to_email="bob@example.com", username="<b>Sam</b>", otp_code="012345",
        expires_minutes=1, role_change=True,
    )
    role = calls[-1][1]["json"]
    assert "role change" in role["subject"]
    assert "&lt;b&gt;Sam&lt;/b&gt;" in role["htmlContent"]
    assert "012345" in role["htmlContent"] and "1 minute " in role["textContent"]

    link = "https://example.test/admin/accept-invitation#sample-token"
    brevo_sender.send_admin_invitation(to_email="bob@example.com", link=link)
    invite = calls[-1][1]["json"]
    assert invite["htmlContent"].count(link) == 1
    assert f'href="{link}"' in invite["htmlContent"]
    assert link in invite["textContent"] and "24 hours" in invite["textContent"]

    # Incomplete config fails loudly
    with pytest.raises(EmailDeliveryError):
        GmailRestOtpSender("", "", "", "").send_otp(
            to_email="a@example.com", username="a", otp_code="111111", expires_minutes=10
        )

    # Factory resolves provider cleanly
    dev_settings = Settings(
        app_env="development",
        default_tenant_id=uuid.uuid4(),
        jwt_secret_key="k" * 32,
        otp_hmac_secret="s" * 32,
        access_token_ttl_minutes=15,
        refresh_token_ttl_days=7,
        otp_ttl_minutes=10,
        otp_max_attempts=5,
        otp_resend_cooldown_seconds=60,
        cookie_secure=False,
        email_otp_provider="console",
        gmail_sender_email="",
        gmail_oauth_client_id="",
        gmail_oauth_client_secret="",
        gmail_oauth_refresh_token="",
        brevo_api_key="",
        brevo_sender_email="",
    )
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    assert get_email_otp_sender(dev_settings).send_otp(
        to_email="alice@example.com", username="alice", otp_code="111222", expires_minutes=10
    ).startswith("console:")


def test_console_otp_never_enters_logs_or_redirected_output(monkeypatch, caplog, capsys):
    sender = ConsoleEmailOtpSender()
    fields = dict(to_email="alice@example.com", username="private-name", otp_code="654321", expires_minutes=10)
    monkeypatch.setattr("sys.stdout.isatty", lambda: False)
    with pytest.raises(EmailDeliveryError, match="interactive terminal"):
        sender.send_otp(**fields)
    assert not capsys.readouterr().out
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    sender.send_otp(**fields, role_change=True)
    output = capsys.readouterr().out
    assert "654321" in output
    assert "private-name" not in output and "alice@example.com" not in output
    assert all(value not in caplog.text for value in ("654321", "private-name", "alice@example.com"))


@pytest.mark.parametrize("environment", ["preview", "staging", "production"])
def test_hosted_settings_require_separate_keys_and_https(monkeypatch, environment):
    monkeypatch.setenv("APP_ENV", environment)
    monkeypatch.setenv("EMAIL_OTP_PROVIDER", "brevo")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
        get_settings()
    monkeypatch.setenv("JWT_SECRET_KEY", "j" * 40)
    monkeypatch.setenv("OTP_HMAC_SECRET", "j" * 40)
    with pytest.raises(RuntimeError, match="OTP_HMAC_SECRET"):
        get_settings()
    monkeypatch.setenv("OTP_HMAC_SECRET", "o" * 40)
    monkeypatch.setenv("APP_PUBLIC_ORIGIN", "http://localhost:3000")
    with pytest.raises(RuntimeError, match="HTTPS"):
        get_settings()
    monkeypatch.setenv("APP_PUBLIC_ORIGIN", "https://pilot.example.test")
    monkeypatch.delenv("BREVO_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="email provider"):
        get_settings()
    monkeypatch.setenv("BREVO_API_KEY", "synthetic")
    monkeypatch.setenv("BREVO_SENDER_EMAIL", "sender@example.test")
    settings = get_settings()
    assert settings.cookie_secure and settings.cors_origins == (settings.app_public_origin,)
    assert settings.jwt_secret_key not in repr(settings) and settings.otp_hmac_secret not in repr(settings)
    for origin in ("*", "https://*.example.test", "http://localhost:3000", "https://user@example.test"):
        monkeypatch.setenv("CORS_ORIGINS", origin)
        with pytest.raises(ValueError):
            get_settings()


@pytest.mark.parametrize("failure", [EmailDeliveryError, httpx.ReadTimeout])
def test_resend_hides_delivery_errors(monkeypatch, failure):
    from app.api import auth_routes

    def unavailable(*args, **kwargs):
        raise failure("private provider details")

    monkeypatch.setattr(auth_routes, "resend_email_otp", unavailable)
    with pytest.raises(HTTPException) as error:
        auth_routes.resend_otp_endpoint(
            auth_routes.ResendOtpRequest(email="test@example.com"),
            conn=None, settings=get_settings(), otp_sender=ConsoleEmailOtpSender(),
        )
    assert error.value.status_code == 502
    assert "private provider details" not in error.value.detail


def test_signup_and_resend_limits_are_independent_and_tenant_scoped(monkeypatch):
    from app.api import auth_routes

    settings = get_settings()
    signup = auth_routes.LoginBudget(5, 600)
    resend = auth_routes.LoginBudget(5, 600)
    for budget in (signup, resend):
        for _ in range(5):
            auth_routes._limit_email(budget, settings, "person@example.test")
        with pytest.raises(HTTPException) as error:
            auth_routes._limit_email(budget, settings, " Person@Example.test ")
        assert error.value.status_code == 429
        assert 0 < int(error.value.headers["Retry-After"]) <= 600
        auth_routes._limit_email(budget, replace(settings, default_tenant_id=uuid.uuid4()), "person@example.test")
        assert "person" not in repr(budget._attempts)


def test_login_budget_shares_portals_and_expires(monkeypatch):
    from unittest.mock import MagicMock
    from fastapi.testclient import TestClient
    from app.api import auth_routes
    from app.main import create_app

    app = create_app()
    app.dependency_overrides[auth_routes.get_db_conn] = lambda: MagicMock()
    budget = auth_routes.LoginBudget()
    monkeypatch.setattr(auth_routes.admin_security, "reserve_shared", lambda conn, key, *_: budget.reserve(key))
    monkeypatch.setattr(auth_routes, "_assert_no_active_portal_session", lambda *_: None)

    def reject(*args, **kwargs):
        raise AuthServiceError(401, "Invalid credentials.")

    monkeypatch.setattr(auth_routes, "authenticate_user", reject)
    client = TestClient(app)
    def attempt(identifier, admin=False):
        path = "/api/v1/auth/admin/login" if admin else "/api/v1/auth/login"
        return client.post(path, json={"identifier": identifier, "password": "synthetic"})

    for _ in range(10):
        assert attempt("Example@Test.invalid").status_code == 401
    response = attempt(" example@test.invalid ", admin=True)
    assert response.status_code == 429 and 0 < int(response.headers["retry-after"]) <= 60
    assert attempt("different").status_code == 401
    assert "example" not in repr(budget._attempts)
    # Use a private clock for the budget without modifying the test client's clock.
    from types import SimpleNamespace
    later = auth_routes.time.monotonic() + 61
    monkeypatch.setattr(auth_routes, "time", SimpleNamespace(monotonic=lambda: later))
    assert attempt("example@test.invalid", admin=True).status_code == 401


def test_private_role_approval_input_not_echoed():
    from fastapi.testclient import TestClient
    from app.api.auth_routes import get_current_admin, get_db_conn
    from app.main import create_app

    app = create_app()
    app.dependency_overrides[get_current_admin] = lambda: object()
    app.dependency_overrides[get_db_conn] = lambda: object()
    response = TestClient(app).patch(f"/api/v1/admin/users/{uuid.uuid4()}/role", json={"code": "private-proof"})
    assert response.status_code == 422
    assert "private-proof" not in response.text


def test_separated_portal_cookie_isolation_offline() -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.auth_routes import get_db_conn, get_settings_dep, router

    class _DummyConn:
        def transaction(self):
            class _Tx:
                def __enter__(self_inner):
                    return self_inner

                def __exit__(self_inner, exc_type, exc, tb):
                    return False

            return _Tx()

    uid = uuid.uuid4()
    tid = uuid.uuid4()
    test_settings = Settings(
        app_env="test",
        default_tenant_id=tid,
        jwt_secret_key="k" * 32,
        otp_hmac_secret="s" * 32,
        access_token_ttl_minutes=15,
        refresh_token_ttl_days=7,
        otp_ttl_minutes=10,
        otp_max_attempts=5,
        otp_resend_cooldown_seconds=60,
        cookie_secure=False,
        email_otp_provider="console",
        gmail_sender_email="",
        gmail_oauth_client_id="",
        gmail_oauth_client_secret="",
        gmail_oauth_refresh_token="",
        brevo_api_key="",
        brevo_sender_email="",
    )

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_settings_dep] = lambda: test_settings
    app.dependency_overrides[get_db_conn] = lambda: _DummyConn()

    user_token = create_access_token(
        user_id=uid,
        tenant_id=tid,
        username="analyst",
        role="finance_analyst",
        secret_key=test_settings.jwt_secret_key,
        expires_minutes=15,
        portal="user",
    )
    admin_token = create_access_token(
        user_id=uid,
        tenant_id=tid,
        username="rootadmin",
        role="admin",
        secret_key=test_settings.jwt_secret_key,
        expires_minutes=15,
        portal="admin",
    )

    client = TestClient(app)
    client.cookies.set("access_token", admin_token)
    assert client.get("/api/v1/auth/me").status_code == 403

    client.cookies.clear()
    client.cookies.set("admin_access_token", user_token)
    assert client.get("/api/v1/auth/admin/me").status_code == 403


@pytest.mark.parametrize(
    ("overrides", "detail"),
    [
        ({"slug": "bad slug"}, "Slug must"),
        ({"target_view": "unknown"}, "target_view must"),
        ({"allowed_roles": ["unknown"]}, "Select at least one valid role"),
        ({"sql_template": "DELETE FROM fintech_core.transactions WHERE posted_at >= CURRENT_DATE"},
         "SQL example is invalid"),
    ],
)
def test_invalid_studio_examples_return_422(overrides, detail) -> None:
    from app.api.admin_studio_routes import _validate_golden_payload

    payload = {
        "slug": "valid-example",
        "title": "Daily currency",
        "question_pattern": "show currencies",
        "target_view": "bi_views.v_bi_txn_summary",
        "allowed_roles": ["admin"],
        "sql_template": "SELECT currency FROM bi_views.v_bi_txn_summary WHERE posted_at >= CURRENT_DATE LIMIT 10",
        "tags_text": "",
    }
    with pytest.raises(HTTPException) as exc:
        _validate_golden_payload(**(payload | overrides), settings=get_settings())
    assert exc.value.status_code == 422
    assert exc.value.detail.startswith(detail)


def test_golden_sql_studio_validation_rejects_pans_and_accepts_valid_sql() -> None:
    from app.api.admin_studio_routes import _validate_golden_payload

    test_settings = Settings(
        app_env="test",
        default_tenant_id=uuid.uuid4(),
        jwt_secret_key="k" * 32,
        otp_hmac_secret="s" * 32,
        access_token_ttl_minutes=15,
        refresh_token_ttl_days=7,
        otp_ttl_minutes=10,
        otp_max_attempts=5,
        otp_resend_cooldown_seconds=60,
        cookie_secure=False,
        email_otp_provider="console",
        gmail_sender_email="",
        gmail_oauth_client_id="",
        gmail_oauth_client_secret="",
        gmail_oauth_refresh_token="",
        brevo_api_key="",
        brevo_sender_email="",
    )

    with pytest.raises(HTTPException) as exc:
        _validate_golden_payload(
            slug="bad-pan",
            title="Card 4111111111111111 leak",
            question_pattern="test pan",
            target_view="bi_views.v_bi_txn_summary",
            allowed_roles=["admin"],
            sql_template="SELECT currency FROM bi_views.v_bi_txn_summary WHERE posted_at >= CURRENT_DATE LIMIT 10",
            tags_text="",
            settings=test_settings,
        )

    assert exc.value.status_code == 400

    slug, *_rest, norm_sql, _tags = _validate_golden_payload(
        slug="valid-currency-gpv",
        title="Valid Currency Volume",
        question_pattern="settled volume by currency",
        target_view="bi_views.v_bi_txn_summary",
        allowed_roles=["admin", "finance_analyst"],
        sql_template="SELECT currency, SUM(gross_amount_minor) AS gpv FROM bi_views.v_bi_txn_summary WHERE posted_at >= CURRENT_DATE - INTERVAL '30 days' GROUP BY currency LIMIT 20",
        tags_text="currency gpv",
        settings=test_settings,
    )
    assert slug == "valid-currency-gpv"
    assert "bi_views.v_bi_txn_summary" in norm_sql


def test_admin_mail_is_distinct_and_alert_has_no_code():
    from app.auth.admin_security import deliver
    from app.auth.email_templates import blocked_signin_message, otp_message
    from unittest.mock import Mock
    sender = Mock()
    user = Mock(email="operator@example.test", username="Tester")
    deliver(sender, user, "324159", 5)
    fields = sender.send_otp.call_args.kwargs
    assert fields.pop("to_email") == user.email
    message = otp_message(**fields)
    assert "sign-in" in message.subject and "324159" in message.text
    assert "password" in message.text
    alert = blocked_signin_message()
    assert "blocked" in alert.subject and "324159" not in alert.text + alert.html


def test_recovery_mail_is_distinct_and_password_notification_omits_codes():
    from unittest.mock import patch
    from app.auth.email_otp import BrevoRestOtpSender, GmailRestOtpSender

    address = "member@example.test"
    code = "01234567"
    for sender in (BrevoRestOtpSender("", address), GmailRestOtpSender(address, "", "", "")):
        with patch.object(type(sender), "_send") as send:
            sender.send_otp(to_email=address, username="<Member>", otp_code=code,
                            expires_minutes=7, recovery=True)
            message = send.call_args.args[1]
            assert "Reset" in message.subject and code not in message.subject
            assert code in message.text and code in message.html and "7 minutes" in message.text
            assert "<Member>" not in message.html
            sender.send_password_changed(to_email=address)
            alert = send.call_args.args[1]
            assert "Password updated" in alert.subject
            assert code not in alert.text + alert.html and "sessions" in alert.text


def test_workspace_email_templates_keep_the_private_entry_and_codes_out():
    from app.auth.email_templates import workspace_message
    for event in ("invite", "pending", "review", "approved", "suspended", "removed"):
        message = workspace_message(event, "https://workspace.example")
        content = message.html + message.text
        assert "/admin" not in content and "token=" not in content
        if event == "invite":
            assert "48 hours" in message.text and "https://workspace.example/signup" in message.html
        if event == "review":
            assert "Users & Access" in message.text and "https://workspace.example" not in content


@pytest.fixture
def hosted_api(monkeypatch):
    from app.main import create_app

    for name in ("GOOGLE_SIGN_IN_CLIENT_ID", "GOOGLE_SIGN_IN_CLIENT_SECRET", "CORS_ORIGINS"):
        monkeypatch.delenv(name, raising=False)
    for name, value in dict(
        APP_ENV="production", APP_PUBLIC_ORIGIN="https://app.example.test",
        EMAIL_OTP_PROVIDER="brevo", BREVO_API_KEY="synthetic", BREVO_SENDER_EMAIL="sender@example.test",
        JWT_SECRET_KEY="a" * 40, OTP_HMAC_SECRET="b" * 40, LLM_MODE="off",
        DATABASE_URL_RUNTIME="host=db.example.test user=runtime dbname=app sslmode=verify-full",
    ).items():
        monkeypatch.setenv(name, value)
    return create_app


@pytest.mark.parametrize("name,value", [
    ("APP_ENV", ""), ("APP_ENV", "prodution"), ("LLM_MODE", "synthetic_pilot"),
    ("CORS_ORIGINS", "https://elsewhere.example.test"), ("APP_PUBLIC_ORIGIN", "https://localhost"),
    ("APP_PUBLIC_ORIGIN", "https://127.0.0.1"), ("APP_PUBLIC_ORIGIN", "https://bad%00.example.test"),
    ("GOOGLE_SIGN_IN_CLIENT_SECRET", "private-marker"), ("MAX_EXPLAIN_COST", "nan"),
    ("MAX_QUERY_ROWS", "0"), ("STATEMENT_TIMEOUT_MS", "0"), ("MAX_PLAN_ROWS", "-1"),
])
def test_hosted_config_rejected(hosted_api, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError) as caught:
        hosted_api()
    assert "private-marker" not in str(caught.value)


@pytest.mark.parametrize("name,value", [
    ("DATABASE_URL_RUNTIME", ""), ("DATABASE_URL_RUNTIME", "private-marker"),
    ("DATABASE_URL_RUNTIME", "host=db user=runtime dbname=app sslmode=disable"),
    ("DATABASE_URL_RUNTIME", "host=db user=postgres dbname=app sslmode=verify-full"),
    ("DATABASE_URL_RUNTIME", "host=db user=runtime dbname=vaultbi_test_a sslmode=verify-full"),
    ("DATABASE_URL_DIRECT", "private-marker"), ("DATABASE_URL_POOLER", "private-marker"),
])
def test_hosted_startup_rejects_unsafe_database(hosted_api, monkeypatch, name, value):
    from fastapi.testclient import TestClient

    monkeypatch.setenv(name, value)
    with pytest.raises(RuntimeError) as caught, TestClient(hosted_api()):
        pytest.fail("Unsafe deployment started")
    assert "private-marker" not in str(caught.value)


def test_hosted_probes_and_docs(hosted_api, monkeypatch):
    from contextlib import contextmanager
    from unittest.mock import Mock

    import psycopg
    from fastapi.testclient import TestClient

    conn = Mock()

    @contextmanager
    def runtime(pool, timeout):
        assert pool is not None and timeout == 2
        yield conn

    monkeypatch.setattr("app.main.connect_runtime", runtime)
    with TestClient(hosted_api()) as client:
        assert client.get("/docs").status_code == client.get("/openapi.json").status_code == 404
        assert client.get("/livez").json() == {"status": "ok"}
        conn.execute.assert_not_called()
        for row in [None, (True, False), psycopg.OperationalError("private-marker")]:
            conn.execute.return_value.fetchone.side_effect = [row]
            response = client.get("/readyz")
            assert response.status_code == 503 and response.json() == {"status": "unavailable"}
            assert response.headers["cache-control"] == "no-store"
        conn.execute.return_value.fetchone.side_effect = [(True,) * 7]
        assert client.get("/healthz").json() == {"status": "ok"}


def test_production_seeding_disabled(hosted_api, monkeypatch):
    from app.auth import bootstrap
    from app.ingestion import verified_importer

    monkeypatch.setattr(bootstrap, "connect_direct", lambda: pytest.fail("unexpected database access"))
    monkeypatch.setattr(verified_importer, "connect_direct", lambda: pytest.fail("unexpected database access"))
    with pytest.raises(SystemExit):
        bootstrap.main(["--seed-demo", "--email", "admin@example.test"])
    with pytest.raises(RuntimeError, match="Synthetic ingestion"):
        verified_importer.run_verified_ingestion_pipeline()
    with pytest.raises(RuntimeError, match="Synthetic ingestion"):
        verified_importer.seed_synthetic_acquiring_ledger(None, tenant_id=uuid.uuid4())
