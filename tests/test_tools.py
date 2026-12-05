import asyncio

import pytest
from mcp.server.elicitation import AcceptedElicitation, CancelledElicitation

from servicenow_admin_mcp.tools._common import ConfirmationError, ConfirmationStore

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


def _delete_setup(make_server, fake, *sys_ids):
    for sys_id in sys_ids or (REC_ID,):
        fake.add("GET", f"/api/now/table/incident/{sys_id}", {"result": {"number": "INC1"}})
        fake.add("DELETE", f"/api/now/table/incident/{sys_id}", status=204)
    mcp, _ = make_server()
    return tool_fn(mcp, "delete_record")


def test_delete_needs_a_confirmation_token(make_server, fake):
    delete = _delete_setup(make_server, fake)

    first = asyncio.run(delete(table="incident", sys_id=REC_ID))
    assert first["status"] == "confirmation_required"
    assert first["confirmation_token"]
    assert fake.sent("DELETE") == []

    second = asyncio.run(
        delete(table="incident", sys_id=REC_ID, confirmation_token=first["confirmation_token"])
    )
    assert second["status"] == "ok"
    assert len(fake.sent("DELETE")) == 1


def test_confirmation_token_works_only_once(make_server, fake):
    delete = _delete_setup(make_server, fake)
    token = asyncio.run(delete(table="incident", sys_id=REC_ID))["confirmation_token"]
    asyncio.run(delete(table="incident", sys_id=REC_ID, confirmation_token=token))
    with pytest.raises(ConfirmationError, match="already used"):
        asyncio.run(delete(table="incident", sys_id=REC_ID, confirmation_token=token))
    assert len(fake.sent("DELETE")) == 1


def test_confirmation_token_is_tied_to_one_record(make_server, fake):
    other = "4" * 32
    delete = _delete_setup(make_server, fake, REC_ID, other)
    token = asyncio.run(delete(table="incident", sys_id=REC_ID))["confirmation_token"]
    with pytest.raises(ConfirmationError, match="different change"):
        asyncio.run(delete(table="incident", sys_id=other, confirmation_token=token))
    assert fake.sent("DELETE") == []


def test_made_up_token_is_rejected(make_server, fake):
    delete = _delete_setup(make_server, fake)
    with pytest.raises(ConfirmationError):
        asyncio.run(delete(table="incident", sys_id=REC_ID, confirmation_token="guess"))
    assert fake.sent("DELETE") == []


def test_confirmation_token_expires():
    now = [1000.0]
    store = ConfirmationStore(ttl=300, clock=lambda: now[0])
    token = store.issue("delete_record", "incident:x")
    now[0] += 301
    with pytest.raises(ConfirmationError, match="expired"):
        store.consume(token, "delete_record", "incident:x")


class FakeContext:
    """Stands in for the MCP Context of a client that supports elicitation."""

    def __init__(self, approve: bool | None) -> None:
        self.approve = approve  # None means the user cancelled
        self.messages: list[str] = []
        self.session = self

    def check_client_capability(self, capability) -> bool:
        return True

    async def elicit(self, message, schema):
        self.messages.append(message)
        if self.approve is None:
            return CancelledElicitation()
        return AcceptedElicitation(data=schema(approve=self.approve))


def test_elicitation_approval_lets_change_through(make_server, fake):
    delete = _delete_setup(make_server, fake)
    ctx = FakeContext(approve=True)
    result = asyncio.run(delete(table="incident", sys_id=REC_ID, ctx=ctx))
    assert result["status"] == "ok"
    assert "delete_record" in ctx.messages[0] and "INC1" in ctx.messages[0]
    assert len(fake.sent("DELETE")) == 1


@pytest.mark.parametrize("approve", [False, None])
def test_elicitation_decline_or_cancel_blocks_change(make_server, fake, approve):
    delete = _delete_setup(make_server, fake)
    result = asyncio.run(delete(table="incident", sys_id=REC_ID, ctx=FakeContext(approve)))
    assert result["status"] == "not_approved"
    assert "confirmation_token" not in result
    assert fake.sent("DELETE") == []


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


def test_property_token_cannot_be_reused_for_another_value(make_server, fake):
    fake.add(
        "GET", "/api/now/table/sys_properties",
        {"result": [{"sys_id": REC_ID, "name": "glide.ui.session_timeout", "value": "30", "type": "integer"}]},
    )
    mcp, _ = make_server()
    set_prop = tool_fn(mcp, "set_system_property")
    token = asyncio.run(set_prop(name="glide.ui.session_timeout", value="60"))["confirmation_token"]
    with pytest.raises(ConfirmationError, match="different change"):
        asyncio.run(
            set_prop(name="glide.ui.session_timeout", value="99999", confirmation_token=token)
        )
    assert fake.sent("PATCH") == []
