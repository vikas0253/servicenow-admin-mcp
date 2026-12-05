import asyncio

import pytest

from .conftest import tool_fn, tool_names

USER_ID = "1" * 32
ROLE_ID = "2" * 32
REC_ID = "3" * 32

WRITE_TOOLS = {
    "create_user", "update_user", "deactivate_user", "assign_role_to_user",
    "remove_role_from_user", "add_user_to_group", "remove_user_from_group",
    "set_system_property", "create_update_set", "complete_update_set",
    "set_scheduled_job_active", "create_record", "update_record", "delete_record",
}


def test_read_only_hides_write_tools(make_server):
    mcp, _ = make_server(read_only=True)
    names = tool_names(mcp)
    assert "list_users" in names and "query_table" in names
    assert not names & WRITE_TOOLS


def test_write_mode_registers_write_tools(make_server):
    mcp, _ = make_server(read_only=False)
    assert WRITE_TOOLS <= tool_names(mcp)


def test_query_table_enforces_allowlist(make_server, fake):
    mcp, _ = make_server()
    with pytest.raises(PermissionError):
        asyncio.run(tool_fn(mcp, "query_table")(table="sys_properties"))
    assert fake.requests == []


def test_delete_needs_confirmation(make_server, fake):
    fake.add("GET", f"/api/now/table/incident/{REC_ID}", {"result": {"number": "INC1"}})
    fake.add("DELETE", f"/api/now/table/incident/{REC_ID}", status=204)
    mcp, _ = make_server()
    delete = tool_fn(mcp, "delete_record")

    first = asyncio.run(delete(table="incident", sys_id=REC_ID))
    assert first["status"] == "confirmation_required"
    assert fake.sent("DELETE") == []

    second = asyncio.run(delete(table="incident", sys_id=REC_ID, confirm=True))
    assert second["status"] == "ok"
    assert len(fake.sent("DELETE")) == 1


def test_assign_role_posts_assignment(make_server, fake):
    fake.add("GET", "/api/now/table/sys_user_role", {"result": [{"sys_id": ROLE_ID}]})
    fake.add("GET", "/api/now/table/sys_user_has_role", {"result": []})
    fake.add("POST", "/api/now/table/sys_user_has_role", {"result": {"sys_id": REC_ID}})
    mcp, _ = make_server()

    result = asyncio.run(tool_fn(mcp, "assign_role_to_user")(user=USER_ID, role="itil"))

    assert result["status"] == "ok"
    (post,) = fake.sent("POST")
    assert fake.body(post) == {"user": USER_ID, "role": ROLE_ID}


def test_assign_role_is_idempotent(make_server, fake):
    fake.add("GET", "/api/now/table/sys_user_role", {"result": [{"sys_id": ROLE_ID}]})
    fake.add("GET", "/api/now/table/sys_user_has_role", {"result": [{"sys_id": REC_ID}]})
    mcp, _ = make_server()
    result = asyncio.run(tool_fn(mcp, "assign_role_to_user")(user=USER_ID, role="itil"))
    assert result["result"]["already_assigned"] is True
    assert fake.sent("POST") == []


def test_update_user_blocks_password(make_server, fake):
    mcp, _ = make_server()
    with pytest.raises(ValueError, match="user_password"):
        asyncio.run(tool_fn(mcp, "update_user")(user=USER_ID, fields={"user_password": "x"}))
    assert fake.requests == []


def test_password_properties_are_masked(make_server, fake):
    fake.add(
        "GET", "/api/now/table/sys_properties",
        {"result": [{"sys_id": REC_ID, "name": "a.secret", "value": "hunter2", "type": "password2"}]},
    )
    mcp, _ = make_server()
    rows = asyncio.run(tool_fn(mcp, "list_system_properties")(search="a."))
    assert rows[0]["value"] == "********"


def test_set_property_shows_old_and_new_before_changing(make_server, fake):
    fake.add(
        "GET", "/api/now/table/sys_properties",
        {"result": [{"sys_id": REC_ID, "name": "glide.ui.session_timeout", "value": "30", "type": "integer"}]},
    )
    mcp, _ = make_server()
    result = asyncio.run(
        tool_fn(mcp, "set_system_property")(name="glide.ui.session_timeout", value="60")
    )
    assert result["status"] == "confirmation_required"
    assert result["target"] == {"name": "glide.ui.session_timeout", "current": "30", "new": "60"}
    assert fake.sent("PATCH") == []
