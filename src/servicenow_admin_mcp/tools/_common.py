"""Shared helpers, including the approval step for destructive tools.

A destructive change goes ahead only after approval, in one of two ways:

1. **Elicitation** (preferred). If the client supports MCP elicitation, the server
   asks the *user* directly through the client. The model never sees the question
   and cannot answer it.
2. **One-time confirmation token** (fallback). The first call returns a preview and
   a random token tied to that exact change. The change happens only when the tool is
   called again with the same arguments and that token, within the time limit. Each
   token works once and only for the change it was issued for.
"""

from __future__ import annotations

import json
import secrets
import time
from collections.abc import Callable
from typing import Annotated, Any, Literal, TypeVar

from mcp.server.fastmcp import Context, FastMCP
from mcp.types import ClientCapabilities, ElicitationCapability
from pydantic import BaseModel, Field

from ..config import Settings

F = TypeVar("F", bound=Callable[..., Any])

CONFIRMATION_TTL_SECONDS = 300

ConfirmationToken = Annotated[
    str | None,
    Field(
        description="Leave empty on the first call. Only after the user approves the preview, "
        "pass the confirmation_token from that preview."
    ),
]


class ConfirmationError(ValueError):
    """The confirmation token is unknown, used, expired or for a different change."""


class ConfirmationStore:
    def __init__(
        self,
        ttl: float = CONFIRMATION_TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.ttl = ttl
        self._clock = clock
        self._pending: dict[str, tuple[str, str, float]] = {}

    def issue(self, action: str, key: str) -> str:
        now = self._clock()
        self._pending = {t: v for t, v in self._pending.items() if v[2] > now}
        token = secrets.token_urlsafe(16)
        self._pending[token] = (action, key, now + self.ttl)
        return token

    def consume(self, token: str, action: str, key: str) -> None:
        entry = self._pending.pop(token, None)  # one use only, even if it then fails
        if entry is None:
            raise ConfirmationError("Unknown or already used confirmation_token. Preview again.")
        issued_action, issued_key, expires = entry
        if self._clock() > expires:
            raise ConfirmationError("The confirmation_token has expired. Preview again.")
        if (issued_action, issued_key) != (action, key):
            raise ConfirmationError(
                "The confirmation_token was issued for a different change. Preview again."
            )


CONFIRMATIONS = ConfirmationStore()


class Approval(BaseModel):
    approve: bool = Field(description="Approve this change?")


def client_can_elicit(ctx: Context | None) -> bool:
    if ctx is None:
        return False
    try:
        wanted = ClientCapabilities(elicitation=ElicitationCapability())
        return bool(ctx.session.check_client_capability(wanted))
    except (ValueError, AttributeError):  # no active request/session
        return False


async def require_approval(
    ctx: Context | None,
    action: str,
    key: str,
    preview: Any,
    confirmation_token: str | None,
    store: ConfirmationStore = CONFIRMATIONS,
) -> dict[str, Any] | None:
    """Return None if the change may go ahead, otherwise the response to send back.

    `key` identifies the exact change (for example "table:sys_id" or "name=value"),
    so a token can't be reused for a different record or value.
    """
    if confirmation_token:
        store.consume(confirmation_token, action, key)
        return None

    if client_can_elicit(ctx):
        details = json.dumps(preview, indent=2, default=str)
        result = await ctx.elicit(  # type: ignore[union-attr]
            message=f"ServiceNow change: {action}\n{details}", schema=Approval
        )
        if result.action == "accept" and result.data.approve:
            return None
        return {
            "status": "not_approved",
            "action": action,
            "message": "The user did not approve this change. Nothing was changed.",
        }

    return {
        "status": "confirmation_required",
        "action": action,
        "target": preview,
        "confirmation_token": store.issue(action, key),
        "expires_in_seconds": int(store.ttl),
        "message": "Nothing was changed. Show this preview to the user. Only if they approve, "
        "call the same tool again with the same arguments and this confirmation_token.",
    }


ToolKind = Literal["read", "write", "delete"]


def tool_registrar(mcp: FastMCP, settings: Settings) -> Callable[[ToolKind], Callable[[F], F]]:
    """Return a decorator factory: @tool("read" | "write" | "delete").

    A tool is registered only when its kind is enabled by READ_ENABLE, WRITE_ENABLE or
    DELETE_ENABLE. A disabled tool is never registered, so the model can't see or call it.
    """
    enabled = {
        "read": settings.read_enabled,
        "write": settings.write_enabled,
        "delete": settings.delete_enabled,
    }

    def tool(kind: ToolKind) -> Callable[[F], F]:
        def decorate(fn: F) -> F:
            if enabled[kind]:
                mcp.tool()(fn)
            return fn

        return decorate

    return tool


def done(action: str, result: Any) -> dict[str, Any]:
    return {"status": "ok", "action": action, "result": result}
