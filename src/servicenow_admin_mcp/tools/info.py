import re
from typing import Any

from mcp.server.fastmcp import FastMCP

from ..client import ServiceNowClient
from ..config import Settings

BUILD_PROPERTIES = ("glide.buildtag.last", "glide.war")
WAR_RE = re.compile(r"glide-(?P<family>[a-z]+)-[\d-]+(?:__patch(?P<patch>\d+))?")


def release_name(build: str | None) -> str | None:
    """'glide-australia-02-11-2026__patch7-...' -> 'Australia Patch 7'."""
    match = WAR_RE.match(build or "")
    if not match:
        return None
    name = match["family"].capitalize()
    return f"{name} Patch {match['patch']}" if match["patch"] else name


def register(mcp: FastMCP, sn: ServiceNowClient, settings: Settings) -> None:
    @mcp.tool()
    async def server_info() -> dict[str, Any]:
        """Show which instance this server talks to, whether it is read-only, and
        which tables the generic table tools may use. Also checks the connection."""
        rows = await sn.query(
            "sys_properties",
            "^OR".join(f"name={name}" for name in BUILD_PROPERTIES),
            fields=["name", "value"],
            limit=len(BUILD_PROPERTIES),
        )
        # Newer instances only have glide.war, so take the first property that has a value.
        values = {row["name"]: row["value"] for row in rows if row.get("value")}
        build = next((values[name] for name in BUILD_PROPERTIES if name in values), None)
        return {
            "instance_url": settings.instance_url,
            "auth_type": settings.auth_type,
            "read_enabled": settings.read_enabled,
            "write_enabled": settings.write_enabled,
            "delete_enabled": settings.delete_enabled,
            "dev_tools": settings.enable_dev_tools,
            "allowed_tables": "all"
            if settings.allowed_tables is None
            else sorted(settings.allowed_tables),
            "connected": True,
            "build": build,
            "release": release_name(build),
        }
