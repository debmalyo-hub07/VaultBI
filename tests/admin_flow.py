"""Exercise real challenge verification with a synthetic in-process mailbox."""
import uuid

mailbox = []
login_url = "/api/v1/auth/admin/login"
verify_url = "/api/v1/auth/admin/verify-login"


def prepare(client):
    if not client.cookies.get("vaultbi_browser"):
        client.cookies.set("vaultbi_browser", str(uuid.uuid4()))


def proof(response):
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "verification_required"
    assert "admin_access_token" not in response.cookies
    return {"challenge_id": response.json()["challenge_id"], "code": mailbox[-1]}


def login(client, path, payload):
    if path != login_url:
        return client.post(path, json=payload)
    prepare(client)
    return client.post(verify_url, json=proof(client.post(path, json=payload)))


async def async_login(client, path, payload):
    if path != login_url:
        return await client.post(path, json=payload)
    prepare(client)
    return await client.post(verify_url, json=proof(await client.post(path, json=payload)))
