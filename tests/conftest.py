"""Route database tests only to an explicitly configured synthetic database."""

import os
import re

import pytest
from psycopg import ProgrammingError
from psycopg.conninfo import conninfo_to_dict


def _test_database_name(dsn: str) -> str:
    try:
        database = conninfo_to_dict(dsn).get("dbname", "")
    except ProgrammingError:
        pytest.fail("Invalid isolated database connection string.", pytrace=False)

    if not re.fullmatch(r"vaultbi_test(?:_[a-z0-9]+)*", database):
        pytest.fail("Use an explicit vaultbi_test database name for integration tests.", pytrace=False)
    return database


@pytest.fixture(autouse=True)
def isolate_database_connections(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    if request.node.get_closest_marker("db") is None:
        monkeypatch.setenv("DATABASE_URL_DIRECT", "")
        monkeypatch.setenv("DATABASE_URL_POOLER", "")
        monkeypatch.setenv("DATABASE_URL_RUNTIME", "")
        return

    direct_url = os.getenv("VAULTBI_TEST_DATABASE_URL", "").strip()
    if not direct_url:
        pytest.skip("Set VAULTBI_TEST_DATABASE_URL to run the isolated PostgreSQL 18 tests.")
    pooler_url = os.getenv("VAULTBI_TEST_POOLER_URL", "").strip() or direct_url
    if _test_database_name(direct_url) != _test_database_name(pooler_url):
        pytest.fail("The test direct and pooler URLs must name the same database.", pytrace=False)

    monkeypatch.setenv("DATABASE_URL_DIRECT", direct_url)
    monkeypatch.setenv("DATABASE_URL_POOLER", pooler_url)
    runtime_url = os.getenv("VAULTBI_TEST_RUNTIME_URL", "").strip()
    if request.node.get_closest_marker("runtime") and not runtime_url:
        pytest.skip("Set VAULTBI_TEST_RUNTIME_URL to run the dedicated API login tests.")
    if runtime_url and _test_database_name(runtime_url) != _test_database_name(direct_url):
        pytest.fail("The runtime URL must name the same isolated test database.", pytrace=False)
    monkeypatch.setenv("DATABASE_URL_RUNTIME", runtime_url)


@pytest.fixture(autouse=True)
def synthetic_admin_mailbox(request, monkeypatch):
    if request.node.get_closest_marker("db") is None:
        return
    import admin_flow
    from app.auth import admin_security

    admin_flow.mailbox.clear()
    monkeypatch.setattr(admin_security, "deliver", lambda sender, user, code, minutes: admin_flow.mailbox.append(code))
