import asyncio

import pytest

from .conftest import tool_fn, tool_names

US_ID = "a" * 32       # update set
USER_ID = "b" * 32     # integration user
NEW_ID = "c" * 32      # newly created record
PROGRESS_ID = "d" * 32
RESULTS_ID = "e" * 32

DEV_READ = {"list_dev_artifact_types", "list_dev_artifacts", "get_dev_artifact",
            "list_flows", "get_flow", "get_atf_run_status"}
DEV_WRITE = {"create_dev_artifact", "update_dev_artifact", "set_dev_artifact_active",
             "run_atf_suite"}
DEV_DELETE = {"delete_dev_artifact"}

BUSINESS_RULE = {
    "name": "Set VIP priority",
    "collection": "incident",
    "when": "before",
    "action_insert": "true",
    "script": "(function executeRule(current, previous) { current.priority = 1; })(current, previous);",
}


def table(name: str) -> str:
    return f"/api/now/table/{name}"


def instance(fake, *, production="false", update_set_state="in progress", captured=True):
    """Queue the responses a dev-tool write needs from a dev instance."""
    fake.add("GET", table("sys_properties"), {"result": [{"value": production}]})
    fake.add("GET", table("sys_db_object"), {"result": [{"sys_id": "x" * 32}]})
    fake.add("GET", table("sys_update_set"), {"result": [
        {"sys_id": US_ID, "name": "STRY0001 VIP", "state": update_set_state, "application": "global"}
    ]})
    fake.add("GET", table("sys_user"), {"result": [{"sys_id": USER_ID}]})
    fake.add("GET", table("sys_user_preference"), {"result": []})
    fake.add("POST", table("sys_user_preference"), {"result": {"sys_id": "p" * 32}})
    fake.add("GET", table("sys_update_xml"), {"result": [{"sys_id": "u" * 32}] if captured else []})


def run(fn, **kwargs):
    return asyncio.run(fn(**kwargs))


def create_approved(mcp, fields=None, **extra):
    create = tool_fn(mcp, "create_dev_artifact")
    args = {"type": "business_rule", "fields": fields or BUSINESS_RULE, "update_set": US_ID, **extra}
    preview = run(create, **args)
    assert preview["status"] == "confirmation_required"
    return preview, run(create, **args, confirmation_token=preview["confirmation_token"])


# ---- registration -------------------------------------------------------------

def test_dev_tools_are_off_by_default(make_server):
    mcp, _ = make_server()
    assert not tool_names(mcp) & (DEV_READ | DEV_WRITE | DEV_DELETE)


def test_read_only_gets_only_dev_read_tools(make_server):
    mcp, _ = make_server(enable_dev_tools=True, write_enabled=False, delete_enabled=False)
    names = tool_names(mcp)
    assert DEV_READ <= names
    assert not names & (DEV_WRITE | DEV_DELETE)


def test_write_without_delete_hides_dev_delete(make_server):
    mcp, _ = make_server(enable_dev_tools=True, delete_enabled=False)
    names = tool_names(mcp)
    assert (DEV_READ | DEV_WRITE) <= names
    assert not names & DEV_DELETE


def test_all_flags_on_gets_all_dev_tools(make_server):
    mcp, _ = make_server(enable_dev_tools=True)
    assert (DEV_READ | DEV_WRITE | DEV_DELETE) <= tool_names(mcp)


# ---- creating -----------------------------------------------------------------

def test_business_rule_is_created_inactive_in_the_update_set(make_server, fake):
    instance(fake)
    fake.add("POST", table("sys_script"), {"result": {"sys_id": NEW_ID}})
    mcp, _ = make_server(enable_dev_tools=True)

    preview, result = create_approved(mcp)

    # The preview shows the whole script and the update set before anything is written.
    assert preview["target"]["record"]["script"] == BUSINESS_RULE["script"]
    assert preview["target"]["update_set"] == "STRY0001 VIP"

    (post,) = fake.sent_to("POST", table("sys_script"))
    body = fake.body(post)
    assert body["active"] == "false"
    assert body["advanced"] == "true"
    assert body["script"] == BUSINESS_RULE["script"]

    prefs = {fake.body(r)["name"]: fake.body(r)["value"]
             for r in fake.sent_to("POST", table("sys_user_preference"))}
    assert prefs == {"sys_update_set": US_ID, "apps.current_app": "global"}

    assert result["status"] == "ok"
    assert result["result"]["sys_id"] == NEW_ID
    assert result["result"]["active"] is False
    assert result["result"]["captured_in_update_set"] is True


def test_nothing_is_written_before_approval(make_server, fake):
    instance(fake)
    mcp, _ = make_server(enable_dev_tools=True)
    run(tool_fn(mcp, "create_dev_artifact"),
        type="business_rule", fields=BUSINESS_RULE, update_set=US_ID)
    assert fake.sent("POST") == [] and fake.sent("PATCH") == []


@pytest.mark.parametrize(
    "fields, error",
    [
        ({**BUSINESS_RULE, "active": "true"}, "set_dev_artifact_active"),
        ({**BUSINESS_RULE, "sys_scope": "x"}, "Unknown fields"),
        ({"name": "No script", "collection": "incident", "when": "before"}, "needs"),
    ],
)
def test_bad_fields_are_rejected_before_any_request(make_server, fake, fields, error):
    mcp, _ = make_server(enable_dev_tools=True)
    with pytest.raises(ValueError, match=error):
        run(tool_fn(mcp, "create_dev_artifact"),
            type="business_rule", fields=fields, update_set=US_ID)
    assert fake.requests == []


def test_target_table_must_exist(make_server, fake):
    instance(fake)
    fake.routes[("GET", table("sys_db_object"))] = []
    fake.add("GET", table("sys_db_object"), {"result": []})
    mcp, _ = make_server(enable_dev_tools=True)
    with pytest.raises(ValueError, match="does not exist"):
        run(tool_fn(mcp, "create_dev_artifact"), type="business_rule",
            fields={**BUSINESS_RULE, "collection": "u_no_such_table"}, update_set=US_ID)


def test_production_instance_is_refused(make_server, fake):
    instance(fake, production="true")
    mcp, _ = make_server(enable_dev_tools=True)
    with pytest.raises(PermissionError, match="production"):
        run(tool_fn(mcp, "create_dev_artifact"),
            type="business_rule", fields=BUSINESS_RULE, update_set=US_ID)
    assert fake.sent("POST") == []


def test_production_can_be_allowed_explicitly(make_server, fake):
    instance(fake, production="true")
    mcp, _ = make_server(enable_dev_tools=True, allow_dev_tools_on_production=True)
    preview = run(tool_fn(mcp, "create_dev_artifact"),
                  type="business_rule", fields=BUSINESS_RULE, update_set=US_ID)
    assert preview["status"] == "confirmation_required"
    assert fake.sent_to("GET", table("sys_properties")) == []


def test_update_set_must_be_in_progress(make_server, fake):
    instance(fake, update_set_state="complete")
    mcp, _ = make_server(enable_dev_tools=True)
    with pytest.raises(ValueError, match="in progress"):
        run(tool_fn(mcp, "create_dev_artifact"),
            type="business_rule", fields=BUSINESS_RULE, update_set=US_ID)


def test_warns_when_change_is_not_captured(make_server, fake):
    instance(fake, captured=False)
    fake.add("POST", table("sys_script"), {"result": {"sys_id": NEW_ID}})
    mcp, _ = make_server(enable_dev_tools=True)
    _, result = create_approved(mcp)
    assert result["result"]["captured_in_update_set"] is False
    assert "not found in update set" in result["result"]["warning"]


def test_client_script_uses_its_own_table_and_fields(make_server, fake):
    instance(fake)
    fake.add("POST", table("sys_script_client"), {"result": {"sys_id": NEW_ID}})
    mcp, _ = make_server(enable_dev_tools=True)
    fields = {"name": "Warn on P1", "table": "incident", "type": "onChange",
              "field_name": "priority", "script": "function onChange() {}"}
    _, result = create_approved(mcp, fields=fields, type="client_script")
    (post,) = fake.sent_to("POST", table("sys_script_client"))
    assert fake.body(post) == {**fields, "active": "false"}
    assert result["status"] == "ok"


# ---- activating and changing ----------------------------------------------------

def test_activation_is_a_separate_approved_step(make_server, fake):
    instance(fake)
    fake.add("GET", table(f"sys_script/{NEW_ID}"),
             {"result": {"sys_id": NEW_ID, "name": "Set VIP priority", "active": "false",
                         "script": BUSINESS_RULE["script"]}})
    fake.add("PATCH", table(f"sys_script/{NEW_ID}"), {"result": {"sys_id": NEW_ID}})
    mcp, _ = make_server(enable_dev_tools=True)
    activate = tool_fn(mcp, "set_dev_artifact_active")
    args = {"type": "business_rule", "sys_id": NEW_ID, "active": True, "update_set": US_ID}

    preview = run(activate, **args)
    assert preview["target"]["active"] == {"current": "false", "new": True}
    assert fake.sent("PATCH") == []

    run(activate, **args, confirmation_token=preview["confirmation_token"])
    (patch,) = fake.sent("PATCH")
    assert fake.body(patch) == {"active": "true"}


def test_update_shows_old_and_new_script(make_server, fake):
    instance(fake)
    fake.add("GET", table(f"sys_script/{NEW_ID}"),
             {"result": {"name": "Set VIP priority", "script": "old()"}})
    mcp, _ = make_server(enable_dev_tools=True)
    preview = run(tool_fn(mcp, "update_dev_artifact"), type="business_rule", sys_id=NEW_ID,
                  fields={"script": "new()"}, update_set=US_ID)
    assert preview["target"]["changes"] == {"script": {"current": "old()", "new": "new()"}}


def test_types_without_active_flag_cannot_be_activated(make_server, fake):
    mcp, _ = make_server(enable_dev_tools=True)
    with pytest.raises(ValueError, match="no active flag"):
        run(tool_fn(mcp, "set_dev_artifact_active"), type="fix_script", sys_id=NEW_ID,
            active=True, update_set=US_ID)


# ---- ATF ------------------------------------------------------------------------

def test_run_atf_suite_uses_the_cicd_api(make_server, fake):
    fake.add("GET", table("sys_properties"), {"result": [{"value": "false"}]})
    fake.add("GET", table("sys_atf_test_suite"), {"result": [{"sys_id": US_ID}]})
    fake.add("POST", "/api/sn_cicd/testsuite/run", {"result": {
        "status": "0", "status_label": "Pending",
        "links": {"progress": {"id": PROGRESS_ID}},
    }})
    mcp, _ = make_server(enable_dev_tools=True)
    result = run(tool_fn(mcp, "run_atf_suite"), suite="Incident regression")
    (post,) = fake.sent("POST")
    assert post.url.params["test_suite_sys_id"] == US_ID
    assert result["progress_id"] == PROGRESS_ID
    assert result["status"] == "Pending"


def test_atf_status_includes_results_when_finished(make_server, fake):
    fake.add("GET", f"/api/sn_cicd/progress/{PROGRESS_ID}", {"result": {
        "status": "2", "status_label": "Successful", "percent_complete": 100,
        "status_message": "Suite passed", "links": {"results": {"id": RESULTS_ID}},
    }})
    fake.add("GET", f"/api/sn_cicd/testsuite/results/{RESULTS_ID}", {"result": {
        "test_suite_status": "success", "rolledup_test_success_count": 3,
    }})
    mcp, _ = make_server(enable_dev_tools=True, write_enabled=False, delete_enabled=False)
    status = run(tool_fn(mcp, "get_atf_run_status"), progress_id=PROGRESS_ID)
    assert status["status"] == "Successful"
    assert status["results"]["rolledup_test_success_count"] == 3


def test_atf_status_while_running_has_no_results(make_server, fake):
    fake.add("GET", f"/api/sn_cicd/progress/{PROGRESS_ID}", {"result": {
        "status": "1", "status_label": "Running", "percent_complete": 40,
        "links": {"results": {"id": RESULTS_ID}},
    }})
    mcp, _ = make_server(enable_dev_tools=True, write_enabled=False, delete_enabled=False)
    status = run(tool_fn(mcp, "get_atf_run_status"), progress_id=PROGRESS_ID)
    assert status["percent_complete"] == 40
    assert "results" not in status
