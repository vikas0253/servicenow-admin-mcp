"""Builds the MCP server and runs it."""

from __future__ import annotations

import os
import sys

from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

from .client import ServiceNowClient
from .config import ConfigError, Settings
from .http_auth import MIN_TOKEN_LENGTH, BearerAuthMiddleware
from .tools import MODULES

INSTRUCTIONS = """\
Tools for administering a ServiceNow instance: users, roles, groups, system
properties, update sets, scheduled jobs, logs and allowed tables.
Destructive tools need the user's approval. Either the client asks the user
directly, or the tool returns status 'confirmation_required' with a preview and a
confirmation_token: show the preview to the user, and only if they approve, call
the same tool again with the same arguments plus that confirmation_token.
"""

TRANSPORTS = ("stdio", "sse", "streamable-http")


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


def _fail(message: str) -> None:
    print(f"servicenow-admin-mcp: {message}", file=sys.stderr)
    sys.exit(2)


def run_http(mcp: FastMCP, transport: str, token: str) -> None:
    """Serve over HTTP with every request required to carry the bearer token."""
    import uvicorn

    app = mcp.streamable_http_app() if transport == "streamable-http" else mcp.sse_app()
    uvicorn.run(
        BearerAuthMiddleware(app, token),
        host=mcp.settings.host,
        port=mcp.settings.port,
        log_level=mcp.settings.log_level.lower(),
    )


def main() -> None:
    load_dotenv()
    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        _fail(str(exc))
    transport = os.getenv("MCP_TRANSPORT", "stdio")
    if transport not in TRANSPORTS:
        _fail(f"MCP_TRANSPORT must be one of {', '.join(TRANSPORTS)}")
    mcp = build_server(settings)
    if transport == "stdio":
        mcp.run(transport="stdio")
        return
    token = (os.getenv("MCP_AUTH_TOKEN") or "").strip()
    if len(token) < MIN_TOKEN_LENGTH:
        _fail(
            f"MCP_AUTH_TOKEN ({MIN_TOKEN_LENGTH}+ characters) is required for HTTP transports. "
            "Generate one with: openssl rand -hex 32"
        )
    run_http(mcp, transport, token)


if __name__ == "__main__":
    main()
