# ServiceNow Admin MCP

An [MCP](https://modelcontextprotocol.io) server that lets Claude (or any MCP client) help administer a ServiceNow instance: users, roles, groups, system properties, update sets, scheduled jobs, system logs, and a guarded generic Table API.

## Safety model

- **Read-only by default.** Three flags decide which tools exist at all. A disabled tool is never registered, so the model can't see or call it:

  | Flag | Default | Turns on |
  |---|---|---|
  | `READ_ENABLE` | `true` | Tools that only read (list, get, query, count, logs, flows, ATF status) |
  | `WRITE_ENABLE` | `false` | Tools that create or change records, including assigning roles, adding group members, activating code and running ATF |
  | `DELETE_ENABLE` | `false` | Tools that remove records: `delete_record`, `delete_dev_artifact`, `remove_role_from_user`, `remove_user_from_group` |

  The flags are independent: for example, `WRITE_ENABLE=true` with `DELETE_ENABLE=false` lets the AI create and update but never delete. `server_info` is always available and reports which flags are on.
- **Approval for destructive changes.** Deactivate, remove, delete, set property, complete update set and toggle job all need approval:
  - If the client supports MCP **elicitation**, the server asks the *user* directly through the client. The model never sees or answers that question.
  - Otherwise the tool returns `confirmation_required` with a preview and a **one-time `confirmation_token`**. The change happens only when the tool is called again with the same arguments and that token. A token works once, expires after 5 minutes, and only for the exact change it was issued for (same record, same new value).
- **HTTPS only.** `SERVICENOW_INSTANCE_URL` must use `https://`; plain `http://` is only accepted for `localhost`.
- **Authenticated HTTP transport.** The HTTP transports refuse to start without `MCP_AUTH_TOKEN`, and reject every request that doesn't send `Authorization: Bearer <token>`.
- **Table allowlist.** The generic table tools only touch tables listed in `ALLOWED_TABLES` (a sensible default list is built in).
- **No credentials through the model.** Passwords can't be set or read, and password-type properties are masked.
- **Least privilege.** Use a dedicated integration user with only the roles you need. ServiceNow ACLs still apply on top of all of this.

## Tools

| Area | Read (`READ_ENABLE`) | Write (`WRITE_ENABLE`) | Delete (`DELETE_ENABLE`) |
|---|---|---|---|
| Info | `server_info` (always on) | | |
| Users | `list_users`, `get_user` | `create_user`, `update_user`, `deactivate_user` | |
| Roles & groups | `list_roles`, `list_user_roles`, `list_groups`, `list_group_members` | `assign_role_to_user`, `add_user_to_group` | `remove_role_from_user`, `remove_user_from_group` |
| System properties | `list_system_properties`, `get_system_property` | `set_system_property` | |
| Update sets | `list_update_sets`, `get_update_set`, `list_update_set_changes` | `create_update_set`, `complete_update_set` | |
| Jobs & logs | `list_scheduled_jobs`, `list_system_logs` | `set_scheduled_job_active` | |
| Tables | `list_allowed_tables`, `query_table`, `get_record`, `count_records` | `create_record`, `update_record` | `delete_record` |

Users, roles, groups, jobs and update sets can be referred to by name (or user_name/email) as well as by sys_id.

## Developer tools (`ENABLE_DEV_TOOLS=true`)

For building on a **development instance**: business rules, script includes, client scripts, UI actions, UI policies (and their actions), UI scripts, scheduled scripts, fix scripts, ATF tests and suites, plus reading Flow Designer flows and running ATF suites.

| Read (`READ_ENABLE`) | Write (`WRITE_ENABLE`) | Delete (`DELETE_ENABLE`) |
|---|---|---|
| `list_dev_artifact_types`, `list_dev_artifacts`, `get_dev_artifact`, `list_flows`, `get_flow`, `get_atf_run_status` | `create_dev_artifact`, `update_dev_artifact`, `set_dev_artifact_active`, `run_atf_suite` | `delete_dev_artifact` |

Guardrails, because these tools write code that runs on your instance:

- **Off by default.** Nothing is registered unless `ENABLE_DEV_TOOLS=true`.
- **Never on production.** Refused when the instance has `glide.installation.production=true`, unless you set `ALLOW_DEV_TOOLS_ON_PRODUCTION=true`. Build in dev and promote with update sets.
- **Always in an update set.** Every write names an *in progress* update set. The server makes it the integration user's current update set and application, then checks `sys_update_xml` to confirm the change was captured, and warns if it wasn't.
- **Created inactive.** New artifacts always start with `active=false`. Turning code on is a separate, separately approved step (`set_dev_artifact_active`).
- **Approval for every write**, with the full script in the preview (and old vs new values for updates).
- **Fixed field lists.** Each type only accepts its known fields (see `list_dev_artifact_types`). `active`, `sys_scope` and anything unknown are rejected, and target tables must exist.

Not supported, on purpose or because ServiceNow offers no API for it:

- **Authoring Flow Designer flows.** Flows are stored across many internal tables and must be compiled by Flow Designer, so they can be listed and inspected but not created or edited here.
- **Adding ATF test steps.** Step inputs are stored in a structure the Table API can't safely write. Create tests and suites here, add steps in the ATF UI, then run the suite from here.
- **Running arbitrary scripts** (background scripts), and **ACLs**, which need elevated security roles.

`run_atf_suite` uses the CI/CD API and needs the `sn_cicd.sys_ci_automation` role (or admin).

## Setup

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/vikas0253/servicenow-admin-mcp.git
cd servicenow-admin-mcp
uv sync --extra dev
cp .env.example .env   # then fill in your instance and credentials
uv run --extra dev pytest
```

A free Personal Developer Instance from developer.servicenow.com is ideal for testing.

## Use with Claude Code

```bash
claude mcp add servicenow-admin \
  -e SERVICENOW_INSTANCE_URL=https://dev00000.service-now.com \
  -e SERVICENOW_USERNAME=integration.user \
  -e SERVICENOW_PASSWORD=... \
  -e READ_ENABLE=true \
  -- uv run --directory /path/to/servicenow-admin-mcp servicenow-admin-mcp
```

## Use with Claude Desktop

Add this to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "servicenow-admin": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/servicenow-admin-mcp", "servicenow-admin-mcp"],
      "env": {
        "SERVICENOW_INSTANCE_URL": "https://dev00000.service-now.com",
        "SERVICENOW_USERNAME": "integration.user",
        "SERVICENOW_PASSWORD": "...",
        "READ_ENABLE": "true"
      }
    }
  }
}
```

## Configuration

See [.env.example](.env.example). Supported auth: `basic`, `oauth` (password or client-credentials grant) and `api_key`. Set `MCP_TRANSPORT=streamable-http` to serve over HTTP on `MCP_HOST:MCP_PORT` instead of stdio. This requires a bearer token of at least 32 characters:

```bash
export MCP_AUTH_TOKEN=$(openssl rand -hex 32)
MCP_TRANSPORT=streamable-http uv run servicenow-admin-mcp
```

Clients then send `Authorization: Bearer $MCP_AUTH_TOKEN` to `http://127.0.0.1:8000/mcp`. To reach it from other machines, put it behind a TLS-terminating proxy rather than exposing it directly.

## Adding a tool

Add a function inside `register()` in the relevant module under `src/servicenow_admin_mcp/tools/`, decorated with `@tool("read")`, `@tool("write")` or `@tool("delete")` according to what it does. Give destructive ones `confirmation_token: ConfirmationToken = None` and `ctx: Context | None = None` parameters, then call `require_approval()` from `tools/_common.py` before making the change. A new module also needs adding to `MODULES` in `tools/__init__.py`.

## Acknowledgements

Inspired by [echelon-ai-labs/servicenow-mcp](https://github.com/echelon-ai-labs/servicenow-mcp).
