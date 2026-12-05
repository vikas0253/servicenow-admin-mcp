"""Generic Table API access, limited to ALLOWED_TABLES."""

from typing import Annotated, Any

from mcp.server.fastmcp import Context, FastMCP
from pydantic import Field

from ..client import ServiceNowClient
from ..config import Settings
from ._common import ConfirmationToken, done, require_approval

Query = Annotated[
    str,
    Field(description="ServiceNow encoded query, e.g. 'active=true^priority=1'. Empty for all."),
]


def register(mcp: FastMCP, sn: ServiceNowClient, settings: Settings) -> None:
    def allowed(table: str) -> str:
        if not settings.table_allowed(table):
            raise PermissionError(
                f"Table {table!r} is not in ALLOWED_TABLES. Ask the server's owner to add it."
            )
        return table

    @mcp.tool()
    async def list_allowed_tables() -> list[str] | str:
        """List the tables the generic table tools may use."""
        return "all" if settings.allowed_tables is None else sorted(settings.allowed_tables)

    @mcp.tool()
    async def query_table(
        table: str,
        query: Query = "",
        fields: Annotated[list[str] | None, Field(description="Fields to return; default all")] = None,
        limit: int = 20,
        offset: int = 0,
        order_by: Annotated[str | None, Field(description="Field; prefix '-' for descending")] = None,
    ) -> list[dict[str, Any]]:
        """Query records from an allowed table."""
        return await sn.query(
            allowed(table), query, fields=fields, limit=limit, offset=offset, order_by=order_by
        )

    @mcp.tool()
    async def get_record(table: str, sys_id: str, fields: list[str] | None = None) -> dict[str, Any]:
        """Get one record from an allowed table."""
        return await sn.get(allowed(table), sys_id, fields=fields)

    @mcp.tool()
    async def count_records(
        table: str,
        query: Query = "",
        group_by: Annotated[str | None, Field(description="Field to group counts by")] = None,
    ) -> Any:
        """Count records in an allowed table, optionally grouped by a field."""
        return await sn.count(allowed(table), query, group_by)

    if settings.read_only:
        return

    @mcp.tool()
    async def create_record(table: str, data: dict[str, Any]) -> dict[str, Any]:
        """Create a record in an allowed table."""
        created = await sn.create(allowed(table), data)
        return done("create_record", {"table": table, "sys_id": created.get("sys_id")})

    @mcp.tool()
    async def update_record(table: str, sys_id: str, data: dict[str, Any]) -> dict[str, Any]:
        """Update fields on a record in an allowed table."""
        await sn.update(allowed(table), sys_id, data)
        return done("update_record", {"table": table, "sys_id": sys_id, "fields": sorted(data)})

    @mcp.tool()
    async def delete_record(
        table: str,
        sys_id: str,
        confirmation_token: ConfirmationToken = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """Delete a record from an allowed table. This cannot be undone. Needs approval."""
        allowed(table)
        current = await sn.get(table, sys_id)
        blocked = await require_approval(
            ctx, "delete_record", f"{table}:{sys_id}", current, confirmation_token
        )
        if blocked:
            return blocked
        await sn.delete(table, sys_id)
        return done("delete_record", {"table": table, "sys_id": sys_id})
