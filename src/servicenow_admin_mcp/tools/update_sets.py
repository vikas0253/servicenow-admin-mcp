"""Update sets (sys_update_set, sys_update_xml)."""

from typing import Annotated, Any, Literal

from mcp.server.fastmcp import FastMCP
from pydantic import Field

from ..client import ServiceNowClient
from ..config import Settings
from ._common import done, needs_confirmation

FIELDS = [
    "sys_id", "name", "state", "application", "description",
    "sys_created_by", "sys_created_on", "sys_updated_on",
]
UpdateSetRef = Annotated[str, Field(description="Update set name or sys_id")]


def register(mcp: FastMCP, sn: ServiceNowClient, settings: Settings) -> None:
    async def set_id(update_set: str) -> str:
        return await sn.resolve("sys_update_set", update_set, ("name",))

    @mcp.tool()
    async def list_update_sets(
        state: Literal["in progress", "complete", "ignore", "all"] = "in progress",
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """List local update sets, newest first."""
        query = "" if state == "all" else f"state={state}"
        return await sn.query(
            "sys_update_set", query, fields=FIELDS, limit=limit, order_by="-sys_updated_on"
        )

    @mcp.tool()
    async def get_update_set(update_set: UpdateSetRef) -> dict[str, Any]:
        """Get an update set's details."""
        return await sn.get("sys_update_set", await set_id(update_set), fields=FIELDS)

    @mcp.tool()
    async def list_update_set_changes(update_set: UpdateSetRef, limit: int = 50) -> list[dict[str, Any]]:
        """List the customer updates (changed records) captured in an update set."""
        return await sn.query(
            "sys_update_xml", f"update_set={await set_id(update_set)}",
            fields=["sys_id", "name", "type", "target_name", "action", "sys_updated_by", "sys_updated_on"],
            limit=limit, order_by="-sys_updated_on",
        )

    if settings.read_only:
        return

    @mcp.tool()
    async def create_update_set(name: str, description: str = "") -> dict[str, Any]:
        """Create a new update set in the 'in progress' state (global scope)."""
        created = await sn.create(
            "sys_update_set", {"name": name, "description": description, "state": "in progress"}
        )
        return done("create_update_set", {"sys_id": created.get("sys_id"), "name": name})

    @mcp.tool()
    async def complete_update_set(update_set: UpdateSetRef, confirm: bool = False) -> dict[str, Any]:
        """Mark an update set complete so it can be exported or retrieved by another instance."""
        sid = await set_id(update_set)
        if not confirm:
            return needs_confirmation("complete_update_set", await sn.get("sys_update_set", sid, fields=FIELDS))
        await sn.update("sys_update_set", sid, {"state": "complete"})
        return done("complete_update_set", {"sys_id": sid, "state": "complete"})
