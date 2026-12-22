"""An offline asset lifecycle for the general executor. Joint QA must reject it."""
import json
from types import SimpleNamespace as NS
from urllib.parse import urlsplit

import pytest

from task_server.api_testing.contracts import case as contract
from task_server.api_testing.executor import HttpExecutor, HttpResponseData
from task_server.api_testing.services.environment_service import _PlaceholderResolver


BASE = "https://assets.example.invalid"
SESSION = "offline-example-session"
OWN = '$.records[?(@.id=="{{createdId}}")]'
LIST = dict(type="schema", operator="equals", expected={
    "type": "object", "required": ["records"], "properties": {"records": {"type": "array"}}})


def field(path, expected, operator="equals"):
    return dict(type="json_path", path=path, operator=operator, expected=expected)


def request(method, path, body=None):
    return dict(method=method, path=path, body=body, path_params={}, query={}, headers={}, cookies={})


def step(name, method, path, *checks, extract=None, condition=None, body=None):
    item = dict(name=name, request=request(method, path, body),
                assertions=[field("$.code", 0), *checks])
    if extract:
        target, selector = extract
        item["extractions"] = [dict(target=target, type="json_path", path=selector, required=True)]
    if condition:
        item.update(only_if_variable=condition, required_variables=[condition])
    return item


def asset_case():
    processing = contract._parse_processing(dict(setup_steps=[
        step("确认当前测试账号", "GET", "/me", field("$.account", "qa-owner"), extract=("owner", "$.account")),
        step("创建本次临时素材", "POST", "/assets", field("$.id", None, "exists"),
             field("$.id", r"^[A-Za-z0-9_-]+$", "matches"), body={"name": "test-asset"}, extract=("createdId", "$.id")),
    ], cleanup_steps=[
        step("重新核对唯一归属", "GET", "/assets", LIST, field(OWN + ".account", "{{owner}}"),
             extract=("verifiedId", OWN + ".id"), condition="createdId"),
        step("只删除已核实的素材", "DELETE", "/assets/{{verifiedId}}", condition="verifiedId"),
        step("确认本次素材已移除", "GET", "/assets", LIST, field(OWN, None, "not_exists"), condition="verifiedId"),
    ]))
    return NS(request=request("GET", "/assets/{{createdId}}"),
              assertions=[field("$.id", "{{createdId}}"), field("$.state", "ready")],
              processing=processing, data_rows=[], extractions=[], dependencies=[])


def runtime(revision, variables, service_name):
    assert (revision, service_name) == ("offline", "default")
    return NS(secrets={"token": SESSION}, headers={"Authorization": "Bearer " + SESSION},
              render=_PlaceholderResolver(variables).render, base_url_for=lambda _: BASE)


@pytest.mark.parametrize("fault,category,expected_calls", [
    ("stale_override", "cleanup", 4), ("stale_row", "cleanup", 4), ("stale_dependency", "cleanup", 4),
    ("none", "", 6), ("wrong_session", "setup", 1), ("missing_id", "setup", 2),
    ("empty_id", "setup", 2), ("wrong_owner", "cleanup", 4), ("absent", "cleanup", 4), ("duplicate", "cleanup", 4),
    ("delete_denied", "cleanup", 6), ("still_present", "cleanup", 6), ("missing_list", "cleanup", 6),
    ("wrong_state", "product_assertion", 6), ("joint", "environment", 0),
])
def test_asset_lifecycle_is_offline_and_read_only_joint_never_sends_it(fault, category, expected_calls):
    calls = []
    records = [dict(id="historical", account="qa-owner")]
    case = asset_case()
    stale = {"verifiedId": "historical"}
    if fault == "stale_row":
        case.data_rows = [NS(enabled=True, values=stale)]
    executor = HttpExecutor(NS(get_version=lambda _: case), NS(resolve_runtime=runtime))

    def transport(method, url, headers, body, **kwargs):
        assert url.startswith(BASE + "/") and headers["Authorization"] == "Bearer " + SESSION
        route = (method, urlsplit(url).path)
        calls.append(route)
        reply = {"code": 0}
        if route == ("GET", "/me"):
            reply["account"] = "other" if fault == "wrong_session" else "qa-owner"
        elif route == ("POST", "/assets"):
            assert json.loads(body) == {"name": "test-asset"}
            if fault == "empty_id":
                reply["id"] = ""
            elif fault != "missing_id":
                reply["id"] = "created-7"
                records.append(dict(id=reply["id"], account="other" if fault in ("wrong_owner", "stale_row", "stale_override", "stale_dependency") else "qa-owner"))
        elif route == ("GET", "/assets/created-7"):
            reply.update(id="created-7", state="failed" if fault == "wrong_state" else "ready")
        elif route == ("GET", "/assets"):
            if fault != "missing_list" or len(calls) == 4:
                reply["records"] = records[:1] if fault == "absent" else records.copy()
                if fault == "duplicate":
                    reply["records"].append(records[-1])
        elif route == ("DELETE", "/assets/created-7"):
            if fault == "delete_denied":
                reply["code"] = 403
            elif fault != "still_present":
                records.pop()
        else:
            pytest.fail(f"Unexpected offline request {route}")
        return HttpResponseData(200, {}, {}, json.dumps(reply), reply, 1, url)

    executor._request = transport
    result = executor.execute_case("assets", "offline", stale if fault == "stale_override" else {},
                                   dependency_overrides=stale if fault == "stale_dependency" else {},
                                   joint_read_only=fault == "joint")
    assert calls == [("GET", "/me"), ("POST", "/assets"), ("GET", "/assets/created-7"),
                     ("GET", "/assets"), ("DELETE", "/assets/created-7"), ("GET", "/assets")][:expected_calls]
    assert result.failure_category == category
    assert (result.status == "PASSED") == (fault == "none")
    assert SESSION not in json.dumps(result.to_dict())
    if fault in ("none", "wrong_state"):
        assert records == [dict(id="historical", account="qa-owner")]
