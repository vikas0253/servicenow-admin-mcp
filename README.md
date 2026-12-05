# ServiceNow Admin MCP

An [MCP](https://modelcontextprotocol.io) server that lets Claude (or any MCP client) help administer a ServiceNow instance: users, roles, groups, system properties, update sets, scheduled jobs, system logs, and a guarded generic Table API.

## Safety model

- **Read-only by default.** Write tools aren't registered until `READ_ONLY=false`.
- **Approval for destructive changes.** Deactivate, remove, delete, set property, complete update set and toggle job all need approval:
  - If the client supports MCP **elicitation**, the server asks the *user* directly through the client. The model never sees or answers that question.
  - Otherwise the tool returns `confirmation_required` with a preview and a **one-time `confirmation_token`**. The change happens only when the tool is called again with the same arguments and that token. A token works once, expires after 5 minutes, and only for the exact change it was issued for (same record, same new value).
- **HTTPS only.** `SERVICENOW_INSTANCE_URL` must use `https://`; plain `http://` is only accepted for `localhost`.
- **Authenticated HTTP transport.** The HTTP transports refuse to start without `MCP_AUTH_TOKEN`, and reject every request that doesn't send `Authorization: Bearer <token>`.
- **Table allowlist.** The generic table tools only touch tables listed in `ALLOWED_TABLES` (a sensible default list is built in).
- **No credentials through the model.** Passwords can't be set or read, and password-type properties are masked.
- **Least privilege.** Use a dedicated integration user with only the roles you need. ServiceNow ACLs still apply on top of all of this.

## Tools

| Area | Read | Write (`READ_ONLY=false`) |
|---|---|---|
| Info | `server_info` | |
| Users | `list_users`, `get_user` | `create_user`, `update_user`, `deactivate_user` |
| Roles & groups | `list_roles`, `list_user_roles`, `list_groups`, `list_group_members` | `assign_role_to_user`, `remove_role_from_user`, `add_user_to_group`, `remove_user_from_group` |
| System properties | `list_system_properties`, `get_system_property` | `set_system_property` |
| Update sets | `list_update_sets`, `get_update_set`, `list_update_set_changes` | `create_update_set`, `complete_update_set` |
| Jobs & logs | `list_scheduled_jobs`, `list_system_logs` | `set_scheduled_job_active` |
| Tables | `list_allowed_tables`, `query_table`, `get_record`, `count_records` | `create_record`, `update_record`, `delete_record` |

Users, roles, groups, jobs and update sets can be referred to by name (or user_name/email) as well as by sys_id.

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
  -e READ_ONLY=true \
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
        "READ_ONLY": "true"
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

Add a function inside `register()` in the relevant module under `src/servicenow_admin_mcp/tools/`, decorated with `@mcp.tool()`. Put write tools after the `if settings.read_only: return` line, and give destructive ones `confirmation_token: ConfirmationToken = None` and `ctx: Context | None = None` parameters, then call `require_approval()` from `tools/_common.py` before making the change. A new module also needs adding to `MODULES` in `tools/__init__.py`.

## Acknowledgements

Inspired by [echelon-ai-labs/servicenow-mcp](https://github.com/echelon-ai-labs/servicenow-mcp).
