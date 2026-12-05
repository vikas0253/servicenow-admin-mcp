import asyncio

import httpx
import pytest

from servicenow_admin_mcp.http_auth import BearerAuthMiddleware

TOKEN = "t" * 40


async def ok_app(scope, receive, send):
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"ok"})


def get(headers: dict[str, str] | None = None) -> httpx.Response:
    async def run() -> httpx.Response:
        transport = httpx.ASGITransport(app=BearerAuthMiddleware(ok_app, TOKEN))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.get("/mcp", headers=headers or {})

    return asyncio.run(run())


def test_request_with_token_is_allowed():
    response = get({"Authorization": f"Bearer {TOKEN}"})
    assert response.status_code == 200
    assert response.text == "ok"


@pytest.mark.parametrize(
    "headers",
    [None, {"Authorization": "Bearer wrong"}, {"Authorization": TOKEN}],
)
def test_request_without_valid_token_is_rejected(headers):
    response = get(headers)
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_short_token_is_refused():
    with pytest.raises(ValueError):
        BearerAuthMiddleware(ok_app, "short")
