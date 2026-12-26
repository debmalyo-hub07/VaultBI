"""Live Neon PostgreSQL 18 Phase 2 integration tests: signup, OTP lockout, HttpOnly JWT, RBAC & admin audit."""

from __future__ import annotations

import uuid

import psycopg
import admin_flow
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from app.api.auth_routes import get_otp_sender_dep, get_settings_dep, router
from app.auth.bootstrap import upsert_verified_user
from app.auth.security import decode_access_token
from app.auth.service import AuthServiceError
from app.config import Settings
from app.db.connection import connect_direct
from app.db.migrate import apply_migrations

class _RecordingOtpSender:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []
        self.invitations = []
        self.alerts = []

    def send_security_alert(self, *, to_email):
        self.alerts.append(to_email)

    def send_admin_invitation(self, *, to_email: str, link: str) -> None:
        self.invitations.append((to_email, link))

    def send_otp(
        self,
        *,
        to_email: str,
        username: str,
        otp_code: str,
        expires_minutes: int,
        role_change: bool = False,
    ) -> str:
        self.sent.append((to_email, otp_code))
        return f"test:{to_email}"


@pytest.mark.db
@pytest.mark.runtime
def test_signup_otp_lockout_login_rbac_and_admin_promotion_on_neon() -> None:
    with connect_direct() as conn:
        apply_migrations(conn)

    test_tenant = uuid.uuid4()
    test_settings = Settings(
        app_env="test",
        default_tenant_id=test_tenant,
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
    )
    recorder = _RecordingOtpSender()

    app = FastAPI()
    app.include_router(router)

    @app.exception_handler(AuthServiceError)
    async def auth_error(_request, error):
        return JSONResponse(status_code=error.status_code, content={"detail": error.detail})

    app.dependency_overrides[get_settings_dep] = lambda: test_settings
    app.dependency_overrides[get_otp_sender_dep] = lambda: recorder

    suffix = uuid.uuid4().hex[:8]
    user_name = f"analyst_{suffix}"
    user_email = f"{user_name}@example.com"
    admin_name = f"admin_{suffix}"
    admin_email = f"{admin_name}@example.com"
    password = "StrongFintechPass!2026"

    client = TestClient(app)

    # Fresh isolated tenant reports admin_exists == False even when other tenants have admins
    assert client.get("/api/v1/auth/admin/status").json()["admin_exists"] is False

    with connect_direct() as conn:
        upsert_verified_user(
            conn,
            username=admin_name,
            email=admin_email,
            password=password,
            role="admin",
            tenant_id=test_tenant,
        )

    # 1. Public signup assigns least-privilege `executive_viewer` and dispatches 1-time OTP
    res_signup = client.post(
        "/api/v1/auth/signup",
        json={"username": user_name, "email": user_email, "password": password},
    )
    assert res_signup.status_code == 201, res_signup.text
    signup_body = res_signup.json()
    assert signup_body["role"] == "executive_viewer"
    assert signup_body["is_verified"] is False
    target_user_id = signup_body["user_id"]
    assert len(recorder.sent) == 1
    first_otp = recorder.sent[0][1]

    # 2. Unverified login is blocked (403)
    res_unverified = client.post(
        "/api/v1/auth/login",
        json={"identifier": user_name, "password": password},
    )
    assert res_unverified.status_code == 403

    # 3. 5 wrong OTP guesses trigger 423 lockout
    for attempt in range(5):
        bad = client.post(
            "/api/v1/auth/verify-otp",
            json={"email": user_email, "otp_code": "000000" if first_otp != "000000" else "999999"},
        )
        assert bad.status_code == (423 if attempt == 4 else 400)

    # Even the old OTP is now locked out -> resend issues fresh OTP
    res_locked = client.post(
        "/api/v1/auth/verify-otp",
        json={"email": user_email, "otp_code": first_otp},
    )
    assert res_locked.status_code == 423

    res_resend = client.post("/api/v1/auth/resend-otp", json={"email": user_email})
    assert res_resend.status_code == 200
    assert res_resend.json() == {"status": "requested"}
    unknown = client.post("/api/v1/auth/resend-otp", json={"email": f"unknown_{suffix}@example.com"})
    assert unknown.status_code == 200 and unknown.json() == res_resend.json()
    second_otp = recorder.sent[-1][1]

    # 4. Verify fresh OTP -> login succeeds with persistent HttpOnly cookies
    res_verify = client.post(
        "/api/v1/auth/verify-otp",
        json={"verification_ref": signup_body["verification_ref"], "otp_code": second_otp},
    )
    assert res_verify.status_code == 200
    assert res_verify.json() == {"status": "verified"}
    repeated_verification = client.post(
        "/api/v1/auth/verify-otp", json={"email": user_email, "otp_code": second_otp},
    )
    assert repeated_verification.status_code == 400

    res_login = client.post(
        "/api/v1/auth/login",
        json={"identifier": user_email, "password": password},
    )
    assert res_login.status_code == 200
    set_cookie_header = " ".join(res_login.headers.get_list("set-cookie"))
    assert "HttpOnly" in set_cookie_header or "httponly" in set_cookie_header.lower()
    saved_access_cookie = client.cookies.get("access_token")
    assert saved_access_cookie
    saved_refresh_cookie = client.cookies.get("refresh_token")
    assert saved_refresh_cookie
    access_claims = decode_access_token(saved_access_cookie, secret_key=test_settings.jwt_secret_key)
    assert access_claims["exp"] - access_claims["iat"] <= 900

    # Attempting to log into the same portal while active session exists returns 409 Conflict
    res_active_conflict = client.post(
        "/api/v1/auth/login",
        json={"identifier": user_email, "password": password},
    )
    assert res_active_conflict.status_code == 409
    assert client.post("/api/v1/auth/admin/login", json={
        "identifier": admin_name, "password": password,
    }).status_code == 409
    profile = client.patch("/api/v1/auth/profile", json={"display_name": "Finance Test", "role": "admin"})
    assert profile.status_code == 200
    assert profile.json()["display_name"] == "Finance Test"
    assert profile.json()["role"] == "executive_viewer"

    # 5. Executive viewer capabilities are strictly scoped and cannot promote roles or use admin portal
    res_caps = client.get("/api/v1/bi/capabilities")
    assert res_caps.status_code == 200
    assert res_caps.json()["db_role"] == "bi_exec_role"
    assert res_caps.json()["allowed_views"] == ["bi_views.v_bi_exec_kpis"]
    assert res_caps.json()["can_export_csv"] is False

    res_forbidden = client.patch(
        f"/api/v1/admin/users/{target_user_id}/role",
        json={"challenge_id": str(uuid.uuid4()), "code": "000000", "confirmation": "APPROVE"},
    )
    assert res_forbidden.status_code in (401, 403)

    # 6. Refresh rotates session, logout immediately revokes even previously issued access JWT
    res_refresh = client.post("/api/v1/auth/refresh")
    assert res_refresh.status_code == 200
    assert client.cookies.get("refresh_token") != saved_refresh_cookie
    stale_refresh_client = TestClient(app)
    assert stale_refresh_client.post(
        "/api/v1/auth/refresh", headers={"Cookie": f"refresh_token={saved_refresh_cookie}"},
    ).status_code == 200
    assert client.cookies.get("refresh_token") == stale_refresh_client.cookies.get("refresh_token")
    with connect_direct() as operator, operator.transaction():
        operator.execute(
            "UPDATE auth_core.refresh_sessions SET previous_token_until = now() - interval '1 second' WHERE session_id = %s",
            (uuid.UUID(access_claims["sid"]),),
        )
    expired_refresh_client = TestClient(app)
    assert expired_refresh_client.post(
        "/api/v1/auth/refresh", headers={"Cookie": f"refresh_token={saved_refresh_cookie}"},
    ).status_code == 401
    res_logout = client.post("/api/v1/auth/logout")
    assert res_logout.status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 401

    revoked_client = TestClient(app)
    revoked_client.cookies.set("access_token", saved_access_cookie)
    assert revoked_client.get("/api/v1/auth/me").status_code == 401

    # 7. Admin cannot log in through User Portal, and /admin/setup is locked once an Admin exists
    admin_client = TestClient(app)
    assert (
        admin_client.post(
            "/api/v1/auth/login",
            json={"identifier": admin_name, "password": password},
        ).status_code
        == 403
    )
    assert admin_client.get("/api/v1/auth/admin/status").json()["admin_exists"] is True
    assert (
        admin_client.post(
            "/api/v1/auth/admin/setup",
            json={"username": f"extra_{suffix}", "email": f"extra_{suffix}@example.com", "password": password},
        ).status_code
        == 403
    )

    assert (
        admin_flow.login(admin_client, "/api/v1/auth/admin/login", {"identifier": admin_name, "password": password}).status_code
        == 200
    )
    security = "/api/v1/auth/admin/security"
    assert admin_client.get(security).json()["sessions"][0]["current"]
    probe = TestClient(app)
    admin_flow.prepare(probe)
    credentials = {"identifier": admin_name, "password": password}
    def begin():
        return admin_flow.proof(probe.post(admin_flow.login_url, json=credentials))
    def verify(proof):
        return probe.post(admin_flow.verify_url, json=proof).status_code
    first = begin()
    assert probe.get("/api/v1/auth/admin/me").status_code == 401
    second = begin()
    assert verify(first) == 401
    assert TestClient(app).post(admin_flow.verify_url, json=second).status_code == 401
    wrong = "000000" if second["code"] != "000000" else "111111"
    for _ in range(test_settings.otp_max_attempts):
        assert verify({**second, "code": wrong}) == 401
    assert verify(second) == 401
    assert recorder.alerts == [admin_email]
    expired = begin()
    with connect_direct() as owner:
        owner.execute("UPDATE auth_core.admin_signins SET expires_at=now() WHERE challenge_id=%s",
                      (expired["challenge_id"],))
    assert verify(expired) == 401
    fresh = begin()
    assert verify(fresh) == 200
    replay = TestClient(app)
    replay.cookies.set("vaultbi_browser", probe.cookies.get("vaultbi_browser"))
    assert replay.post(admin_flow.verify_url, json=fresh).status_code == 401
    overview = admin_client.get(security).json()
    other = next(s for s in overview["sessions"] if not s["current"])
    assert any(e["event"] == "Sign-in code rejected" for e in overview["events"])
    assert admin_client.post(security + "/revoke", json={"password": "wrong"}).status_code == 403
    assert admin_client.post(security + "/revoke", json={"password": password, "session_id": other["id"]}).json() == {"revoked": 1}
    assert probe.get("/api/v1/auth/admin/me").status_code == 401
    assert probe.post("/api/v1/auth/admin/refresh").status_code == 401
    pending = TestClient(app)
    admin_flow.prepare(pending)
    unfinished = admin_flow.proof(pending.post(admin_flow.login_url, json=credentials))
    assert admin_client.post(security + "/revoke", json={"password": password}).json() == {"revoked": 0}
    assert pending.post(admin_flow.verify_url, json=unfinished).status_code == 401
    admin_me = admin_client.get("/api/v1/auth/admin/me").json()
    assert client.post(
        "/api/v1/auth/login", json={"identifier": user_name, "password": password},
    ).status_code == 200
    role_path = f"/api/v1/admin/users/{target_user_id}/role"
    approval = {"expected_role": "executive_viewer", "role": "finance_analyst", "password": password}
    assert admin_client.patch(role_path, json={"role": "finance_analyst"}).status_code == 422
    assert admin_client.post(f"{role_path}/approval", json={**approval, "role": "admin"}).status_code == 422
    assert admin_client.post(
        f"/api/v1/admin/users/{admin_me['user_id']}/role/approval", json=approval,
    ).status_code == 422
    assert admin_client.post(f"{role_path}/approval", json={**approval, "password": "invalid password"}).status_code == 403
    challenge = admin_client.post(f"{role_path}/approval", json=approval)
    assert challenge.status_code == 201, challenge.text
    assert recorder.sent[-1][0] == admin_email
    assert admin_client.post(f"{role_path}/approval", json=approval).status_code == 429
    role_code = recorder.sent[-1][1]
    proof = {"challenge_id": challenge.json()["challenge_id"], "code": role_code, "confirmation": "APPROVE"}
    wrong_code = "000000" if role_code != "000000" else "999999"
    for _ in range(5):
        assert admin_client.patch(role_path, json={**proof, "code": wrong_code}).status_code == 422
    assert admin_client.patch(role_path, json=proof).status_code == 410

    def age_code(challenge_id: str) -> None:
        with connect_direct() as operator, operator.transaction():
            operator.execute(
                """UPDATE auth_core.role_change_approvals
                   SET issued_at = now() - interval '6 minutes', expires_at = now() - interval '1 minute'
                   WHERE challenge_id = %s""",
                (uuid.UUID(challenge_id),),
            )

    age_code(proof["challenge_id"])
    expiring_challenge = admin_client.post(f"{role_path}/approval", json=approval)
    assert expiring_challenge.status_code == 201
    expiring_proof = {
        "challenge_id": expiring_challenge.json()["challenge_id"], "code": recorder.sent[-1][1], "confirmation": "APPROVE",
    }
    age_code(expiring_proof["challenge_id"])
    assert admin_client.patch(role_path, json=expiring_proof).status_code == 410

    fresh_challenge = admin_client.post(f"{role_path}/approval", json=approval)
    assert fresh_challenge.status_code == 201
    proof = {"challenge_id": fresh_challenge.json()["challenge_id"], "code": recorder.sent[-1][1], "confirmation": "APPROVE"}
    second_admin_session = TestClient(app)
    assert admin_flow.login(second_admin_session, "/api/v1/auth/admin/login", {"identifier": admin_email, "password": password}).status_code == 200
    assert second_admin_session.patch(role_path, json=proof).status_code == 410
    assert admin_client.patch(role_path, json={"challenge_id": proof["challenge_id"], "code": proof["code"]}).status_code == 422
    assert admin_client.patch(role_path, json={**proof, "confirmation": "approve"}).status_code == 422
    assert client.get("/api/v1/auth/me").json()["role"] == "executive_viewer"

    res_promote = admin_client.patch(role_path, json=proof)
    assert res_promote.status_code == 200
    assert res_promote.json()["user"]["role"] == "finance_analyst"
    assert admin_client.patch(role_path, json=proof).status_code == 410
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.post("/api/v1/auth/refresh").status_code == 401

    # Admin inspects target user's user-wise BI dashboard
    res_dash = admin_client.get(f"/api/v1/admin/users/{target_user_id}/dashboard")
    assert res_dash.status_code == 200
    dash_body = res_dash.json()
    assert dash_body["user"]["role"] == "finance_analyst"
    assert "overview" in dash_body
    assert "recent_threads" in dash_body
    assert "recent_audit_runs" in dash_body

    # Re-login as promoted user -> capabilities immediately reflect finance_analyst
    assert client.post(
        "/api/v1/auth/login",
        json={"identifier": user_name, "password": password},
    ).status_code == 200
    new_caps = client.get("/api/v1/bi/capabilities").json()
    assert new_caps["db_role"] == "bi_finance_role"
    assert "bi_views.v_bi_ledger_postings" in new_caps["allowed_views"]
    assert new_caps["can_export_csv"] is True

    client.cookies.set("admin_access_token", admin_client.cookies.get("admin_access_token"))
    client.cookies.set("admin_refresh_token", admin_client.cookies.get("admin_refresh_token"))
    user_access = decode_access_token(client.cookies.get("access_token"), secret_key=test_settings.jwt_secret_key)
    with connect_direct() as operator, operator.transaction():
        operator.execute(
            "UPDATE auth_core.refresh_sessions SET last_seen_at = now() - interval '31 minutes' WHERE session_id = %s",
            (uuid.UUID(user_access["sid"]),),
        )
    assert client.get("/api/v1/auth/me").status_code == 403
    assert client.post("/api/v1/auth/refresh").status_code == 403
    assert client.get("/api/v1/auth/admin/me").status_code == 200
    client.cookies.delete("admin_access_token")
    client.cookies.delete("admin_refresh_token")
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.post("/api/v1/auth/refresh").status_code == 401

    # Only authorized admins can issue, revoke, or resend invitations.
    invitations = "/api/v1/admin/invitations"
    details = "/api/v1/auth/admin-invitation/details"
    accept = "/api/v1/auth/admin-invitation/accept"
    recipient = TestClient(app)
    issue = {"target_user_id": target_user_id, "reason": "Synthetic access review", "password": password}
    assert recipient.post(invitations, json=issue).status_code == 401
    assert admin_client.post(invitations, json={**issue, "password": "wrong"}).status_code == 403
    with connect_direct() as conn:
        outsider_id = upsert_verified_user(
            conn, username=f"outsider_{suffix}", email=f"outsider_{suffix}@example.com",
            password=password, role="executive_viewer", tenant_id=uuid.uuid4(),
        )
    assert admin_client.post(invitations, json={**issue, "target_user_id": str(outsider_id)}).status_code == 422
    sent = admin_client.post(invitations, json=issue)
    assert sent.status_code == 201, sent.text
    assert recorder.invitations[-1][0] == user_email
    assert recorder.invitations[-1][1].startswith(test_settings.app_public_origin + "/join#")
    first_invite = recorder.invitations[-1][1].partition("#")[2]
    assert recipient.post(details, json={"token": first_invite}).json() == {"existing_account": True}
    assert recipient.post(accept, json={"token": first_invite, "password": "wrong"}).status_code == 403
    invitation_id = sent.json()["id"]
    assert admin_client.post(f"{invitations}/{invitation_id}/revoke", json={"password": password}).status_code == 200
    assert recipient.post(accept, json={"token": first_invite, "password": password}).status_code == 400
    resent = admin_client.post(f"{invitations}/{invitation_id}/resend", json={"password": password})
    assert resent.status_code == 201
    second_invite = recorder.invitations[-1][1].partition("#")[2]
    assert second_invite != first_invite
    assert recipient.post(accept, json={"token": second_invite, "password": password}).status_code == 200
    assert recipient.post(accept, json={"token": second_invite, "password": password}).status_code == 400
    assert admin_flow.login(recipient, "/api/v1/auth/admin/login", {"identifier": user_name, "password": password}).status_code == 200

    new_email = f"invited_{suffix}@example.com"
    new_account = admin_client.post(invitations, json={
        "email": new_email, "display_name": "Invited Admin", "reason": "Test a new administrator", "password": password,
    })
    assert new_account.status_code == 201, new_account.text
    new_invite = recorder.invitations[-1][1].partition("#")[2]
    new_recipient = TestClient(app)
    assert new_recipient.post(details, json={"token": new_invite}).json() == {"existing_account": False}
    assert new_recipient.post(accept, json={
        "token": new_invite, "username": f"invited_{suffix}", "password": password,
    }).status_code == 200
    assert admin_flow.login(new_recipient, "/api/v1/auth/admin/login", {"identifier": new_email, "password": password}).status_code == 200
    assert new_recipient.get("/api/v1/auth/admin/profile").json()["display_name"] == "Invited Admin"
    assert admin_client.post(
        f"/api/v1/admin/users/{target_user_id}/remove-admin-access", json={"password": password},
    ).status_code == 200
    assert recipient.get("/api/v1/auth/admin/me").status_code == 401

    expiring = admin_client.post(invitations, json={
        "email": f"expired_{suffix}@example.com", "reason": "Test expiry", "password": password,
    })
    expiring_token = recorder.invitations[-1][1].partition("#")[2]
    with connect_direct() as operator, operator.transaction():
        operator.execute("UPDATE auth_core.admin_invitations SET expires_at = now() WHERE invitation_id = %s", (
            uuid.UUID(expiring.json()["id"]),
        ))
    assert TestClient(app).post(details, json={"token": expiring_token}).status_code == 400

    # 8. BI DB roles are strictly blocked from auth_core tables, and role_change_audit has entry
    with connect_direct() as conn:
        audit_count = conn.execute(
            """
            SELECT COUNT(*) FROM auth_core.role_change_audit
            WHERE tenant_id = %s AND target_user_id = %s AND old_role = 'executive_viewer' AND new_role = 'finance_analyst'
            """,
            (test_tenant, uuid.UUID(target_user_id)),
        ).fetchone()[0]
        assert audit_count == 1

        for db_role in ("bi_readonly_role", "bi_exec_role"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():
                    conn.execute(f"SET LOCAL ROLE {db_role}")
                    conn.execute("SELECT 1 FROM auth_core.users LIMIT 1")


    # Operator recovery is tenant-bound and does not create or promote accounts.
    from app.auth.recover_admin import recover
    operator_id = uuid.UUID(admin_me["user_id"])
    pending = TestClient(app)
    admin_flow.prepare(pending)
    current = admin_flow.proof(pending.post(admin_flow.login_url, json=credentials))
    replacement = uuid.uuid4().hex
    with connect_direct() as owner:
        with pytest.raises(ValueError):
            recover(owner, uuid.uuid4(), operator_id, replacement)
        with pytest.raises(ValueError):
            recover(owner, test_tenant, uuid.UUID(target_user_id), replacement)
        recover(owner, test_tenant, operator_id, replacement)
    assert admin_client.get(security).status_code == 401
    assert pending.post(admin_flow.verify_url, json=current).status_code == 401
    assert pending.post(admin_flow.login_url, json=credentials).status_code == 401
    assert admin_flow.login(pending, admin_flow.login_url, {"identifier": admin_email, "password": replacement}).status_code == 200


@pytest.mark.db
@pytest.mark.runtime
def test_shared_budget_across_concurrent_runtime_connections():
    from concurrent.futures import ThreadPoolExecutor
    from app.auth.admin_security import reserve_shared
    from app.db.connection import connect_runtime

    key = uuid.uuid4().hex
    def reserve(_):
        with connect_runtime() as conn:
            return reserve_shared(conn, key, 5, 600)
    with ThreadPoolExecutor(max_workers=6) as workers:
        results = list(workers.map(reserve, range(12)))
    assert results.count(0) == 5
    assert all(0 <= result <= 600 for result in results)
    with connect_direct() as owner:
        owner.execute("UPDATE auth_core.request_budgets SET expires_at=now() WHERE key_hash=%s", (key,))
    assert reserve(0) == 0


@pytest.fixture
def admin_pair():
    from dataclasses import replace
    from app.config import get_settings
    from app.main import create_app

    tenant = uuid.uuid4()
    settings = replace(get_settings(), default_tenant_id=tenant, cookie_secure=False, otp_max_attempts=3)
    app = create_app()
    sender = _RecordingOtpSender()
    app.dependency_overrides[get_settings_dep] = lambda: settings
    app.dependency_overrides[get_otp_sender_dep] = lambda: sender
    accounts = []
    with connect_direct() as db:
        for _ in range(2):
            name = "operator_" + uuid.uuid4().hex[:12]
            password = uuid.uuid4().hex
            uid = upsert_verified_user(db, username=name, email=name + "@example.test", password=password,
                                       role="admin", tenant_id=tenant)
            accounts.append((uid, {"identifier": name, "password": password}))
    return app, sender, accounts


@pytest.mark.db
@pytest.mark.runtime
@pytest.mark.parametrize("field", ["admin_allowed", "is_active", "is_verified"])
def test_restoring_admin_account_never_reactivates_pending_codes(admin_pair, field):
    from psycopg import sql
    app, _, accounts = admin_pair
    uid, credentials = accounts[0]
    client = TestClient(app)
    admin_flow.prepare(client)
    proof = admin_flow.proof(client.post(admin_flow.login_url, json=credentials))
    with connect_direct() as db:
        for flag in (False, True):
            db.execute(sql.SQL("UPDATE auth_core.users SET {}=%s WHERE user_id=%s").format(sql.Identifier(field)),
                       (flag, uid))
    assert client.post(admin_flow.verify_url, json=proof).status_code == 401
    assert admin_flow.login(client, admin_flow.login_url, credentials).status_code == 200


@pytest.mark.db
@pytest.mark.runtime
def test_simultaneous_redemption_creates_exactly_one_session(admin_pair):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    app, _, accounts = admin_pair
    uid, credentials = accounts[0]
    client = TestClient(app)
    admin_flow.prepare(client)
    proof = admin_flow.proof(client.post(admin_flow.login_url, json=credentials))
    binding = client.cookies.get("vaultbi_browser")
    other = TestClient(app)
    admin_flow.prepare(other)
    assert other.post(admin_flow.verify_url, json=proof).status_code == 401
    barrier = Barrier(6)
    def redeem(_):
        attempt = TestClient(app)
        attempt.cookies.set("vaultbi_browser", binding)
        barrier.wait(timeout=15)
        return attempt.post(admin_flow.verify_url, json=proof).status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(redeem, range(6)))
    assert sorted(results) == [200] + [401] * 5
    with connect_direct() as db:
        assert db.execute("SELECT count(*) FROM auth_core.refresh_sessions WHERE user_id=%s", (uid,)).fetchone()[0] == 1


@pytest.mark.db
@pytest.mark.runtime
def test_revocation_is_account_scoped_and_preserves_current_session(admin_pair):
    app, _, accounts = admin_pair
    first, other = TestClient(app), TestClient(app)
    for client, (_, credentials) in zip((first, other), accounts):
        assert admin_flow.login(client, admin_flow.login_url, credentials).status_code == 200
    path = "/api/v1/auth/admin/security"
    own = first.get(path).json()["sessions"][0]["id"]
    foreign = other.get(path).json()["sessions"][0]["id"]
    assert own != foreign
    for sid in (own, foreign, str(uuid.uuid4()), None):
        response = first.post(path + "/revoke", json={"session_id": sid, "password": accounts[0][1]["password"]})
        assert response.json() == {"revoked": 0}
    assert first.get(path).status_code == other.get(path).status_code == 200
    assert foreign not in first.get(path).text
    assert own not in other.get(path).text


@pytest.mark.db
@pytest.mark.runtime
def test_notification_failure_does_not_undo_challenge_lock(admin_pair, monkeypatch):
    from app.auth.email_otp import EmailDeliveryError
    app, sender, accounts = admin_pair
    _, credentials = accounts[0]
    client = TestClient(app)
    admin_flow.prepare(client)
    proof = admin_flow.proof(client.post(admin_flow.login_url, json=credentials))
    def unavailable(**kwargs):
        raise EmailDeliveryError("synthetic private failure")
    monkeypatch.setattr(sender, "send_security_alert", unavailable)
    wrong = "111111" if proof["code"] != "111111" else "222222"
    for _ in range(3):
        result = client.post(admin_flow.verify_url, json={**proof, "code": wrong})
        assert result.status_code == 401 and "synthetic private failure" not in result.text
    assert client.post(admin_flow.verify_url, json=proof).status_code == 401
    assert admin_flow.login(client, admin_flow.login_url, credentials).status_code == 200
    history = client.get("/api/v1/auth/admin/security").json()["events"]
    assert sum(item["event"] == "Security alert delivery failed" for item in history) == 1


@pytest.mark.db
@pytest.mark.runtime
def test_security_migration_runtime_permissions_and_health():
    from app.db.connection import connect_runtime
    from app.main import create_app
    assert TestClient(create_app()).get("/healthz").status_code == 200
    with connect_runtime() as db:
        for table in ("admin_signins", "admin_security_events", "request_budgets"):
            for role in ("bi_readonly_role", "bi_exec_role"):
                assert not db.execute("SELECT has_table_privilege(%s,%s,'SELECT')",
                                      (role, "auth_core." + table)).fetchone()[0]
        assert not db.execute("SELECT has_column_privilege(current_user,'auth_core.users','password_hash','UPDATE')").fetchone()[0]
        assert not db.execute("SELECT has_table_privilege(current_user,'auth_core.admin_security_events','UPDATE')").fetchone()[0]
