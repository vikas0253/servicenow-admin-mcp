"""Bearer-token authentication for the HTTP transports (streamable-http and SSE)."""

from __future__ import annotations

import hmac
from typing import Any

MIN_TOKEN_LENGTH = 32

ASGIApp = Any


class BearerAuthMiddleware:
    """ASGI middleware that rejects any HTTP request without the expected bearer token.

    Lifespan events pass straight through so the wrapped MCP app can start and stop.
    """

    def __init__(self, app: ASGIApp, token: str) -> None:
        if len(token) < MIN_TOKEN_LENGTH:
            raise ValueError(f"The auth token must be at least {MIN_TOKEN_LENGTH} characters")
        self.app = app
        self._expected = f"Bearer {token}".encode()

    def _authorized(self, scope: dict[str, Any]) -> bool:
        for name, value in scope.get("headers") or []:
            if name.lower() == b"authorization":
                # Constant-time comparison so the token can't be guessed by timing.
                return hmac.compare_digest(value, self._expected)
        return False

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] == "http" and not self._authorized(scope):
            await send(
                {
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"www-authenticate", b"Bearer"),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": b'{"error":"unauthorized"}'})
            return
        if scope["type"] == "websocket" and not self._authorized(scope):
            await send({"type": "websocket.close", "code": 1008})
            return
        await self.app(scope, receive, send)
