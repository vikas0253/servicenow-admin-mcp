"""Update sets (sys_update_set, sys_update_xml)."""

from typing import Annotated, Any, Literal

from mcp.server.fastmcp import Context, FastMCP
from pydantic import Field

from ..client import ServiceNowClient
from ..config import Settings
from ._common import ConfirmationToken, done, require_approval, tool_registrar

FIELDS = [
    "sys_id", "name", "state", "application", "description",
    "sys_created_by", "sys_created_on", "sys_updated_on",
]
UpdateSetRef = Annotated[str, Field(description="Update set name or sys_id")]


def register(mcp: FastMCP, sn: ServiceNowClient, settings: Settings) -> None:
    tool = tool_registrar(mcp, settings)

    async def set_id(update_set: str) -> str:
        return await sn.resolve("sys_update_set", update_set, ("name",))

    @tool("read")
    async def list_update_sets(
        state: Literal["in progress", "complete", "ignore", "all"] = "in progress",
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """List local update sets, newest first."""
        query = "" if state == "all" else f"state={state}"
        return await sn.query(
            "sys_update_set", query, fields=FIELDS, limit=limit, order_by="-sys_updated_on"
        )

    @tool("read")
    async def get_update_set(update_set: UpdateSetRef) -> dict[str, Any]:
        """Get an update set's details."""
        return await sn.get("sys_update_set", await set_id(update_set), fields=FIELDS)

    @tool("read")
    async def list_update_set_changes(update_set: UpdateSetRef, limit: int = 50) -> list[dict[str, Any]]:
        """List the customer updates (changed records) captured in an update set."""
        return await sn.query(
            "sys_update_xml", f"update_set={await set_id(update_set)}",
            fields=["sys_id", "name", "type", "target_name", "action", "sys_updated_by", "sys_updated_on"],
            limit=limit, order_by="-sys_updated_on",
        )

    @tool("write")
    async def create_update_set(name: str, description: str = "") -> dict[str, Any]:
        """Create a new update set in the 'in progress' state (global scope)."""
        created = await sn.create(
            "sys_update_set", {"name": name, "description": description, "state": "in progress"}
        )
        return done("create_update_set", {"sys_id": created.get("sys_id"), "name": name})

    @tool("write")
    async def complete_update_set(
        update_set: UpdateSetRef,
        confirmation_token: ConfirmationToken = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """Mark an update set complete so it can be exported or retrieved by another instance.
        Needs approval."""
        sid = await set_id(update_set)
        current = await sn.get("sys_update_set", sid, fields=FIELDS)
        blocked = await require_approval(ctx, "complete_update_set", sid, current, confirmation_token)
        if blocked:
            return blocked
        await sn.update("sys_update_set", sid, {"state": "complete"})
        return done("complete_update_set", {"sys_id": sid, "state": "complete"})
