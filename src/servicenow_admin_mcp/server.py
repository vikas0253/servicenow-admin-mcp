"""Builds the MCP server and runs it."""

from __future__ import annotations

import os
import sys

from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

from .client import ServiceNowClient
from .config import ConfigError, Settings
from .tools import MODULES

INSTRUCTIONS = """\
Tools for administering a ServiceNow instance: users, roles, groups, system
properties, update sets, scheduled jobs, logs and allowed tables.
Destructive tools return status 'confirmation_required' first; show the user
what will change and only repeat the call with confirm=true if they agree.
"""


def build_server(settings: Settings, client: ServiceNowClient | None = None) -> FastMCP:
    client = client or ServiceNowClient(settings)
    mcp = FastMCP(
        "servicenow-admin",
        instructions=INSTRUCTIONS,
        host=os.getenv("MCP_HOST", "127.0.0.1"),
        port=int(os.getenv("MCP_PORT", "8000")),
    )
    for module in MODULES:
        module.register(mcp, client, settings)
    return mcp


def main() -> None:
    load_dotenv()
    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        print(f"servicenow-admin-mcp: {exc}", file=sys.stderr)
        sys.exit(2)
    transport = os.getenv("MCP_TRANSPORT", "stdio")
    if transport not in ("stdio", "sse", "streamable-http"):
        print("MCP_TRANSPORT must be stdio, sse or streamable-http", file=sys.stderr)
        sys.exit(2)
    build_server(settings).run(transport=transport)


if __name__ == "__main__":
    main()
