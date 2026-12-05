import pytest

from servicenow_admin_mcp.config import DEFAULT_ALLOWED_TABLES, ConfigError, Settings

BASE = {
    "SERVICENOW_INSTANCE_URL": "https://dev00000.service-now.com/",
    "SERVICENOW_USERNAME": "admin",
    "SERVICENOW_PASSWORD": "secret",
}


def test_defaults_are_safe():
    s = Settings.from_env(BASE)
    assert s.instance_url == "https://dev00000.service-now.com"
    assert s.auth_type == "basic"
    assert s.read_only is True
    assert s.allowed_tables == DEFAULT_ALLOWED_TABLES


def test_read_only_off_and_all_tables():
    s = Settings.from_env({**BASE, "READ_ONLY": "false", "ALLOWED_TABLES": "*"})
    assert s.read_only is False
    assert s.allowed_tables is None
    assert s.table_allowed("anything")


def test_custom_tables():
    s = Settings.from_env({**BASE, "ALLOWED_TABLES": "incident, problem"})
    assert s.allowed_tables == frozenset({"incident", "problem"})
    assert not s.table_allowed("sys_user")


@pytest.mark.parametrize(
    "env",
    [
        {},
        {"SERVICENOW_INSTANCE_URL": "dev00000.service-now.com"},
        {**BASE, "SERVICENOW_INSTANCE_URL": "http://dev00000.service-now.com"},  # plain HTTP
        {**BASE, "SERVICENOW_INSTANCE_URL": "ftp://dev00000.service-now.com"},
        {"SERVICENOW_INSTANCE_URL": "https://x.service-now.com"},  # basic without creds
        {**BASE, "SERVICENOW_AUTH_TYPE": "oauth"},  # oauth without client id
        {**BASE, "SERVICENOW_AUTH_TYPE": "kerberos"},
    ],
)
def test_invalid_config(env):
    with pytest.raises(ConfigError):
        Settings.from_env(env)


@pytest.mark.parametrize("url", ["http://localhost:8080", "http://127.0.0.1"])
def test_plain_http_allowed_only_for_localhost(url):
    assert Settings.from_env({**BASE, "SERVICENOW_INSTANCE_URL": url}).instance_url == url
