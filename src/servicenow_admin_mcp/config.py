"""Server settings, read from environment variables."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlparse

AUTH_TYPES = ("basic", "oauth", "api_key")
# Plain http:// is only accepted for these hosts (local mocks and tests).
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})

# Tables the generic table tools may touch when ALLOWED_TABLES is not set.
DEFAULT_ALLOWED_TABLES = frozenset(
    {
        "sys_user",
        "sys_user_group",
        "sys_user_role",
        "sys_user_has_role",
        "sys_user_grmember",
        "sys_properties",
        "sys_update_set",
        "sys_update_xml",
        "sysauto_script",
        "syslog",
        "sys_db_object",
        "sys_dictionary",
        "sys_security_acl",
        "incident",
        "change_request",
        "problem",
        "cmdb_ci",
    }
)


class ConfigError(ValueError):
    """Raised when the environment does not describe a usable configuration."""


def _as_bool(value: str | None, default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    instance_url: str
    auth_type: str = "basic"
    username: str | None = None
    password: str | None = None
    client_id: str | None = None
    client_secret: str | None = None
    api_key: str | None = None
    read_only: bool = True
    # None means every table is allowed.
    allowed_tables: frozenset[str] | None = DEFAULT_ALLOWED_TABLES
    timeout: float = 30.0

    def __post_init__(self) -> None:
        url = urlparse(self.instance_url)
        secure = url.scheme == "https" and bool(url.hostname)
        local = url.scheme == "http" and url.hostname in LOCAL_HOSTS
        if not (secure or local):
            raise ConfigError(
                "SERVICENOW_INSTANCE_URL must start with https:// "
                "(http:// is only allowed for localhost)"
            )
        if self.auth_type not in AUTH_TYPES:
            raise ConfigError(f"SERVICENOW_AUTH_TYPE must be one of {', '.join(AUTH_TYPES)}")
        if self.auth_type == "basic" and not (self.username and self.password):
            raise ConfigError("Basic auth needs SERVICENOW_USERNAME and SERVICENOW_PASSWORD")
        if self.auth_type == "oauth" and not (self.client_id and self.client_secret):
            raise ConfigError("OAuth needs SERVICENOW_CLIENT_ID and SERVICENOW_CLIENT_SECRET")
        if self.auth_type == "oauth" and bool(self.username) != bool(self.password):
            raise ConfigError("OAuth password grant needs both SERVICENOW_USERNAME and _PASSWORD")
        if self.auth_type == "api_key" and not self.api_key:
            raise ConfigError("API key auth needs SERVICENOW_API_KEY")

    def table_allowed(self, table: str) -> bool:
        return self.allowed_tables is None or table in self.allowed_tables

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env

        url = (env.get("SERVICENOW_INSTANCE_URL") or "").strip().rstrip("/")
        if not url:
            raise ConfigError("SERVICENOW_INSTANCE_URL is required")

        raw_tables = env.get("ALLOWED_TABLES")
        if raw_tables is None or raw_tables.strip() == "":
            allowed: frozenset[str] | None = DEFAULT_ALLOWED_TABLES
        elif raw_tables.strip() == "*":
            allowed = None
        else:
            allowed = frozenset(t.strip() for t in raw_tables.split(",") if t.strip())

        def opt(name: str) -> str | None:
            value = env.get(name)
            return value.strip() if value and value.strip() else None

        return cls(
            instance_url=url,
            auth_type=(env.get("SERVICENOW_AUTH_TYPE") or "basic").strip().lower(),
            username=opt("SERVICENOW_USERNAME"),
            password=opt("SERVICENOW_PASSWORD"),
            client_id=opt("SERVICENOW_CLIENT_ID"),
            client_secret=opt("SERVICENOW_CLIENT_SECRET"),
            api_key=opt("SERVICENOW_API_KEY"),
            read_only=_as_bool(env.get("READ_ONLY"), default=True),
            allowed_tables=allowed,
            timeout=float(env.get("SERVICENOW_TIMEOUT") or 30),
        )
