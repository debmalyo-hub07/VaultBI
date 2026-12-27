"""Verify Google sign-in through the auth API on an isolated database."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
import uuid

from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
import httpx
import jwt
import admin_flow
import pytest

from app.api import google_auth_routes
from app.auth import google_identity
from app.auth.bootstrap import upsert_verified_user
from app.auth.google_identity import GoogleIdentity
from app.auth.service import AuthServiceError
from app.config import get_settings
from app.db.connection import connect_direct
from app.main import create_app


AUTH = "/api/v1/auth"
GOOGLE = AUTH + "/google"
PASSWORD = "Synthetic-VaultBI-pilot-419"


@pytest.fixture
def google_settings(monkeypatch):
    monkeypatch.setenv("GOOGLE_SIGN_IN_CLIENT_ID", "synthetic-google-client")
    monkeypatch.setenv("GOOGLE_SIGN_IN_CLIENT_SECRET", "synthetic-google-secret")
    monkeypatch.setenv("DEFAULT_TENANT_ID", str(uuid.uuid4()))
    monkeypatch.setenv("APP_PUBLIC_ORIGIN", "http://localhost:3000")
    return get_settings()


@pytest.fixture(params=["localhost", "codespaces"])
def google_client(request, monkeypatch, google_settings):
    """Model the API transport independently from the browser's OAuth redirect URI."""
    secure = request.param == "codespaces"
    monkeypatch.setenv("CODESPACES", "true" if secure else "false")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    assert get_settings().cookie_secure is secure
    origin = "https://testserver" if secure else "http://testserver"
    with TestClient(create_app(), base_url=origin) as client:
        yield client


def begin(client, intent, **body):
    response = client.post(GOOGLE + "/start", json={"intent": intent, **body})
    assert response.status_code == 200
    proof, = (cookie for cookie in client.cookies.jar if cookie.name == "vaultbi_google_oauth")
    assert proof.secure == (client.base_url.scheme == "https")
    assert proof.has_nonstandard_attr("HttpOnly")
    url = urlsplit(response.json()["url"])
    assert url.netloc == "accounts.google.com"
    query = parse_qs(url.query)
    assert query["scope"] == ["openid email"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["redirect_uri"] == ["http://localhost:3000/api/proxy/auth/google/callback"]
    return query["state"][0]


def callback(client, state, code="accepted"):
    response = client.post(GOOGLE + "/callback", json={"state": state, "code": code}, follow_redirects=False)
    assert response.status_code == 303
    return response.headers["location"]


def test_google_exchange_checks_the_signed_id_token_and_nonce(monkeypatch, google_settings):
    signing_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.now(timezone.utc)
    claims = {
        "iss": "https://accounts.google.com", "aud": google_settings.google_sign_in_client_id,
        "sub": "synthetic-subject", "email": "Pilot@gmail.com", "email_verified": True,
        "iat": now, "exp": now + timedelta(minutes=5), "nonce": "synthetic-nonce",
    }
    token = jwt.encode(claims, signing_key, algorithm="RS256")

    def post(url, **kwargs):
        assert url == "https://oauth2.googleapis.com/token"
        assert kwargs["data"]["code_verifier"] == "synthetic-verifier"
        return httpx.Response(200, json={"id_token": token}, request=httpx.Request("POST", url))

    monkeypatch.setattr(google_identity.httpx, "post", post)
    monkeypatch.setattr(google_identity._GOOGLE_KEYS, "get_signing_key_from_jwt", lambda _: SimpleNamespace(key=signing_key.public_key()))
    assert google_identity.exchange_google_code(google_settings, "code", "synthetic-verifier", "synthetic-nonce") == GoogleIdentity(
        "synthetic-subject", "pilot@gmail.com",
    )
    for change in ({"nonce": "other"}, {"aud": "another-client"}, {"email_verified": False}, {"exp": now - timedelta(seconds=1)}):
        token = jwt.encode({**claims, **change}, signing_key, algorithm="RS256")
        with pytest.raises(AuthServiceError):
            google_identity.exchange_google_code(google_settings, "code", "synthetic-verifier", "synthetic-nonce")


@pytest.mark.db
@pytest.mark.runtime
def test_password_user_links_google_without_creating_another_account(monkeypatch, google_settings, google_client):
    tag = uuid.uuid4().hex[:10]
    email = f"finance-{tag}@gmail.com"
    with connect_direct() as conn:
        upsert_verified_user(conn, username=f"finance_{tag}", email=email, password=PASSWORD,
                             role="finance_analyst", tenant_id=google_settings.default_tenant_id)

    exchanges = []

    def exchange(_settings, code, _verifier, _nonce):
        exchanges.append(code)
        return GoogleIdentity(f"finance-{tag}", email if code == "accepted" else f"other-{tag}@gmail.com")

    monkeypatch.setattr(google_auth_routes, "exchange_google_code", exchange)
    client = google_client
    if client.base_url.scheme == "https":
        state = begin(client, "signup")
        insecure = client.post("http://testserver" + GOOGLE + "/callback",
                               json={"state": state, "code": "accepted"}, follow_redirects=False)
        assert insecure.status_code == 303 and insecure.headers["location"] == "/login?google=failed"
        assert exchanges == []

    original_state = begin(client, "signup")
    assert callback(client, original_state + "bad") == "/login?google=failed"
    assert callback(client, original_state) == "/login?google=failed"
    assert exchanges == []
    assert callback(client, begin(client, "signup")) == "/signup?google=account"

    login = client.post(AUTH + "/login", json={"identifier": email, "password": PASSWORD})
    assert login.status_code == 200
    old_user = login.json()["user"]
    assert client.post(GOOGLE + "/start", json={"intent": "link", "current_password": "wrong"}).status_code == 403
    assert callback(client, begin(client, "link", current_password=PASSWORD), "other") == "/profile?google=failed"
    assert callback(client, begin(client, "link", current_password=PASSWORD)) == "/profile?google=linked"
    assert client.get(GOOGLE + "/account").json()["linked"] is True
    assert client.post(AUTH + "/logout").status_code == 200
    assert callback(client, begin(client, "login")) == "/workspace"
    google_user = client.get(AUTH + "/me").json()
    assert google_user["user_id"] == old_user["user_id"]
    assert google_user["role"] == "finance_analyst"

    with connect_direct() as conn:
        assert conn.execute("SELECT count(*) FROM auth_core.users WHERE email_lower = %s", (email,)).fetchone() == (1,)


@pytest.mark.db
@pytest.mark.runtime
def test_google_first_requires_google_confirmation_before_setting_password(monkeypatch, google_settings, google_client):
    tag = uuid.uuid4().hex[:10]
    email = f"google-{tag}@gmail.com"
    identity = GoogleIdentity(f"google-{tag}", email)
    monkeypatch.setattr(google_auth_routes, "exchange_google_code", lambda _settings, code, *_: (
        identity if code == "accepted" else GoogleIdentity("different-subject", email)
    ))
    credentials = {"identifier": email, "password": PASSWORD}
    client = google_client
    assert callback(client, begin(client, "signup")) == "/login?google=pending"
    assert callback(client, begin(client, "login")) == "/login?google=pending"
    assert "access_token" not in client.cookies and "refresh_token" not in client.cookies
    assert client.get(AUTH + "/me").status_code == 401
    with connect_direct() as db:
        accounts = db.execute(
            "SELECT user_id, membership, password_hash FROM auth_core.users WHERE tenant_id=%s AND email=%s",
            (google_settings.default_tenant_id, email),
        ).fetchall()
        assert len(accounts) == 1 and accounts[0][1:] == ("pending", None)
        # Model the approval exercised through the real admin API in the membership tests.
        db.execute("UPDATE auth_core.users SET membership='approved' WHERE user_id=%s", (accounts[0][0],))
    assert callback(client, begin(client, "login")) == "/workspace"
    user = client.get(AUTH + "/me").json()
    assert user["is_verified"] and user["role"] == "executive_viewer"
    assert client.get(GOOGLE + "/account").json() == {
        "enabled": True, "linked": True, "has_password": False, "password_ready": False,
    }
    assert client.post(AUTH + "/logout").status_code == 200
    login = client.post(AUTH + "/login", json=credentials)
    assert login.status_code == 401 and login.json()["detail"] == "Invalid credentials."

    assert callback(client, begin(client, "login")) == "/workspace"
    assert client.post(GOOGLE + "/password", json={"password": PASSWORD}).status_code == 400
    assert callback(client, begin(client, "password"), "other") == "/profile?google=failed"
    assert callback(client, begin(client, "password")) == "/profile"
    assert client.get(GOOGLE + "/account").json()["password_ready"] is True
    earlier_proof = client.cookies.get("vaultbi_google_password")
    assert client.post(AUTH + "/logout").status_code == 200
    assert callback(client, begin(client, "login")) == "/workspace"
    assert client.cookies.get("vaultbi_google_password") == earlier_proof
    assert client.post(GOOGLE + "/password", json={"password": PASSWORD}).status_code == 403
    assert callback(client, begin(client, "password")) == "/profile"
    assert client.post(GOOGLE + "/password", json={"password": PASSWORD}).json() == {"status": "password_set"}
    assert client.post(GOOGLE + "/password", json={"password": PASSWORD}).status_code == 400
    assert client.post(AUTH + "/logout").status_code == 200
    signed_in = client.post(AUTH + "/login", json=credentials)
    assert signed_in.status_code == 200
    assert signed_in.json()["user"]["user_id"] == user["user_id"]


@pytest.mark.db
@pytest.mark.runtime
def test_google_sign_in_cannot_enter_a_promoted_admin_account(monkeypatch, google_settings, google_client):
    tag = uuid.uuid4().hex[:10]
    email = f"promoted-{tag}@gmail.com"
    identity = GoogleIdentity(f"promoted-{tag}", email)
    with connect_direct() as conn:
        upsert_verified_user(conn, username=f"promoted_{tag}", email=email, password=PASSWORD,
                             role="admin", tenant_id=google_settings.default_tenant_id)
        conn.execute(
            """INSERT INTO auth_core.google_identities (user_id, google_subject)
               SELECT user_id, %s FROM auth_core.users WHERE email_lower = %s""",
            (identity.subject, email),
        )

    monkeypatch.setattr(google_auth_routes, "exchange_google_code", lambda *_: identity)
    client = google_client
    assert callback(client, begin(client, "login")) == "/login?google=failed"
    assert callback(client, begin(client, "signup")) == "/signup?google=failed"
    assert client.get(AUTH + "/me").status_code == 401
    assert admin_flow.login(client, AUTH + "/admin/login", {"identifier": email, "password": PASSWORD}).status_code == 200
