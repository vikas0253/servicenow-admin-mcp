from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from servicenow_admin_mcp.client import ServiceNowClient
from servicenow_admin_mcp.config import Settings
from servicenow_admin_mcp.server import build_server

INSTANCE = "https://dev00000.service-now.com"


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "instance_url": INSTANCE,
        "auth_type": "basic",
        "username": "admin",
        "password": "secret",
        "write_enabled": True,
        "delete_enabled": True,
        "allowed_tables": frozenset({"incident", "sys_user"}),
    }
    values.update(overrides)
    return Settings(**values)


class FakeServiceNow:
    """Mock transport: queue responses per (method, path) and record every request."""

    def __init__(self) -> None:
        self.routes: dict[tuple[str, str], list[httpx.Response]] = {}
        self.requests: list[httpx.Request] = []

    def add(self, method: str, path: str, body: Any = None, status: int = 200) -> None:
        response = httpx.Response(status, json=body) if body is not None else httpx.Response(status)
        self.routes.setdefault((method, path), []).append(response)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        queue = self.routes.get((request.method, request.url.path))
        if not queue:
            return httpx.Response(404, json={"error": {"message": f"no route {request.url.path}"}})
        return queue.pop(0) if len(queue) > 1 else queue[0]

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)

    def sent(self, method: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.method == method]

    def sent_to(self, method: str, path: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.method == method and r.url.path == path]

    @staticmethod
    def body(request: httpx.Request) -> Any:
        return json.loads(request.content)


@pytest.fixture
def fake() -> FakeServiceNow:
    return FakeServiceNow()


@pytest.fixture
def make_server(fake: FakeServiceNow):
    def _make(**overrides: Any):
        settings = make_settings(**overrides)
        client = ServiceNowClient(settings, transport=fake.transport())
        return build_server(settings, client), client

    return _make


def tool_fn(mcp, name: str):
    """The Python function behind a registered tool."""
    tool = mcp._tool_manager.get_tool(name)
    assert tool is not None, f"tool {name} is not registered"
    return tool.fn


def tool_names(mcp) -> set[str]:
    return {t.name for t in asyncio.run(mcp.list_tools())}
