"""Developer tools: business rules, script includes, client scripts, UI actions,
UI policies, UI scripts, scheduled and fix scripts, ATF tests and suites, and flows.

Guardrails:
- Registered only when ENABLE_DEV_TOOLS=true, and then per READ_ENABLE, WRITE_ENABLE
  and DELETE_ENABLE like every other tool.
- Refused on production instances (glide.installation.production=true) unless
  ALLOW_DEV_TOOLS_ON_PRODUCTION=true. Build in sub-production, promote with update sets.
- Every write names an update set, which must be "in progress". The server makes it
  the integration user's current update set (and application), then checks that the
  change was actually captured in it.
- New records are always created inactive. Activating is a separate, approved step.
- Every write needs approval, and the preview shows the complete record, script included.
- Only the fields listed for each type can be written.
"""

import hashlib
import json
from dataclasses import dataclass
from typing import Annotated, Any, Literal, get_args

from mcp.server.fastmcp import Context, FastMCP
from pydantic import Field

from ..client import ServiceNowClient, ServiceNowError, check_sys_id, check_table, safe_value
from ..config import Settings
from ._common import ConfirmationToken, done, require_approval, tool_registrar

ArtifactKind = Literal[
    "business_rule",
    "script_include",
    "client_script",
    "ui_action",
    "ui_policy",
    "ui_policy_action",
    "ui_script",
    "scheduled_script",
    "fix_script",
    "atf_test",
    "atf_test_suite",
    "atf_suite_test",
]


@dataclass(frozen=True)
class ArtifactType:
    table: str
    label: str
    fields: frozenset[str]
    required: frozenset[str]
    name_field: str = "name"
    defaults: tuple[tuple[str, str], ...] = ()
    table_field: str | None = None  # field naming the table the artifact runs on
    has_active: bool = True


def _type(table: str, label: str, fields: list[str], required: list[str], **kw: Any) -> ArtifactType:
    return ArtifactType(table, label, frozenset(fields), frozenset(required), **kw)


ARTIFACT_TYPES: dict[str, ArtifactType] = {
    "business_rule": _type(
        "sys_script", "Business rule",
        ["name", "collection", "when", "order", "action_insert", "action_update",
         "action_delete", "action_query", "filter_condition", "condition", "script",
         "description"],
        ["name", "collection", "when", "script"],
        defaults=(("advanced", "true"),), table_field="collection",
    ),
    "script_include": _type(
        "sys_script_include", "Script include",
        ["name", "script", "description", "client_callable", "access"],
        ["name", "script"],
    ),
    "client_script": _type(
        "sys_script_client", "Client script",
        ["name", "table", "type", "field_name", "script", "description", "ui_type",
         "isolate_script", "global", "view"],
        ["name", "table", "type", "script"],
        table_field="table",
    ),
    "ui_action": _type(
        "sys_ui_action", "UI action",
        ["name", "table", "action_name", "script", "condition", "form_button", "form_link",
         "form_context_menu", "list_button", "list_context_menu", "client", "onclick",
         "hint", "order"],
        ["name", "table"],
        table_field="table",
    ),
    "ui_policy": _type(
        "sys_ui_policy", "UI policy",
        ["short_description", "table", "conditions", "on_load", "reverse_if_false",
         "run_scripts", "script_true", "script_false", "order", "global", "description"],
        ["short_description", "table"],
        name_field="short_description", table_field="table",
    ),
    "ui_policy_action": _type(
        "sys_ui_policy_action", "UI policy action",
        ["ui_policy", "table", "field", "mandatory", "visible", "disabled"],
        ["ui_policy", "field"],
        name_field="field", table_field="table", has_active=False,
    ),
    "ui_script": _type(
        "sys_ui_script", "UI script",
        ["name", "script", "description", "global", "ui_type"],
        ["name", "script"],
    ),
    "scheduled_script": _type(
        "sysauto_script", "Scheduled script job",
        ["name", "script", "run_type", "run_time", "run_period", "run_dayofweek",
         "run_dayofmonth", "conditional", "condition"],
        ["name", "script"],
    ),
    "fix_script": _type(
        "sys_script_fix", "Fix script",
        ["name", "script", "description", "record_for_rollback"],
        ["name", "script"],
        has_active=False,
    ),
    "atf_test": _type(
        "sys_atf_test", "ATF test", ["name", "description"], ["name"],
    ),
    "atf_test_suite": _type(
        "sys_atf_test_suite", "ATF test suite", ["name", "description"], ["name"],
    ),
    "atf_suite_test": _type(
        "sys_atf_test_suite_test", "Test in an ATF suite",
        ["test_suite", "test", "order"], ["test_suite", "test"],
        name_field="test", has_active=False,
    ),
}
assert set(ARTIFACT_TYPES) == set(get_args(ArtifactKind))

FLOW_FIELDS = [
    "sys_id", "name", "internal_name", "type", "status", "active", "sys_scope",
    "description", "sys_updated_on", "sys_updated_by",
]
AUDIT_FIELDS = {"sys_id", "sys_scope", "sys_updated_on", "sys_updated_by"}

UpdateSetRef = Annotated[
    str,
    Field(description="Name or sys_id of an 'in progress' update set that will capture the change"),
]
Fields = Annotated[
    dict[str, str],
    Field(description="Field values. Call list_dev_artifact_types to see the fields each type "
                      "accepts. Reference fields (e.g. ui_policy, test, test_suite) take sys_ids."),
]


def _key(*parts: Any) -> str:
    """Identify one exact change, so an approval can't be reused for a different one."""
    raw = json.dumps(parts, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def register(mcp: FastMCP, sn: ServiceNowClient, settings: Settings) -> None:
    tool = tool_registrar(mcp, settings)

    if not settings.enable_dev_tools:
        return

    cache: dict[str, Any] = {}

    def artifact(kind: str) -> ArtifactType:
        try:
            return ARTIFACT_TYPES[kind]
        except KeyError:
            raise ValueError(
                f"Unknown type {kind!r}. Use one of: {', '.join(sorted(ARTIFACT_TYPES))}"
            ) from None

    def check_fields(art: ArtifactType, fields: dict[str, str], creating: bool) -> None:
        if "active" in fields:
            raise ValueError("Use set_dev_artifact_active to turn an artifact on or off")
        if not fields:
            raise ValueError("Give at least one field")
        unknown = set(fields) - art.fields
        if unknown:
            raise ValueError(
                f"Unknown fields for {art.label}: {sorted(unknown)}. Allowed: {sorted(art.fields)}"
            )
        if creating:
            filled = {k for k, v in fields.items() if str(v).strip()}
            missing = art.required - filled
            if missing:
                raise ValueError(f"{art.label} needs: {sorted(missing)}")

    async def check_target_table(art: ArtifactType, fields: dict[str, str]) -> None:
        if not art.table_field or not fields.get(art.table_field):
            return
        table = check_table(fields[art.table_field])
        rows = await sn.query(
            "sys_db_object", f"name={table}", fields=["sys_id"], limit=1, display_value=False
        )
        if not rows:
            raise ValueError(f"Table {table!r} does not exist on this instance")

    async def ensure_not_production() -> None:
        if settings.allow_dev_tools_on_production:
            return
        if "production" not in cache:
            rows = await sn.query(
                "sys_properties", "name=glide.installation.production",
                fields=["value"], limit=1, display_value=False,
            )
            cache["production"] = bool(rows) and str(rows[0].get("value")).lower() == "true"
        if cache["production"]:
            raise PermissionError(
                "This instance is marked as production (glide.installation.production=true). "
                "Developer tools are disabled here: build in a sub-production instance and "
                "promote the update set."
            )

    async def in_progress_update_set(ref: str) -> dict[str, Any]:
        sys_id = await sn.resolve("sys_update_set", ref, ("name",))
        rows = await sn.query(
            "sys_update_set", f"sys_id={sys_id}",
            fields=["sys_id", "name", "state", "application"], limit=1, display_value=False,
        )
        if not rows:
            raise ServiceNowError(404, f"Update set {ref!r} not found")
        update_set = rows[0]
        if update_set.get("state") != "in progress":
            raise ValueError(
                f"Update set {update_set.get('name')!r} is {update_set.get('state')!r}; "
                "changes can only go into an 'in progress' update set"
            )
        return update_set

    async def integration_user_id() -> str:
        if "user_id" not in cache:
            rows = await sn.query(
                "sys_user", "sys_id=javascript:gs.getUserID()",
                fields=["sys_id"], limit=1, display_value=False,
            )
            if not rows:
                raise ServiceNowError(404, "Could not identify the integration user")
            cache["user_id"] = rows[0]["sys_id"]
        return cache["user_id"]

    async def set_preference(user_id: str, name: str, value: str) -> None:
        rows = await sn.query(
            "sys_user_preference", f"user={user_id}^name={name}",
            fields=["sys_id", "value"], limit=1, display_value=False,
        )
        if not rows:
            await sn.create(
                "sys_user_preference",
                {"user": user_id, "name": name, "value": value, "type": "string"},
            )
        elif rows[0].get("value") != value:
            await sn.update("sys_user_preference", rows[0]["sys_id"], {"value": value})

    async def switch_to(update_set: dict[str, Any]) -> None:
        """Make the update set (and its application) current for the integration user."""
        user_id = await integration_user_id()
        await set_preference(user_id, "sys_update_set", update_set["sys_id"])
        if update_set.get("application"):
            await set_preference(user_id, "apps.current_app", update_set["application"])
        sn.reset_session()

    async def capture_report(update_set: dict[str, Any], table: str, sys_id: str | None) -> dict[str, Any]:
        captured = False
        if sys_id:
            rows = await sn.query(
                "sys_update_xml", f"update_set={update_set['sys_id']}^name={table}_{sys_id}",
                fields=["sys_id"], limit=1, display_value=False,
            )
            captured = bool(rows)
        report: dict[str, Any] = {
            "update_set": update_set.get("name"),
            "captured_in_update_set": captured,
        }
        if not captured:
            report["warning"] = (
                f"The change was not found in update set {update_set.get('name')!r}. Check the "
                "integration user's current update set and application scope before relying on it."
            )
        return report

    # ---- read tools ---------------------------------------------------------

    @tool("read")
    async def list_dev_artifact_types() -> dict[str, Any]:
        """List the developer artifact types these tools support, with the fields each accepts."""
        return {
            kind: {
                "table": art.table,
                "label": art.label,
                "required": sorted(art.required),
                "fields": sorted(art.fields),
                "can_activate": art.has_active,
            }
            for kind, art in ARTIFACT_TYPES.items()
        }

    @tool("read")
    async def list_dev_artifacts(
        type: ArtifactKind,
        table: Annotated[str | None, Field(description="Only artifacts on this table")] = None,
        search: Annotated[str, Field(description="Matches the artifact's name")] = "",
        active_only: bool = False,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List developer artifacts of one type, most recently changed first."""
        art = artifact(type)
        parts = []
        if table:
            if not art.table_field:
                raise ValueError(f"{art.label} records are not tied to a table")
            parts.append(f"{art.table_field}={check_table(table)}")
        if search:
            parts.append(f"{art.name_field}LIKE{safe_value(search)}")
        if active_only and art.has_active:
            parts.append("active=true")
        fields = ["sys_id", art.name_field, "sys_scope", "sys_updated_on", "sys_updated_by"]
        if art.table_field:
            fields.append(art.table_field)
        if art.has_active:
            fields.append("active")
        return await sn.query(
            art.table, "^".join(parts), fields=fields, limit=limit, order_by="-sys_updated_on"
        )

    @tool("read")
    async def get_dev_artifact(type: ArtifactKind, sys_id: str) -> dict[str, Any]:
        """Get one developer artifact, including its full script."""
        art = artifact(type)
        fields = art.fields | AUDIT_FIELDS | {k for k, _ in art.defaults}
        if art.has_active:
            fields |= {"active"}
        return await sn.get(art.table, check_sys_id(sys_id), fields=sorted(fields))

    @tool("read")
    async def list_flows(
        search: str = "", active_only: bool = False, limit: int = 50
    ) -> list[dict[str, Any]]:
        """List Flow Designer flows and subflows (read-only; authoring flows isn't supported)."""
        parts = ["active=true"] if active_only else []
        if search:
            parts.append(f"nameLIKE{safe_value(search)}")
        return await sn.query(
            "sys_hub_flow", "^".join(parts), fields=FLOW_FIELDS, limit=limit,
            order_by="-sys_updated_on",
        )

    @tool("read")
    async def get_flow(
        flow: Annotated[str, Field(description="Flow name, internal name or sys_id")],
    ) -> dict[str, Any]:
        """Get a Flow Designer flow's details."""
        sys_id = await sn.resolve("sys_hub_flow", flow, ("name", "internal_name"))
        return await sn.get("sys_hub_flow", sys_id, fields=FLOW_FIELDS)

    @tool("read")
    async def get_atf_run_status(
        progress_id: Annotated[str, Field(description="progress_id returned by run_atf_suite")],
    ) -> dict[str, Any]:
        """Check an ATF suite run. Once it has finished, the suite results are included."""
        body = await sn.request("GET", f"/api/sn_cicd/progress/{check_sys_id(progress_id)}")
        progress = body.get("result", {})
        status: dict[str, Any] = {
            "status": progress.get("status_label"),
            "percent_complete": progress.get("percent_complete"),
            "message": progress.get("status_message"),
            "error": progress.get("error") or None,
        }
        results_id = ((progress.get("links") or {}).get("results") or {}).get("id")
        if results_id and progress.get("status_label") in ("Successful", "Failed", "Canceled"):
            results = await sn.request(
                "GET", f"/api/sn_cicd/testsuite/results/{check_sys_id(results_id)}"
            )
            status["results"] = results.get("result")
        return status

    # ---- write tools ----------------------------------------------------------

    @tool("write")
    async def create_dev_artifact(
        type: ArtifactKind,
        fields: Fields,
        update_set: UpdateSetRef,
        confirmation_token: ConfirmationToken = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """Create a business rule, script include, client script, UI action, UI policy,
        UI script, scheduled or fix script, or ATF test/suite. It is always created
        inactive and captured in the given update set. Needs approval."""
        art = artifact(type)
        check_fields(art, fields, creating=True)
        await ensure_not_production()
        await check_target_table(art, fields)
        target = await in_progress_update_set(update_set)
        record = {**dict(art.defaults), **fields}
        if art.has_active:
            record["active"] = "false"
        preview = {"type": art.label, "table": art.table, "update_set": target["name"], "record": record}
        blocked = await require_approval(
            ctx, "create_dev_artifact", _key(type, record, target["sys_id"]), preview,
            confirmation_token,
        )
        if blocked:
            return blocked
        await switch_to(target)
        created = await sn.create(art.table, record)
        sys_id = created.get("sys_id")
        report = await capture_report(target, art.table, sys_id)
        return done("create_dev_artifact", {
            "type": type, "table": art.table, "sys_id": sys_id,
            "active": False if art.has_active else None, **report,
        })

    @tool("write")
    async def update_dev_artifact(
        type: ArtifactKind,
        sys_id: str,
        fields: Fields,
        update_set: UpdateSetRef,
        confirmation_token: ConfirmationToken = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """Change fields (such as the script) on an existing developer artifact. The change
        is captured in the given update set. Needs approval, showing old and new values."""
        art = artifact(type)
        check_fields(art, fields, creating=False)
        check_sys_id(sys_id)
        await ensure_not_production()
        await check_target_table(art, fields)
        target = await in_progress_update_set(update_set)
        current = await sn.get(art.table, sys_id, fields=sorted(set(fields) | {art.name_field}))
        preview = {
            "type": art.label,
            "record": current.get(art.name_field),
            "update_set": target["name"],
            "changes": {k: {"current": current.get(k), "new": v} for k, v in fields.items()},
        }
        blocked = await require_approval(
            ctx, "update_dev_artifact", _key(type, sys_id, fields, target["sys_id"]), preview,
            confirmation_token,
        )
        if blocked:
            return blocked
        await switch_to(target)
        await sn.update(art.table, sys_id, fields)
        report = await capture_report(target, art.table, sys_id)
        return done("update_dev_artifact", {"type": type, "sys_id": sys_id,
                                            "fields": sorted(fields), **report})

    @tool("write")
    async def set_dev_artifact_active(
        type: ArtifactKind,
        sys_id: str,
        active: bool,
        update_set: UpdateSetRef,
        confirmation_token: ConfirmationToken = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """Turn a developer artifact on or off. This is when its code starts or stops
        running, so it is a separate step from creating it. Needs approval."""
        art = artifact(type)
        if not art.has_active:
            raise ValueError(f"{art.label} records have no active flag")
        check_sys_id(sys_id)
        await ensure_not_production()
        target = await in_progress_update_set(update_set)
        current = await get_dev_artifact(type, sys_id)
        preview = {
            "type": art.label,
            "record": current.get(art.name_field),
            "update_set": target["name"],
            "active": {"current": current.get("active"), "new": active},
            "details": current,
        }
        blocked = await require_approval(
            ctx, "set_dev_artifact_active", _key(type, sys_id, active, target["sys_id"]),
            preview, confirmation_token,
        )
        if blocked:
            return blocked
        await switch_to(target)
        await sn.update(art.table, sys_id, {"active": str(active).lower()})
        report = await capture_report(target, art.table, sys_id)
        return done("set_dev_artifact_active", {"type": type, "sys_id": sys_id,
                                                "active": active, **report})

    @tool("delete")
    async def delete_dev_artifact(
        type: ArtifactKind,
        sys_id: str,
        update_set: UpdateSetRef,
        confirmation_token: ConfirmationToken = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """Delete a developer artifact. The deletion is captured in the update set, so it
        is removed from other instances too when the update set is promoted. Needs approval."""
        art = artifact(type)
        check_sys_id(sys_id)
        await ensure_not_production()
        target = await in_progress_update_set(update_set)
        current = await get_dev_artifact(type, sys_id)
        preview = {"type": art.label, "update_set": target["name"], "record": current}
        blocked = await require_approval(
            ctx, "delete_dev_artifact", _key(type, sys_id, target["sys_id"]), preview,
            confirmation_token,
        )
        if blocked:
            return blocked
        await switch_to(target)
        await sn.delete(art.table, sys_id)
        report = await capture_report(target, art.table, sys_id)
        return done("delete_dev_artifact", {"type": type, "sys_id": sys_id, **report})

    @tool("write")
    async def run_atf_suite(
        suite: Annotated[str, Field(description="ATF test suite name or sys_id")],
    ) -> dict[str, Any]:
        """Start an ATF test suite run through the CI/CD API. Use get_atf_run_status to
        follow it. Needs the sn_cicd.sys_ci_automation role (or admin)."""
        await ensure_not_production()
        suite_id = await sn.resolve("sys_atf_test_suite", suite, ("name",))
        body = await sn.request(
            "POST", "/api/sn_cicd/testsuite/run", params={"test_suite_sys_id": suite_id}
        )
        run = body.get("result", {})
        return {
            "status": run.get("status_label"),
            "progress_id": ((run.get("links") or {}).get("progress") or {}).get("id"),
            "error": run.get("error") or None,
            "message": "Call get_atf_run_status with progress_id to follow the run.",
        }
