from typing import Any

from mcp.server.fastmcp import FastMCP

from ..client import ServiceNowClient
from ..config import Settings


def register(mcp: FastMCP, sn: ServiceNowClient, settings: Settings) -> None:
    @mcp.tool()
    async def server_info() -> dict[str, Any]:
        """Show which instance this server talks to, whether it is read-only, and
        which tables the generic table tools may use. Also checks the connection."""
        build = await sn.query(
            "sys_properties", "name=glide.buildtag.last", fields=["value"], limit=1
        )
        return {
            "instance_url": settings.instance_url,
            "auth_type": settings.auth_type,
            "read_only": settings.read_only,
            "allowed_tables": "all"
            if settings.allowed_tables is None
            else sorted(settings.allowed_tables),
            "connected": True,
            "build": build[0]["value"] if build else None,
        }
