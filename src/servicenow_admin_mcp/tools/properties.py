"""System properties (sys_properties)."""

from typing import Any

from mcp.server.fastmcp import FastMCP

from ..client import ServiceNowClient, ServiceNowError, safe_value
from ..config import Settings
from ._common import done, needs_confirmation

FIELDS = ["sys_id", "name", "value", "type", "description"]
SECRET_TYPES = {"password", "password2"}


def _mask(row: dict[str, Any]) -> dict[str, Any]:
    if str(row.get("type", "")).lower() in SECRET_TYPES:
        return {**row, "value": "********"}
    return row


def register(mcp: FastMCP, sn: ServiceNowClient, settings: Settings) -> None:
    async def find(name: str) -> dict[str, Any]:
        rows = await sn.query(
            "sys_properties", f"name={safe_value(name)}", fields=FIELDS, limit=1,
            display_value=False,
        )
        if not rows:
            raise ServiceNowError(404, f"No system property named {name!r}")
        return rows[0]

    @mcp.tool()
    async def list_system_properties(search: str = "", limit: int = 50) -> list[dict[str, Any]]:
        """List system properties whose name contains `search`. Password values are hidden."""
        query = f"nameLIKE{safe_value(search)}" if search else ""
        rows = await sn.query(
            "sys_properties", query, fields=FIELDS, limit=limit, order_by="name",
            display_value=False,
        )
        return [_mask(r) for r in rows]

    @mcp.tool()
    async def get_system_property(name: str) -> dict[str, Any]:
        """Get one system property by its exact name, e.g. glide.ui.session_timeout."""
        return _mask(await find(name))

    if settings.read_only:
        return

    @mcp.tool()
    async def set_system_property(name: str, value: str, confirm: bool = False) -> dict[str, Any]:
        """Change the value of an existing system property. It does not create new ones."""
        prop = await find(name)
        if str(prop.get("type", "")).lower() in SECRET_TYPES:
            raise ValueError("Password-type properties must be changed in the ServiceNow UI")
        if not confirm:
            return needs_confirmation(
                "set_system_property", {"name": name, "current": prop["value"], "new": value}
            )
        await sn.update("sys_properties", prop["sys_id"], {"value": value})
        return done("set_system_property", {"name": name, "old": prop["value"], "new": value})
