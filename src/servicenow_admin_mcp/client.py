"""Small async client for the ServiceNow Table and Aggregate REST APIs."""

from __future__ import annotations

import re
import time
from typing import Any

import httpx

from .config import Settings

SYS_ID_RE = re.compile(r"^[0-9a-f]{32}$")
TABLE_RE = re.compile(r"^[a-z0-9_]+$")
FIELD_RE = re.compile(r"^[a-z0-9_.]+$")  # allows dot-walking, e.g. assigned_to.department
MAX_LIMIT = 100


class ServiceNowError(RuntimeError):
    def __init__(self, status: int, message: str, detail: str | None = None) -> None:
        super().__init__(f"ServiceNow error {status}: {message}" + (f" ({detail})" if detail else ""))
        self.status = status
        self.message = message
        self.detail = detail


def safe_value(value: str) -> str:
    """Reject characters that would change the meaning of an encoded query."""
    if "^" in value or "\n" in value or "\r" in value:
        raise ValueError("Values may not contain '^' or line breaks")
    return value.strip()


def check_table(table: str) -> str:
    if not TABLE_RE.match(table):
        raise ValueError(f"Invalid table name: {table!r}")
    return table


def check_sys_id(sys_id: str) -> str:
    if not SYS_ID_RE.match(sys_id):
        raise ValueError(f"Invalid sys_id: {sys_id!r} (expected 32 lowercase hex characters)")
    return sys_id


def clamp_limit(limit: int) -> int:
    return max(1, min(int(limit), MAX_LIMIT))


def _error_from(response: httpx.Response) -> ServiceNowError:
    message, detail = response.reason_phrase or "request failed", None
    try:
        err = response.json().get("error") or {}
        message = err.get("message") or message
        detail = err.get("detail") or None
    except (ValueError, AttributeError):
        detail = response.text[:300] or None
    return ServiceNowError(response.status_code, message, detail)


class ServiceNowClient:
    def __init__(
        self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self.settings = settings
        self._http = httpx.AsyncClient(
            base_url=settings.instance_url,
            timeout=settings.timeout,
            transport=transport,
            headers={"Accept": "application/json"},
        )
        self._token: str | None = None
        self._token_expires = 0.0

    async def aclose(self) -> None:
        await self._http.aclose()

    def reset_session(self) -> None:
        """Drop the ServiceNow session cookie so the next request starts a new session.

        Needed after changing user preferences such as the current update set, which
        ServiceNow reads when a session starts.
        """
        self._http.cookies.clear()

    # ---- auth -----------------------------------------------------------

    async def _fetch_token(self) -> None:
        s = self.settings
        data = {"client_id": s.client_id, "client_secret": s.client_secret}
        if s.username:
            data.update(grant_type="password", username=s.username, password=s.password)
        else:
            data["grant_type"] = "client_credentials"
        response = await self._http.post("/oauth_token.do", data=data)
        if response.status_code >= 400:
            raise ServiceNowError(response.status_code, "OAuth token request failed")
        body = response.json()
        self._token = body["access_token"]
        self._token_expires = time.monotonic() + int(body.get("expires_in", 1800)) - 60

    async def _auth(self) -> tuple[dict[str, str], httpx.Auth | None]:
        s = self.settings
        if s.auth_type == "basic":
            return {}, httpx.BasicAuth(s.username or "", s.password or "")
        if s.auth_type == "api_key":
            return {"x-sn-apikey": s.api_key or ""}, None
        if self._token is None or time.monotonic() >= self._token_expires:
            await self._fetch_token()
        return {"Authorization": f"Bearer {self._token}"}, None

    # ---- core request -----------------------------------------------------

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        headers, auth = await self._auth()
        response = await self._http.request(
            method, path, params=params, json=json, headers=headers, auth=auth
        )
        if response.status_code == 401 and self.settings.auth_type == "oauth":
            self._token = None  # token revoked or expired early: refresh once
            headers, auth = await self._auth()
            response = await self._http.request(
                method, path, params=params, json=json, headers=headers, auth=auth
            )
        if response.status_code >= 400:
            raise _error_from(response)
        if response.status_code == 204 or not response.content:
            return {}
        return response.json()

    # ---- Table API ---------------------------------------------------------

    async def query(
        self,
        table: str,
        query: str = "",
        *,
        fields: list[str] | None = None,
        limit: int = 20,
        offset: int = 0,
        order_by: str | None = None,
        display_value: bool = True,
    ) -> list[dict[str, Any]]:
        """Query a table. `order_by` may start with '-' for descending order."""
        if order_by:
            direction = "ORDERBYDESC" if order_by.startswith("-") else "ORDERBY"
            clause = direction + safe_value(order_by.lstrip("-"))
            query = f"{query}^{clause}" if query else clause
        params: dict[str, Any] = {
            "sysparm_limit": clamp_limit(limit),
            "sysparm_offset": max(0, int(offset)),
            "sysparm_display_value": "true" if display_value else "false",
            "sysparm_exclude_reference_link": "true",
        }
        if query:
            params["sysparm_query"] = query
        if fields:
            params["sysparm_fields"] = ",".join(fields)
        body = await self.request("GET", f"/api/now/table/{check_table(table)}", params=params)
        return body.get("result", [])

    async def get(
        self, table: str, sys_id: str, *, fields: list[str] | None = None
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "sysparm_display_value": "true",
            "sysparm_exclude_reference_link": "true",
        }
        if fields:
            params["sysparm_fields"] = ",".join(fields)
        path = f"/api/now/table/{check_table(table)}/{check_sys_id(sys_id)}"
        body = await self.request("GET", path, params=params)
        return body.get("result", {})

    async def create(self, table: str, data: dict[str, Any]) -> dict[str, Any]:
        body = await self.request("POST", f"/api/now/table/{check_table(table)}", json=data)
        return body.get("result", {})

    async def update(self, table: str, sys_id: str, data: dict[str, Any]) -> dict[str, Any]:
        path = f"/api/now/table/{check_table(table)}/{check_sys_id(sys_id)}"
        body = await self.request("PATCH", path, json=data)
        return body.get("result", {})

    async def delete(self, table: str, sys_id: str) -> None:
        await self.request("DELETE", f"/api/now/table/{check_table(table)}/{check_sys_id(sys_id)}")

    async def resolve(self, table: str, value: str, key_fields: tuple[str, ...]) -> str:
        """Return the sys_id of the single record whose key field equals `value`."""
        value = value.strip()
        if SYS_ID_RE.match(value):
            return value
        value = safe_value(value)
        query = "^OR".join(f"{field}={value}" for field in key_fields)
        rows = await self.query(table, query, fields=["sys_id"], limit=2, display_value=False)
        if not rows:
            raise ServiceNowError(404, f"No {table} record matches {value!r}")
        if len(rows) > 1:
            raise ServiceNowError(409, f"{value!r} matches several {table} records; use the sys_id")
        return rows[0]["sys_id"]

    # ---- Aggregate API -----------------------------------------------------

    async def count(
        self, table: str, query: str = "", group_by: str | None = None
    ) -> list[dict[str, Any]] | dict[str, Any]:
        params: dict[str, Any] = {"sysparm_count": "true"}
        if query:
            params["sysparm_query"] = query
        if group_by:
            if not FIELD_RE.match(group_by):
                raise ValueError(f"Invalid field name: {group_by!r}")
            params["sysparm_group_by"] = group_by
        body = await self.request("GET", f"/api/now/stats/{check_table(table)}", params=params)
        return body.get("result", {})
