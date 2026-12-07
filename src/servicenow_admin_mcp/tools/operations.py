"""Scheduled jobs and system logs (sysauto_script, syslog)."""

from typing import Annotated, Any, Literal

from mcp.server.fastmcp import Context, FastMCP
from pydantic import Field

from ..client import ServiceNowClient, safe_value
from ..config import Settings
from ._common import ConfirmationToken, done, require_approval, tool_registrar

JOB_FIELDS = [
    "sys_id", "name", "active", "run_type", "run_time", "run_period",
    "run_dayofweek", "run_dayofmonth", "sys_updated_on",
]
LOG_LEVELS = {"error": "2", "warning": "1", "info": "0"}
MAX_MESSAGE = 1000


def register(mcp: FastMCP, sn: ServiceNowClient, settings: Settings) -> None:
    tool = tool_registrar(mcp, settings)

    @tool("read")
    async def list_scheduled_jobs(
        search: str = "", active_only: bool = True, limit: int = 50
    ) -> list[dict[str, Any]]:
        """List scheduled script jobs."""
        parts = ["active=true"] if active_only else []
        if search:
            parts.append(f"nameLIKE{safe_value(search)}")
        return await sn.query(
            "sysauto_script", "^".join(parts), fields=JOB_FIELDS, limit=limit, order_by="name"
        )

    @tool("read")
    async def list_system_logs(
        level: Literal["error", "warning", "info", "all"] = "error",
        source: Annotated[str, Field(description="Filter by log source, e.g. 'Evaluator'")] = "",
        minutes: Annotated[int, Field(ge=1, le=10080)] = 60,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List recent system log (syslog) entries, newest first."""
        parts = [f"sys_created_on>=javascript:gs.minutesAgoStart({int(minutes)})"]
        if level != "all":
            parts.append(f"level={LOG_LEVELS[level]}")
        if source:
            parts.append(f"sourceLIKE{safe_value(source)}")
        rows = await sn.query(
            "syslog", "^".join(parts), fields=["sys_created_on", "level", "source", "message"],
            limit=limit, order_by="-sys_created_on",
        )
        for row in rows:
            msg = row.get("message") or ""
            if len(msg) > MAX_MESSAGE:
                row["message"] = msg[:MAX_MESSAGE] + "…"
        return rows

    @tool("write")
    async def set_scheduled_job_active(
        job: Annotated[str, Field(description="Job name or sys_id")],
        active: bool,
        confirmation_token: ConfirmationToken = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """Turn a scheduled script job on or off. Needs approval."""
        sys_id = await sn.resolve("sysauto_script", job, ("name",))
        current = await sn.get("sysauto_script", sys_id, fields=JOB_FIELDS)
        blocked = await require_approval(
            ctx, "set_scheduled_job_active", f"{sys_id}:{active}",
            {**current, "new_active": active}, confirmation_token,
        )
        if blocked:
            return blocked
        await sn.update("sysauto_script", sys_id, {"active": str(active).lower()})
        return done("set_scheduled_job_active", {"sys_id": sys_id, "active": active})
