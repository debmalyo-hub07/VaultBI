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
        self.workspace = []

    def send_workspace(self, *, to_email, message):
        self.workspace.append((to_email, message))
        return "submitted"

    def send_security_alert(self, *, to_email):
        self.alerts.append(to_email)

    def send_password_changed(self, *, to_email):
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
        recovery: bool = False,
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

    # 4. Verification establishes identity. Only approval unlocks workspace sessions.
    reviewer = TestClient(app)
    assert admin_flow.login(reviewer, admin_flow.login_url, {"identifier": admin_email, "password": password}).status_code == 200
    membership = f"/api/v1/admin/users/{target_user_id}/membership"
    decision = {"action": "approve", "revision": 0, "reason": "Verified pilot member", "password": password}
    assert reviewer.patch(membership, json=decision).status_code == 404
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

    pending_login = client.post("/api/v1/auth/login", json={"identifier": user_email, "password": password})
    assert pending_login.status_code == 403 and "pending" in pending_login.json()["detail"]
    assert "access_token" not in client.cookies and "refresh_token" not in client.cookies
    assert client.get("/api/v1/bi/capabilities").status_code == 401
    assert client.patch(membership, json=decision).status_code in (401, 403)
    assert reviewer.patch(membership, json={**decision, "password": "incorrect"}).status_code == 403
    assert reviewer.patch(membership, json=decision).json() == {"membership": "approved"}
    assert reviewer.patch(membership, json=decision).status_code == 409
    assert reviewer.post("/api/v1/auth/admin/logout").status_code == 200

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
        for table in ("admin_signins", "admin_security_events", "request_budgets", "membership_events"):
            for role in ("bi_readonly_role", "bi_exec_role"):
                assert not db.execute("SELECT has_table_privilege(%s,%s,'SELECT')",
                                      (role, "auth_core." + table)).fetchone()[0]
        assert not db.execute("SELECT has_column_privilege(current_user,'auth_core.users','password_hash','UPDATE')").fetchone()[0]
        assert not db.execute("SELECT has_table_privilege(current_user,'auth_core.admin_security_events','UPDATE')").fetchone()[0]
        for permission in ("UPDATE", "DELETE", "SELECT"):
            assert not db.execute("SELECT has_table_privilege(current_user,'auth_core.membership_events',%s)", (permission,)).fetchone()[0]


@pytest.mark.db
@pytest.mark.runtime
def test_membership_lifecycle_is_tenant_scoped_and_revokes_sessions(admin_pair):
    app, sender, accounts = admin_pair
    admin_id, credentials = accounts[0]
    admin = TestClient(app)
    assert admin_flow.login(admin, admin_flow.login_url, credentials).status_code == 200
    tenant = app.dependency_overrides[get_settings_dep]().default_tenant_id
    name = "member_" + uuid.uuid4().hex[:12]
    login = {"identifier": name, "password": uuid.uuid4().hex}
    with connect_direct() as db:
        def member(label, tenant_id):
            return upsert_verified_user(db, username=label, email=label + "@example.test",
                                        password=login["password"], role="finance_analyst", tenant_id=tenant_id)
        uid = member(name, tenant)
        outsider = member("outside_" + name, uuid.uuid4())

    directory = "/api/v1/admin/users"
    target = f"{directory}/{uid}"
    def change(action, revision, account=uid):
        return admin.patch(f"{directory}/{account}/membership", json={
            "action": action, "revision": revision, "password": credentials["password"], "reason": "Security review",
        })

    assert change("suspend", 0, admin_id).status_code == 403
    assert change("suspend", 0, accounts[1][0]).status_code == 404
    assert change("suspend", 0, outsider).status_code == 404
    user = TestClient(app)
    assert user.post("/api/v1/auth/login", json=login).status_code == 200
    assert user.post(HISTORY, json={}).status_code in (401, 403)
    assert user.patch(target + "/membership", json={"action": "remove", "revision": 0,
                      "password": login["password"], "reason": "Denied"}).status_code in (401, 403)
    approval = {"expected_role": "finance_analyst", "role": "compliance_officer", "password": credentials["password"]}
    challenge = admin.post(target + "/role/approval", json=approval)
    assert challenge.status_code == 201
    proof = {"challenge_id": challenge.json()["challenge_id"], "code": sender.sent[-1][1], "confirmation": "APPROVE"}
    assert change("suspend", 0).json() == {"membership": "suspended"}
    assert user.get("/api/v1/auth/me").status_code == 401
    assert user.post("/api/v1/auth/refresh").status_code == 401
    assert user.post("/api/v1/auth/login", json=login).status_code == 403
    assert admin.get(target + "/dashboard").status_code == 404
    assert admin.post(target + "/role/approval", json=approval).status_code == 404
    assert change("restore", 1).json() == {"membership": "approved"}
    assert change("suspend", 0).status_code == 409
    assert admin.patch(target + "/role", json=proof).status_code == 404
    assert user.get("/api/v1/auth/me").status_code == 401
    assert user.post("/api/v1/auth/login", json=login).json()["user"]["role"] == "finance_analyst"
    assert change("remove", 2).json() == {"membership": "removed"}
    assert user.get("/api/v1/auth/me").status_code == 401
    assert change("restore", 3).status_code == 409
    assert change("reopen", 3).json() == {"membership": "pending"}
    assert user.post("/api/v1/auth/login", json=login).status_code == 403
    assert change("approve", 4).json() == {"membership": "approved"}
    account = user.post("/api/v1/auth/login", json=login).json()["user"]
    assert account["user_id"] == str(uid) and account["role"] == "executive_viewer"
    with connect_direct() as db:
        events = db.execute("""SELECT new_state FROM auth_core.membership_events
                               WHERE target_user_id=%s AND actor_id=%s AND tenant_id=%s ORDER BY revision""",
                            (uid, admin_id, tenant)).fetchall()
        assert [row[0] for row in events] == ["suspended", "approved", "removed", "pending", "approved"]


RECOVER = "/api/v1/auth/recovery"
CONFIRM = RECOVER + "/confirm"
LOGIN = "/api/v1/auth/login"


@pytest.fixture
def recovery_member(admin_pair):
    app, sender, admins = admin_pair
    name = "member_" + uuid.uuid4().hex[:12]
    email = name + "@example.com"
    password = uuid.uuid4().hex
    with connect_direct() as db:
        uid = upsert_verified_user(db, username=name, email=email, password=password, role="finance_analyst",
                                   tenant_id=app.dependency_overrides[get_settings_dep]().default_tenant_id)
    return TestClient(app), sender, uid, email, password


@pytest.mark.db
@pytest.mark.runtime
def test_password_recovery_replaces_code_and_revokes_all_sessions(recovery_member, admin_pair):
    client, sender, uid, email, old = recovery_member
    other = TestClient(admin_pair[0])
    credentials = {"identifier": email, "password": old}
    for browser in (client, other):
        assert browser.post(LOGIN, json=credentials).status_code == 200
    for address in ("missing@example.com", email.upper()):
        response = client.post(RECOVER, json={"email": address})
        assert response.status_code == 202 and response.json() == {"status": "requested"}
    assert len(sender.sent) == 1
    first = sender.sent[-1][1]
    client.post(RECOVER, json={"email": email})
    newest = sender.sent[-1][1]
    new = uuid.uuid4().hex
    body = {"email": email, "code": newest, "new_password": new}
    assert client.post(CONFIRM, json=dict(body, code=first)).status_code == 400
    assert client.post(CONFIRM, json=dict(body, new_password=old)).status_code == 422
    assert client.post(CONFIRM, json=body).status_code == 200
    assert sender.alerts == [email]
    reviewer = TestClient(admin_pair[0])
    assert admin_flow.login(reviewer, admin_flow.login_url, admin_pair[2][0][1]).status_code == 200
    audit = reviewer.post(HISTORY, json={"category": "security", "member_id": str(uid)})
    assert audit.json()["events"][0]["action"] == "Password reset"
    assert newest not in audit.text and new not in audit.text
    assert other.get("/api/v1/auth/me").status_code == 401
    assert client.post("/api/v1/auth/refresh").status_code == 401
    assert client.post(CONFIRM, json=body).status_code == 400
    assert client.post(LOGIN, json=credentials).status_code == 401
    assert client.post(LOGIN, json=dict(credentials, password=new)).json()["user"]["user_id"] == str(uid)
    with connect_direct() as db:
        assert db.execute("SELECT operation FROM auth_core.password_events WHERE user_id=%s", (uid,)).fetchall() == [("reset",)]


@pytest.mark.db
@pytest.mark.runtime
def test_password_recovery_expiry_lockout_and_membership_change(recovery_member):
    client, sender, uid, email, _ = recovery_member
    def request():
        assert client.post(RECOVER, json={"email": email}).status_code == 202
        return {"email": email, "code": sender.sent[-1][1], "new_password": uuid.uuid4().hex}
    body = request()
    bad = str((int(body["code"]) + 1) % 100000000).zfill(8)
    for _ in range(3):
        assert client.post(CONFIRM, json=dict(body, code=bad)).status_code == 400
    assert client.post(CONFIRM, json=body).status_code == 400
    body = request()
    with connect_direct() as db:
        db.execute("UPDATE auth_core.password_recovery SET expires_at=now() WHERE user_id=%s", (uid,))
    assert client.post(CONFIRM, json=body).status_code == 400
    body = request()
    for state in ("suspended", "approved"):
        with connect_direct() as db:
            db.execute("UPDATE auth_core.users SET membership=%s WHERE user_id=%s", (state, uid))
        assert client.post(CONFIRM, json=body).status_code == 400
    for _ in range(3):
        request()
    assert len(sender.sent) == 5


@pytest.mark.db
@pytest.mark.runtime
@pytest.mark.parametrize("admin", [False, True])
def test_password_change_requires_current_password_and_ends_sessions(admin_pair, recovery_member, admin):
    app, sender, admins = admin_pair
    client, _, uid, email, old = recovery_member
    path = "/api/v1/auth/" + ("admin/" if admin else "")
    if admin:
        uid, credentials = admins[0]
        old = credentials["password"]
        email = credentials["identifier"] + "@example.com"
        with connect_direct() as db:
            db.execute("UPDATE auth_core.users SET email=%s WHERE user_id=%s", (email, uid))
    credentials = {"identifier": email, "password": old}
    assert admin_flow.login(client, path+"login", credentials).status_code == 200
    assert client.post(RECOVER, json={"email": email}).status_code == 202
    assert len(sender.sent) == (0 if admin else 1)
    new = uuid.uuid4().hex
    change = path+"profile/password"
    body = {"current_password": old, "new_password": new}
    assert client.post(change, json=dict(body,current_password=new)).status_code == 403
    assert client.post(change, json=dict(body,new_password=old)).status_code == 422
    assert client.post(change, json=body).status_code == 200
    assert client.get(path+"me").status_code == 401
    assert client.post(path+"login", json=credentials).status_code == 401
    assert admin_flow.login(client, path+"login", dict(credentials,password=new)).status_code == 200
    if not admin:
        assert client.post(CONFIRM, json={"email": email, "code": sender.sent[-1][1],
                                          "new_password": uuid.uuid4().hex}).status_code == 400
    assert sender.alerts == [email]


@pytest.mark.db
@pytest.mark.runtime
def test_password_reset_concurrent_redemption(recovery_member, admin_pair):
    from concurrent.futures import ThreadPoolExecutor
    client, sender, uid, email, _ = recovery_member
    client.post(RECOVER, json={"email": email})
    def redeem(_):
        return TestClient(admin_pair[0]).post(CONFIRM, json={
            "email": email, "code": sender.sent[-1][1], "new_password": uuid.uuid4().hex,
        }).status_code
    with ThreadPoolExecutor(max_workers=2) as workers:
        assert sorted(workers.map(redeem, range(2))) == [200, 400]
    assert sender.alerts == [email]


@pytest.mark.db
@pytest.mark.runtime
@pytest.mark.parametrize("condition", ["pending", "suspended", "removed", "disabled", "unverified", "google", "other_workspace"])
def test_ineligible_recovery_is_private(condition, recovery_member):
    client, sender, uid, email, original = recovery_member
    with connect_direct() as db:
        if condition == "disabled":
            db.execute("UPDATE auth_core.users SET is_active=false WHERE user_id=%s", (uid,))
        elif condition == "unverified":
            db.execute("UPDATE auth_core.users SET is_verified=false,verified_at=NULL WHERE user_id=%s", (uid,))
        elif condition == "google":
            db.execute("INSERT INTO auth_core.google_identities(user_id,google_subject) VALUES(%s,%s)", (uid, str(uid)))
            db.execute("UPDATE auth_core.users SET password_hash=NULL WHERE user_id=%s", (uid,))
        elif condition == "other_workspace":
            db.execute("UPDATE auth_core.users SET tenant_id=%s WHERE user_id=%s", (uuid.uuid4(), uid))
        else:
            db.execute("UPDATE auth_core.users SET membership=%s WHERE user_id=%s", (condition, uid))
    response = client.post(RECOVER, json={"email": email})
    assert response.status_code == 202 and response.json() == {"status": "requested"}
    assert not sender.sent
    assert client.post(CONFIRM, json={"email": email, "code": "00000000", "new_password": original}).status_code == 400


@pytest.mark.db
@pytest.mark.runtime
def test_password_delivery_error_keeps_public_response_and_completed_reset(recovery_member, monkeypatch):
    from app.auth.email_otp import EmailDeliveryError
    client, sender, uid, email, original = recovery_member
    def unavailable(**kwargs):
        raise EmailDeliveryError("Synthetic outage")
    with monkeypatch.context() as patch:
        patch.setattr(sender, "send_otp", unavailable)
        response = client.post(RECOVER, json={"email": email})
        assert response.status_code == 202 and response.json() == {"status": "requested"}
    assert client.post(LOGIN, json={"identifier": email, "password": original}).status_code == 200
    client.post(RECOVER, json={"email": email})
    monkeypatch.setattr(sender, "send_password_changed", unavailable)
    new = uuid.uuid4().hex
    assert client.post(CONFIRM, json={"email": email, "code": sender.sent[-1][1], "new_password": new}).status_code == 200
    assert client.post(LOGIN, json={"identifier": email, "password": new}).status_code == 200


INVITES = "/api/v1/admin/workspace-invitations"


@pytest.fixture
def invite_workspace(admin_pair):
    from dataclasses import replace
    app, sender, accounts = admin_pair
    settings = replace(app.dependency_overrides[get_settings_dep](), workspace_invite_only=True,
                       otp_resend_cooldown_seconds=0)
    app.dependency_overrides[get_settings_dep] = lambda: settings
    admin = TestClient(app)
    credentials = accounts[0][1]
    assert admin_flow.login(admin, admin_flow.login_url, credentials).status_code == 200
    name = "invite_" + uuid.uuid4().hex[:12]
    signup = {"username": name, "email": name+"@example.com", "password": uuid.uuid4().hex}
    invite = {"password": credentials["password"], "email": signup["email"]}
    return admin, TestClient(app), sender, signup, invite


@pytest.mark.db
@pytest.mark.runtime
def test_workspace_invitation_recheck_and_review(invite_workspace):
    admin, member, sender, signup, invite = invite_workspace
    register = "/api/v1/auth/signup"
    verify = "/api/v1/auth/verify-otp"
    assert member.get(INVITES).status_code == 401
    assert member.post(register, json=signup).status_code == 403
    assert admin.post(INVITES, json=dict(invite, password="invalid")).status_code == 403
    invitation = admin.post(INVITES, json=invite)
    assert invitation.status_code == 201, invitation.text
    assert sender.workspace[-1][0] == signup["email"] and "/signup" in sender.workspace[-1][1].text
    assert admin.post(INVITES, json=dict(invite,email=signup["email"].upper())).status_code == 409
    assert member.post(register, json=dict(signup,email="elsewhere@example.com")).status_code == 403
    created = member.post(register, json=signup)
    assert created.status_code == 201
    uid = created.json()["user_id"]
    body = {"verification_ref": created.json()["verification_ref"], "otp_code": sender.sent[-1][1]}
    revoke = INVITES+"/"+invitation.json()["id"]+"/revoke"
    assert admin.post(revoke, json={"password": invite["password"]}).status_code == 200
    assert member.post(verify, json=body).status_code == 403
    assert admin.post(INVITES, json=invite).status_code == 201
    assert member.post(verify, json=body).status_code == 200
    assert member.post(verify, json=body).status_code == 400
    assert "access_token" not in member.cookies
    rows = admin.get(INVITES).json()
    assert rows["invite_only"] and [i["status"] for i in rows["invitations"]] == ["accepted", "revoked"]
    assert [m.subject for _,m in sender.workspace[-3:]] == [
        "Workspace approval pending", "Membership review requested", "Membership review requested"]
    assert admin.post(INVITES, json=invite).status_code == 409
    url = f"/api/v1/admin/users/{uid}/membership"
    for revision, (action, title) in enumerate([("approve", "approved"), ("suspend", "suspended"),
                                              ("restore", "approved"), ("remove", "removed"), ("reopen", "pending")]):
        assert admin.patch(url, json={"revision": revision, "action": action, "password": invite["password"],
                                     "reason": "Private review note"}).status_code == 200
        address, message = sender.workspace[-1]
        assert address == signup["email"] and title in message.subject
        assert "Private review note" not in message.text + message.html
    page = admin.post(HISTORY, json={"member_id": uid})
    assert page.status_code == 200 and "no-store" in page.headers["cache-control"]
    entries = page.json()["events"]
    decisions = [e for e in entries if e["category"] == "membership"]
    assert [e["action"] for e in decisions] == ["Reopened", "Removed", "Restored", "Suspended", "Approved"]
    assert all(e["reason"] == "Private review note" and e["actor"] for e in decisions)
    outcomes = [e["current"] for e in entries if e["category"] == "notification"]
    assert outcomes == ["submitted"] * 8


@pytest.mark.db
@pytest.mark.runtime
def test_workspace_invitation_concurrency_expiry_and_google(invite_workspace, admin_pair, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from app.api import google_auth_routes
    from app.auth.google_identity import GoogleIdentity
    from dataclasses import replace
    from urllib.parse import parse_qs, urlsplit
    admin, member, sender, signup, invite = invite_workspace
    app, _, accounts = admin_pair
    other = TestClient(app)
    assert admin_flow.login(other, admin_flow.login_url, accounts[1][1]).status_code == 200
    def send(i):
        return (admin, other)[i].post(INVITES, json=dict(invite,password=accounts[i][1]["password"])).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(send, [0,1])) == [201,409]
    assert len(sender.workspace) == 1
    iid = admin.get(INVITES).json()["invitations"][0]["id"]
    with connect_direct() as db:
        db.execute("UPDATE auth_core.workspace_invitations SET expires_at=now() WHERE invitation_id=%s", (iid,))
    assert member.post("/api/v1/auth/signup", json=signup).status_code == 403
    settings = replace(app.dependency_overrides[get_settings_dep](), google_sign_in_client_id="synthetic",
                       google_sign_in_client_secret=uuid.uuid4().hex)
    app.dependency_overrides[get_settings_dep] = lambda: settings
    identity = GoogleIdentity(str(uuid.uuid4()), signup["email"])
    monkeypatch.setattr(google_auth_routes, "exchange_google_code", lambda *_: identity)
    def google():
        response = member.post("/api/v1/auth/google/start", json={"intent": "signup"})
        state = parse_qs(urlsplit(response.json()["url"]).query)["state"][0]
        return member.post("/api/v1/auth/google/callback", json={"code": "test", "state": state},
                           follow_redirects=False).headers["location"]
    assert google().startswith("/signup?google=")
    assert admin.post(INVITES, json=invite).status_code == 201
    assert google() == "/login?google=pending"
    count = len(sender.workspace)
    assert google() == "/login?google=pending" and len(sender.workspace) == count
    assert [i["status"] for i in admin.get(INVITES).json()["invitations"]] == ["accepted", "expired"]


@pytest.mark.db
@pytest.mark.runtime
def test_member_invitation_scope_issuer_and_mail_failure(invite_workspace, admin_pair, monkeypatch):
    from app.auth.email_otp import EmailDeliveryError
    admin, member, sender, signup, invite = invite_workspace
    def unavailable(**kwargs):
        raise EmailDeliveryError("Synthetic outage")
    monkeypatch.setattr(sender, "send_workspace", unavailable)
    issued = admin.post(INVITES, json=invite)
    assert issued.status_code == 201 and issued.json()["delivery"] == "failed"
    issuer = admin_pair[2][0][0]
    foreign = uuid.uuid4()
    with connect_direct() as db:
        db.execute("INSERT INTO auth_core.workspace_invitations(invitation_id,tenant_id,email,issued_by) VALUES(%s,%s,%s,%s)",
                   (foreign, uuid.uuid4(), "external@example.com", issuer))
        db.execute("UPDATE auth_core.users SET is_active=false WHERE user_id=%s", (issuer,))
        db.execute("UPDATE auth_core.users SET is_active=true WHERE user_id=%s", (issuer,))
    assert member.post("/api/v1/auth/signup", json=signup).status_code == 403
    items = admin.get(INVITES).json()["invitations"]
    assert len(items) == 1 and items[0]["status"] == "revoked"
    assert admin.post(f"{INVITES}/{foreign}/revoke", json={"password": invite["password"]}).status_code == 409


HISTORY = "/api/v1/admin/access-history"


@pytest.mark.db
@pytest.mark.runtime
def test_history_retry_once_and_recheck(invite_workspace, monkeypatch):
    admin, member, sender, signup, invite = invite_workspace
    assert member.post(HISTORY, json={}).status_code == 401
    with monkeypatch.context() as patch:
        patch.setattr(sender, "send_workspace", lambda **kwargs: "failed")
        issued = admin.post(INVITES, json=invite).json()
    page = admin.post(HISTORY, json={"failed_only": True})
    assert invite["email"] not in page.text
    event, = page.json()["events"]
    assert event["recipient"].startswith("i***@")
    endpoint = HISTORY + "/" + event["retry_id"] + "/retry"
    body = {"password": invite["password"]}
    assert admin.post(endpoint, json={"password": "wrong"}).status_code == 403
    assert admin.post(endpoint, json=body).json() == {"delivery": "submitted"}
    assert admin.post(endpoint, json=body).status_code == 409
    assert len(sender.workspace) == 1
    assert admin.post(INVITES+"/"+issued["id"]+"/revoke", json=body).status_code == 200
    assert admin.post(endpoint, json=body).status_code == 409
    rows = admin.post(HISTORY, json={"search": "retry"}).json()["events"]
    assert len(rows) == 1 and rows[0]["current"] == "submitted"


@pytest.mark.db
@pytest.mark.runtime
def test_history_page_boundary_and_tenant(invite_workspace, admin_pair):
    admin = invite_workspace[0]
    actor = admin_pair[2][0][0]
    with connect_direct() as db:
        tenant = db.execute("SELECT tenant_id FROM auth_core.users WHERE user_id=%s", (actor,)).fetchone()[0]
        for i in range(28):
            db.execute("""INSERT INTO auth_core.workspace_invitations(tenant_id,email,issued_by)
                          VALUES(%s,%s,%s)""", (tenant if i < 27 else uuid.uuid4(), f"test{i}@example.com", actor))
    filters = {"category": "invitation", "actor_id": str(actor)}
    first = admin.post(HISTORY, json=filters).json()
    second = admin.post(HISTORY, json=dict(filters, cursor=first["next"])).json()
    assert len(first["events"]) == 25 and second["next"] is None
    assert len({e["id"] for e in first["events"] + second["events"]}) == 27


@pytest.mark.db
@pytest.mark.runtime
def test_history_admin_removal(invite_workspace, admin_pair):
    admin = invite_workspace[0]
    target = str(admin_pair[2][1][0])
    assert admin.post(f"/api/v1/admin/users/{target}/remove-admin-access",
                      json={"password": invite_workspace[-1]["password"]}).status_code == 200
    rows = admin.post(HISTORY, json={"member_id": target}).json()["events"]
    changes = {e["category"]: e for e in rows}
    assert changes["role"]["previous"] == "admin"
    assert changes["role"]["current"] == "executive_viewer"
    assert changes["administrator"]["action"] == "Administrator access removed"
    assert changes["administrator"]["actor_id"] == str(admin_pair[2][0][0])


@pytest.mark.db
@pytest.mark.runtime
def test_history_concurrent_retry_and_obsolete_decision(invite_workspace, admin_pair, recovery_member, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    admin, _, sender, _, invite = invite_workspace
    app, _, accounts = admin_pair
    other = TestClient(app)
    assert admin_flow.login(other, admin_flow.login_url, accounts[1][1]).status_code == 200
    uid = str(recovery_member[2])
    url = f"/api/v1/admin/users/{uid}/membership"
    with monkeypatch.context() as patch:
        patch.setattr(sender, "send_workspace", lambda **kwargs: "failed")
        for revision, action in enumerate(("suspend", "restore", "suspend")):
            response = admin.patch(url, json={"action": action, "revision": revision, "reason": "Synthetic review",
                                              "password": invite["password"]})
            assert response.status_code == 200
    rows = admin.post(HISTORY, json={"member_id": uid, "failed_only": True}).json()["events"]
    assert [e["revision"] for e in rows] == [3, 2, 1]

    def retry(i, row=0):
        path = HISTORY + "/" + rows[row]["retry_id"] + "/retry"
        return (admin, other)[i].post(path, json={"password": accounts[i][1]["password"]}).status_code

    # Same membership state, different revision. Neither stale decision should be resent.
    assert retry(0, 2) == retry(0, 1) == 409
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(retry, (0, 1))) == [200, 409]
    assert len(sender.workspace) == 1 and sender.workspace[0][0] == recovery_member[3]
