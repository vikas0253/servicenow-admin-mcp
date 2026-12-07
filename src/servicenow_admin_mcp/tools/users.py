"""User administration (sys_user)."""

from typing import Annotated, Any

from mcp.server.fastmcp import Context, FastMCP
from pydantic import Field

from ..client import ServiceNowClient, safe_value
from ..config import Settings
from ._common import ConfirmationToken, done, require_approval, tool_registrar

USER_FIELDS = [
    "sys_id",
    "user_name",
    "name",
    "email",
    "title",
    "department",
    "manager",
    "active",
    "locked_out",
    "last_login_time",
]
USER_KEYS = ("user_name", "email")
# Fields update_user must never write: credentials and security-sensitive flags.
PROTECTED_FIELDS = {"user_password", "password_needs_reset", "sys_id", "roles"}

UserRef = Annotated[str, Field(description="The user's sys_id, user_name or email")]


def register(mcp: FastMCP, sn: ServiceNowClient, settings: Settings) -> None:
    tool = tool_registrar(mcp, settings)

    @tool("read")
    async def list_users(
        search: Annotated[str, Field(description="Matches user_name, name or email")] = "",
        active_only: bool = True,
        limit: int = 20,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """List users, optionally filtered by a search term."""
        parts = []
        if active_only:
            parts.append("active=true")
        if search:
            s = safe_value(search)
            parts.append(f"user_nameLIKE{s}^ORnameLIKE{s}^ORemailLIKE{s}")
        return await sn.query(
            "sys_user", "^".join(parts), fields=USER_FIELDS, limit=limit, offset=offset,
            order_by="user_name",
        )

    @tool("read")
    async def get_user(user: UserRef) -> dict[str, Any]:
        """Get one user's details."""
        sys_id = await sn.resolve("sys_user", user, USER_KEYS)
        return await sn.get("sys_user", sys_id, fields=USER_FIELDS)

    @tool("write")
    async def create_user(
        user_name: str,
        first_name: str,
        last_name: str,
        email: str,
        title: str | None = None,
        department: Annotated[str | None, Field(description="Department sys_id or name")] = None,
        manager: Annotated[str | None, Field(description="Manager's sys_id, user_name or email")] = None,
    ) -> dict[str, Any]:
        """Create a user. No password is set; the user signs in through SSO or a reset."""
        # ServiceNow refuses duplicate user_names with an unhelpful "403 Operation Failed",
        # so check first (inactive users included) and say what already exists.
        existing = await sn.query(
            "sys_user", f"user_name={safe_value(user_name)}",
            fields=["sys_id", "name", "active"], limit=1,
        )
        if existing:
            user = existing[0]
            state = "active" if user.get("active") == "true" else "inactive"
            raise ValueError(
                f"A user with user_name {user_name!r} already exists "
                f"({user.get('name')}, {state}, sys_id {user.get('sys_id')}). "
                "Use update_user to change it, or pick another user_name."
            )
        data: dict[str, Any] = {
            "user_name": safe_value(user_name),
            "first_name": first_name,
            "last_name": last_name,
            "email": safe_value(email),
            "active": "true",
        }
        if title:
            data["title"] = title
        if department:
            data["department"] = department
        if manager:
            data["manager"] = await sn.resolve("sys_user", manager, USER_KEYS)
        created = await sn.create("sys_user", data)
        return done("create_user", {k: created.get(k) for k in USER_FIELDS if k in created})

    @tool("write")
    async def update_user(
        user: UserRef,
        fields: Annotated[
            dict[str, str],
            Field(description="Field names and new values, e.g. {'title': 'Lead'}"),
        ],
    ) -> dict[str, Any]:
        """Update fields on a user. Passwords and role fields cannot be changed here."""
        blocked = PROTECTED_FIELDS.intersection(fields)
        if blocked:
            raise ValueError(f"These fields cannot be changed with this tool: {sorted(blocked)}")
        if not fields:
            raise ValueError("Give at least one field to update")
        sys_id = await sn.resolve("sys_user", user, USER_KEYS)
        updated = await sn.update("sys_user", sys_id, fields)
        return done("update_user", {"sys_id": sys_id, **{k: updated.get(k) for k in fields}})

    @tool("write")
    async def deactivate_user(
        user: UserRef,
        confirmation_token: ConfirmationToken = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """Deactivate and lock out a user so they can no longer sign in. Needs approval."""
        sys_id = await sn.resolve("sys_user", user, USER_KEYS)
        current = await sn.get("sys_user", sys_id, fields=USER_FIELDS)
        blocked = await require_approval(ctx, "deactivate_user", sys_id, current, confirmation_token)
        if blocked:
            return blocked
        await sn.update("sys_user", sys_id, {"active": "false", "locked_out": "true"})
        return done("deactivate_user", {"sys_id": sys_id, "active": False, "locked_out": True})
