import asyncio

import pytest

from servicenow_admin_mcp.client import ServiceNowClient, ServiceNowError

from .conftest import make_settings

SYS_ID = "a" * 32


def client_for(fake, **overrides):
    return ServiceNowClient(make_settings(**overrides), transport=fake.transport())


def test_query_builds_params(fake):
    fake.add("GET", "/api/now/table/incident", {"result": [{"number": "INC1"}]})
    rows = asyncio.run(
        client_for(fake).query(
            "incident", "active=true", fields=["number"], limit=500, order_by="-opened_at"
        )
    )
    assert rows == [{"number": "INC1"}]
    params = fake.requests[0].url.params
    assert params["sysparm_query"] == "active=true^ORDERBYDESCopened_at"
    assert params["sysparm_fields"] == "number"
    assert params["sysparm_limit"] == "100"  # clamped
    assert fake.requests[0].headers["authorization"].startswith("Basic ")


def test_error_message_is_surfaced(fake):
    fake.add("GET", "/api/now/table/incident", {"error": {"message": "ACL denied"}}, status=403)
    with pytest.raises(ServiceNowError, match="ACL denied") as exc:
        asyncio.run(client_for(fake).query("incident"))
    assert exc.value.status == 403


def test_resolve_passes_sys_id_through(fake):
    assert asyncio.run(client_for(fake).resolve("sys_user", SYS_ID, ("user_name",))) == SYS_ID
    assert fake.requests == []


def test_resolve_looks_up_key_fields(fake):
    fake.add("GET", "/api/now/table/sys_user", {"result": [{"sys_id": SYS_ID}]})
    result = asyncio.run(client_for(fake).resolve("sys_user", "jdoe", ("user_name", "email")))
    assert result == SYS_ID
    assert fake.requests[0].url.params["sysparm_query"] == "user_name=jdoe^ORemail=jdoe"


def test_resolve_rejects_ambiguous(fake):
    fake.add("GET", "/api/now/table/sys_user", {"result": [{"sys_id": SYS_ID}, {"sys_id": "b" * 32}]})
    with pytest.raises(ServiceNowError, match="several"):
        asyncio.run(client_for(fake).resolve("sys_user", "jdoe", ("user_name",)))


def test_query_injection_is_rejected(fake):
    with pytest.raises(ValueError):
        asyncio.run(client_for(fake).resolve("sys_user", "x^ORactive=true", ("user_name",)))


def test_bad_table_name_is_rejected(fake):
    with pytest.raises(ValueError):
        asyncio.run(client_for(fake).query("incident/../x"))


def test_oauth_token_fetched_once(fake):
    fake.add("POST", "/oauth_token.do", {"access_token": "tok", "expires_in": 1800})
    fake.add("GET", "/api/now/table/incident", {"result": []})
    client = client_for(fake, auth_type="oauth", client_id="id", client_secret="cs")
    asyncio.run(client.query("incident"))
    asyncio.run(client.query("incident"))
    assert len(fake.sent("POST")) == 1
    assert fake.sent("GET")[-1].headers["authorization"] == "Bearer tok"
