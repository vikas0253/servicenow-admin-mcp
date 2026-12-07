"""System properties (sys_properties)."""

from typing import Any

from mcp.server.fastmcp import Context, FastMCP

from ..client import ServiceNowClient, ServiceNowError, safe_value
from ..config import Settings
from ._common import ConfirmationToken, done, require_approval, tool_registrar

FIELDS = ["sys_id", "name", "value", "type", "description"]
SECRET_TYPES = {"password", "password2"}


def _mask(row: dict[str, Any]) -> dict[str, Any]:
    if str(row.get("type", "")).lower() in SECRET_TYPES:
        return {**row, "value": "********"}
    return row


def register(mcp: FastMCP, sn: ServiceNowClient, settings: Settings) -> None:
    tool = tool_registrar(mcp, settings)

    async def find(name: str) -> dict[str, Any]:
        rows = await sn.query(
            "sys_properties", f"name={safe_value(name)}", fields=FIELDS, limit=1,
            display_value=False,
        )
        if not rows:
            raise ServiceNowError(404, f"No system property named {name!r}")
        return rows[0]

    @tool("read")
    async def list_system_properties(search: str = "", limit: int = 50) -> list[dict[str, Any]]:
        """List system properties whose name contains `search`. Password values are hidden."""
        query = f"nameLIKE{safe_value(search)}" if search else ""
        rows = await sn.query(
            "sys_properties", query, fields=FIELDS, limit=limit, order_by="name",
            display_value=False,
        )
        return [_mask(r) for r in rows]

    @tool("read")
    async def get_system_property(name: str) -> dict[str, Any]:
        """Get one system property by its exact name, e.g. glide.ui.session_timeout."""
        return _mask(await find(name))

    @tool("write")
    async def set_system_property(
        name: str,
        value: str,
        confirmation_token: ConfirmationToken = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """Change the value of an existing system property. It does not create new ones.
        Needs approval."""
        prop = await find(name)
        if str(prop.get("type", "")).lower() in SECRET_TYPES:
            raise ValueError("Password-type properties must be changed in the ServiceNow UI")
        # The key includes the new value, so a token can't be reused for a different value.
        blocked = await require_approval(
            ctx, "set_system_property", f"{prop['sys_id']}={value}",
            {"name": name, "current": prop["value"], "new": value}, confirmation_token,
        )
        if blocked:
            return blocked
        await sn.update("sys_properties", prop["sys_id"], {"value": value})
        return done("set_system_property", {"name": name, "old": prop["value"], "new": value})
