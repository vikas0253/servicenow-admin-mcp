"""Roles and groups (sys_user_role, sys_user_has_role, sys_user_group, sys_user_grmember)."""

from typing import Annotated, Any

from mcp.server.fastmcp import Context, FastMCP
from pydantic import Field

from ..client import ServiceNowClient, safe_value
from ..config import Settings
from ._common import ConfirmationToken, done, require_approval, tool_registrar
from .users import USER_KEYS, UserRef

RoleRef = Annotated[str, Field(description="Role name (e.g. 'itil') or sys_id")]
GroupRef = Annotated[str, Field(description="Group name or sys_id")]


def register(mcp: FastMCP, sn: ServiceNowClient, settings: Settings) -> None:
    tool = tool_registrar(mcp, settings)

    async def user_id(user: str) -> str:
        return await sn.resolve("sys_user", user, USER_KEYS)

    async def role_id(role: str) -> str:
        return await sn.resolve("sys_user_role", role, ("name",))

    async def group_id(group: str) -> str:
        return await sn.resolve("sys_user_group", group, ("name",))

    @tool("read")
    async def list_roles(search: str = "", limit: int = 50) -> list[dict[str, Any]]:
        """List roles, optionally filtered by name."""
        query = f"nameLIKE{safe_value(search)}" if search else ""
        return await sn.query(
            "sys_user_role", query,
            fields=["sys_id", "name", "description", "elevated_privilege", "assignable_by"],
            limit=limit, order_by="name",
        )

    @tool("read")
    async def list_user_roles(user: UserRef, include_inherited: bool = True) -> list[dict[str, Any]]:
        """List a user's roles. Inherited roles come from groups or other roles."""
        query = f"user={await user_id(user)}"
        if not include_inherited:
            query += "^inherited=false"
        return await sn.query(
            "sys_user_has_role", query,
            fields=["sys_id", "role", "inherited", "granted_by", "state"], limit=100,
        )

    @tool("read")
    async def list_groups(search: str = "", active_only: bool = True, limit: int = 50) -> list[dict[str, Any]]:
        """List groups, optionally filtered by name."""
        parts = ["active=true"] if active_only else []
        if search:
            parts.append(f"nameLIKE{safe_value(search)}")
        return await sn.query(
            "sys_user_group", "^".join(parts),
            fields=["sys_id", "name", "description", "manager", "email", "active"],
            limit=limit, order_by="name",
        )

    @tool("read")
    async def list_group_members(group: GroupRef, limit: int = 100) -> list[dict[str, Any]]:
        """List the members of a group."""
        return await sn.query(
            "sys_user_grmember", f"group={await group_id(group)}",
            fields=["sys_id", "user", "user.user_name", "user.email"], limit=limit,
        )

    @tool("write")
    async def assign_role_to_user(user: UserRef, role: RoleRef) -> dict[str, Any]:
        """Give a user a role directly. Elevated roles such as security_admin
        may be refused by the instance unless the integration user is allowed."""
        uid, rid = await user_id(user), await role_id(role)
        existing = await sn.query(
            "sys_user_has_role", f"user={uid}^role={rid}^inherited=false",
            fields=["sys_id"], limit=1, display_value=False,
        )
        if existing:
            return done("assign_role_to_user", {"already_assigned": True, "sys_id": existing[0]["sys_id"]})
        created = await sn.create("sys_user_has_role", {"user": uid, "role": rid})
        return done("assign_role_to_user", {"sys_id": created.get("sys_id"), "user": uid, "role": rid})

    @tool("delete")
    async def remove_role_from_user(
        user: UserRef,
        role: RoleRef,
        confirmation_token: ConfirmationToken = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """Remove a role the user was given directly. Roles inherited from a group
        must be removed by taking the user out of that group. Needs approval."""
        uid, rid = await user_id(user), await role_id(role)
        rows = await sn.query(
            "sys_user_has_role", f"user={uid}^role={rid}^inherited=false",
            fields=["sys_id"], limit=1, display_value=False,
        )
        if not rows:
            return {
                "status": "not_found",
                "message": "The user has no direct assignment of this role. "
                "If they still have it, it is inherited; use list_user_roles to see from where.",
            }
        blocked = await require_approval(
            ctx, "remove_role_from_user", f"{uid}:{rid}", {"user": user, "role": role},
            confirmation_token,
        )
        if blocked:
            return blocked
        await sn.delete("sys_user_has_role", rows[0]["sys_id"])
        return done("remove_role_from_user", {"user": uid, "role": rid})

    @tool("write")
    async def add_user_to_group(user: UserRef, group: GroupRef) -> dict[str, Any]:
        """Add a user to a group. The user inherits the group's roles."""
        uid, gid = await user_id(user), await group_id(group)
        existing = await sn.query(
            "sys_user_grmember", f"user={uid}^group={gid}", fields=["sys_id"], limit=1,
            display_value=False,
        )
        if existing:
            return done("add_user_to_group", {"already_member": True, "sys_id": existing[0]["sys_id"]})
        created = await sn.create("sys_user_grmember", {"user": uid, "group": gid})
        return done("add_user_to_group", {"sys_id": created.get("sys_id"), "user": uid, "group": gid})

    @tool("delete")
    async def remove_user_from_group(
        user: UserRef,
        group: GroupRef,
        confirmation_token: ConfirmationToken = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """Remove a user from a group. They lose the roles inherited from it. Needs approval."""
        uid, gid = await user_id(user), await group_id(group)
        rows = await sn.query(
            "sys_user_grmember", f"user={uid}^group={gid}", fields=["sys_id"], limit=1,
            display_value=False,
        )
        if not rows:
            return {"status": "not_found", "message": "The user is not a member of this group."}
        blocked = await require_approval(
            ctx, "remove_user_from_group", f"{uid}:{gid}", {"user": user, "group": group},
            confirmation_token,
        )
        if blocked:
            return blocked
        await sn.delete("sys_user_grmember", rows[0]["sys_id"])
        return done("remove_user_from_group", {"user": uid, "group": gid})
