"""Offline Feishu Project delivery using real SQLite idempotency and synthetic transport."""
from concurrent.futures import ThreadPoolExecutor
import json
from types import SimpleNamespace
import threading

import pytest

from task_server import identity
from task_server.services import feishu_project_defects as defects, requirement_api_defects as tickets
from task_server.services.operation_attribution import actor_context
from task_server.services.ui_execution_contract import AccessDenied
from test_requirement_api_joint import work


ACTOR = dict(kind="user", username="qa", user_id="u", display_name="tester")
RUN = "ccf6adf9-67c5-4ded-8d07-096e89c72741"
CASE = "1f14b33d-c606-4309-a456-96dabb557641"


@pytest.fixture
def flow(monkeypatch, tmp_path):
    target = dict(project_key="group", project_slug="qa", work_item_type_key="issue",
                  evidence_field="evidence", requirement_link_field="story", rules=[],
                  developer_assignment=dict(requirement_type="story", developer_field="dev", assignee_field="owner"))
    config = tmp_path / "defects.json"
    def write():
        config.write_text(json.dumps(dict(apps={"app": target})))
    write()
    database = tmp_path / "db" / "work.sqlite"
    monkeypatch.setenv("TASK_UI_EXECUTION_DB", str(database))
    monkeypatch.setenv("MIDSCENE_FEISHU_DEFECT_CONFIG", str(config))
    monkeypatch.setenv("TASK_PUBLIC_BASE_URL", "https://workbench.example.test")
    for name in defects.project.CREDENTIALS:
        monkeypatch.setenv(name, "fake-secret-no-network")
    profile = dict(user_id="u", status="active", permissions=["api.view", "platform.notify"], scope={"ui_apps": ["app"]})
    monkeypatch.setattr(identity, "get_access_profile", lambda name: profile)
    build = dict(platform="android", build_id="543", version_name="2.0.8", version_code="61",
                 environment="qa", package="app.android", source_id="source")
    context = dict(project="group", story="42", app_id="app", version_id="208", builds=[build], job_id="job1")
    scenario = dict(id="balance", title="核对可用积分", source_ref="P1", kind="normal", precondition="已有积分",
                    steps=["打开积分明细"], expected="可用积分为 19", baseline_id="base1", assertion_path="$.data.balance")
    scenarios = [scenario, dict(scenario, id="shown", title="确认展示", assertion_path="$.data.visible",
                                expected="可见积分入口")]
    plan = dict(baseline_id="base1", case_version_id="v1", endpoint_id="e1", path="/balance", scenarios=scenarios)
    case = dict(execution_case_id=CASE, case_version_id="v1", endpoint_id="e1", path="/balance", name="secret-name",
                status="FAILED", failure_category="product_assertion", assertions_checked=3, defect_eligible=True,
                failed_scenario_ids=["balance"], scenarios=[dict(scenario, status="FAILED"),
                                                           dict(scenarios[1], status="PASSED")],
                sanitized_result={"body": "Bearer must-not-escape"})
    result = dict(status="api_failed", api_execution_id=RUN, api_target=context, api_evidence_verified=True,
                  api_plan=[plan], api_cases=[case])
    remote = SimpleNamespace(calls=[], issue=None, dev=["user1"], lose_id=False, alter={}, ambiguous=False)
    def post(path, payload, headers=None):
        remote.calls.append((path, payload))
        if path.endswith("/plugin_token"):
            return {"error": {"code": 0}, "data": {"token": "fixture"}}
        if path.endswith("/story/query"):
            return dict(err_code=0, data=[dict(id=42, project_key="group", work_item_type_key="story",
                                                fields=[dict(field_key="dev", field_value=remote.dev)])])
        if path.endswith("/create"):
            remote.issue = dict(id=871, project_key="group", work_item_type_key="issue",
                                name=payload["name"], fields=payload["field_value_pairs"])
            return dict(err_code=0, data=None if remote.lose_id else 871)
        if path.endswith("/filter"):
            return dict(err_code=0, data=[remote.issue] * (2 if remote.ambiguous else 1) if remote.issue else [])
        assert path.endswith("/issue/query") and payload["work_item_ids"] == [871]
        return dict(err_code=0, data=[{**remote.issue, **remote.alter}])
    monkeypatch.setattr(defects.project, "_post", post)
    with actor_context(ACTOR):
        yield SimpleNamespace(result=result, remote=remote, case=case, target=target, profile=profile,
                              write=write, plan=plan, db=database, context=context)


def preview(flow):
    return tickets.preview(ACTOR, flow.result, CASE)


def submit(flow, state):
    return tickets.submit(ACTOR, flow.result, CASE, state["fingerprint"])


def creates(flow):
    return [body for path, body in flow.remote.calls if path.endswith("/create")]


def test_read_only_preview_and_one_linked_ticket_after_confirmation(flow):
    first = preview(flow)
    assert first["status"] == "ready" and len(first["fingerprint"]) == 64
    assert preview(flow) == first and not flow.db.exists() and not flow.remote.calls
    desc = first["description"]
    assert all(value in desc for value in ("42", "543", "2.0.8", "GET /balance", "P1", "已有积分",
                                          "可用积分为 19", "$.data.balance", "executionId="+RUN, "executionCaseId="+CASE))
    assert all(value not in desc for value in ("Bearer", "secret-name", "must-not-escape", "可见积分入口"))
    submitted = submit(flow, first)
    assert submitted == dict(status="submitted", issue_id=871, issue_url="https://project.feishu.cn/qa/issue/detail/871")
    fields = {f["field_key"]: f["field_value"] for f in creates(flow)[0]["field_value_pairs"]}
    assert fields == dict(owner="user1", story=42, evidence=desc)
    assert any(path.endswith("/issue/query") for path, _ in flow.remote.calls)
    count = len(flow.remote.calls)
    assert submit(flow, first) == preview(flow) == submitted
    assert len(flow.remote.calls) == count


@pytest.mark.parametrize("change", [
    {"status": "PASSED"}, {"failure_category": "timeout"}, {"failure_category": "cleanup"},
    {"defect_eligible": False}, {"failed_scenario_ids": ["shown"]}, {"failed_scenario_ids": []},
    {"case_version_id": "wrong"}, {"endpoint_id": "wrong"}, {"path": "/other"}, {"scenarios": []},
])
def test_rejects_ineligible_or_mismatched_case(flow, change):
    flow.case.update(change)
    with pytest.raises(ValueError, match="defect_evidence_required"):
        preview(flow)
    assert not flow.remote.calls


@pytest.mark.parametrize("edit", ["dup", "env", "evidence", "mismatch", "unverified", "secret", "other"])
def test_rejects_bad_context_or_material(flow, edit):
    if edit == "dup":
        flow.result["api_cases"].append(flow.case)
    elif edit == "env":
        flow.context["builds"][0]["environment"] = "prod"
    elif edit == "evidence":
        flow.result["api_evidence_verified"] = False
    elif edit == "mismatch":
        flow.context["project"] = "other"
    elif edit == "unverified":
        flow.case["scenarios"][0]["status"] = "UNVERIFIED"
    elif edit == "secret":
        flow.case["scenarios"][0]["expected"] = flow.plan["scenarios"][0]["expected"] = "Bearer example-secret"
    elif edit == "other":
        flow.case["scenarios"][0]["title"] = "another"
    with pytest.raises(ValueError, match="defect_evidence_required"):
        preview(flow)
    assert not flow.remote.calls


@pytest.mark.parametrize("change", ["notify", "read", "scope"])
def test_submission_requires_current_permissions(flow, change):
    first = preview(flow)
    if change == "scope":
        flow.profile["scope"]["ui_apps"] = ["other"]
    else:
        flow.profile["permissions"].remove("api.view" if change == "read" else "platform.notify")
    with pytest.raises(AccessDenied):
        submit(flow, first)
    assert not flow.remote.calls


@pytest.mark.parametrize("change", ["build", "scenario", "revision", "id", "config"])
def test_changed_preview_cannot_submit(flow, change):
    first = preview(flow)
    if change == "build":
        flow.context["builds"][0]["build_id"] = "544"
    elif change == "scenario":
        flow.case["scenarios"][0]["expected"] = flow.plan["scenarios"][0]["expected"] = "可用积分为 20"
    elif change == "revision":
        flow.case["case_version_id"] = flow.plan["case_version_id"] = "v2"
    elif change == "id":
        first["fingerprint"] = "0" * 64
    else:
        flow.target["template_id"] = 7
        flow.write()
    with pytest.raises(ValueError, match="defect_report_changed"):
        submit(flow, first)
    assert not flow.remote.calls


def test_no_or_unusable_configuration_does_not_create(flow, monkeypatch):
    flow.target.pop("requirement_link_field")
    flow.write()
    assert preview(flow)["status"] == "configuration_required"
    assert not flow.remote.calls
    flow.target["requirement_link_field"] = "story"
    flow.write()
    flow.remote.dev = ["one", "two"]
    assert submit(flow, preview(flow))["status"] == "owner_unresolved"
    assert not creates(flow)


def test_unknown_receipt_is_reconciled_without_reposting(flow):
    flow.remote.lose_id = True
    first = preview(flow)
    assert submit(flow, first)["status"] == "receipt_unknown"
    pending = preview(flow)
    assert pending["status"] == "receipt_unknown" and pending["fingerprint"] == first["fingerprint"]
    flow.remote.ambiguous = True
    assert submit(flow, pending)["status"] == "receipt_unknown"
    flow.remote.ambiguous = False
    assert submit(flow, pending)["issue_id"] == 871
    assert len(creates(flow)) == 1


@pytest.mark.parametrize("change", [
    dict(id=99), dict(project_key="other"), dict(work_item_type_key="story"),
    dict(name="other"), dict(fields=[]), dict(fields=[{"field_key":"story", "field_value":41}])
])
def test_mismatched_readback_never_confirms_or_reposts(flow, change):
    flow.remote.alter = change
    first = preview(flow)
    reply = submit(flow, first)
    assert reply["status"] == "receipt_unknown" and "issue_id" not in reply
    assert preview(flow)["status"] == "receipt_unknown"
    flow.remote.alter = {}
    assert submit(flow, first)["status"] == "submitted"
    assert len(creates(flow)) == 1


def test_concurrent_confirmations_share_one_creation(flow):
    first = preview(flow)
    start = threading.Barrier(2)
    def worker():
        with actor_context(ACTOR):
            start.wait(timeout=5)
            return submit(flow, first)
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = [job.result() for job in [pool.submit(worker), pool.submit(worker)]]
    assert all(row["status"] in {"submitted", "receipt_unknown"} for row in replies)
    assert preview(flow)["issue_id"] == 871 and len(creates(flow)) == 1


def test_numeric_comparison_includes_only_safe_summary(flow):
    scenario = flow.case["scenarios"][0]
    scenario.update(assertion_operator="equals", assertion_expected=19, assertion_actual=15)
    desc = preview(flow)["description"]
    assert "应等于 19" in desc and "实际为 15" in desc
    scenario["assertion_actual"] = "Bearer raw"
    desc = preview(flow)["description"]
    assert "Bearer" not in desc and "断言未通过" in desc


def test_unknown_delivery_must_never_retry_create_when_readback_is_unavailable(flow, monkeypatch):
    first = preview(flow)
    original = defects.project._post
    def transport(path, payload, headers=None):
        if path.endswith("/issue/query"):
            raise defects.project.ProjectUnavailable("redacted")
        return original(path, payload, headers)
    monkeypatch.setattr(defects.project, "_post", transport)
    assert submit(flow, first)["status"] == submit(flow, first)["status"] == "receipt_unknown"
    assert len(creates(flow)) == 1


def test_invalid_credentials_or_missing_report_origin_cannot_send_untraceable_ticket(flow, monkeypatch):
    monkeypatch.setenv("TASK_PUBLIC_BASE_URL", "https://user:pass@host")
    assert preview(flow)["status"] == "configuration_required"
    monkeypatch.setenv("TASK_PUBLIC_BASE_URL", "https://host")
    monkeypatch.delenv("FEISHU_PROJECT_PLUGIN_SECRET")
    assert preview(flow)["status"] == "configuration_required"
    assert not flow.remote.calls


def test_slow_failed_owner_lookup_cannot_erase_a_concurrent_unknown_receipt(flow, monkeypatch):
    first = preview(flow)
    started, finish = threading.Event(), threading.Event()
    original = defects._assigned_developer
    def owner(*args):
        if not started.is_set():
            started.set()
            assert finish.wait(timeout=5)
            return None
        return original(*args)
    monkeypatch.setattr(defects, "_assigned_developer", owner)
    flow.remote.lose_id = True
    def delayed():
        with actor_context(ACTOR):
            return submit(flow, first)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(delayed)
        assert started.wait(timeout=5)
        try:
            assert submit(flow, first)["status"] == "receipt_unknown"
        finally:
            finish.set()
        future.result()
    assert submit(flow, first)["status"] == "submitted"
    assert len(creates(flow)) == 1


def test_failed_preflight_and_updated_routing_can_be_reconfirmed_without_reusing_preview(flow):
    first = preview(flow)
    flow.remote.dev = []
    assert submit(flow, first)["status"] == "owner_unresolved"
    assert not creates(flow)
    flow.target["developer_assignment"]["developer_field"] = "new_dev"
    flow.write()
    with pytest.raises(ValueError, match="defect_report_changed"):
        submit(flow, first)
    assert preview(flow)["fingerprint"] != first["fingerprint"]


def test_personal_numeric_identifier_never_becomes_an_issue_detail(flow):
    flow.plan["scenarios"][0]["assertion_path"] = "$.data.userId"
    flow.case["scenarios"][0].update(assertion_path="$.data.userId", assertion_operator="equals",
                                     assertion_actual=123456, assertion_expected=765432)
    draft = preview(flow)
    assert "123456" not in draft["description"] and "765432" not in draft["description"]


@pytest.mark.parametrize("balance,code", [(17, 0), (19, 0), (17, 1)])
def test_joint_executor_to_linked_issue_uses_only_the_verified_failed_field(work, flow, balance, code):
    from test_requirement_api_scenarios import _prepare
    policy, pending = _prepare(work, balance=balance, code=code)
    result = work.call(pending, rule=policy)
    if balance == 19 or code != 0:
        with pytest.raises(ValueError, match="defect_evidence_required"):
            tickets.preview(None, result, "ec1")
        assert not flow.remote.calls
        return
    review = tickets.preview(None, result, "ec1")
    assert review["status"] == "ready" and not flow.remote.calls
    assert tickets.submit(None, result, "ec1", review["fingerprint"])["status"] == "submitted"
    text = json.dumps(creates(flow), ensure_ascii=False)
    assert all(value in text for value in ("应等于 19", "实际为 17", "$.data.balance", "P1", "executionCaseId=ec1"))
    assert all(value not in text for value in ("新增积分", "$.data.income", "hidden-raw-response", "fixture-token"))


def test_same_order_failure_cannot_use_legacy_eligibility(flow):
    flow.result['api_plan'][0]['scenarios'][0]['title']='同一订单奖励只发放一次'
    flow.result['api_cases'][0]['scenarios'][0]['title']='同一订单奖励只发放一次'
    with pytest.raises(ValueError):
        preview(flow)
    assert not flow.remote.calls
