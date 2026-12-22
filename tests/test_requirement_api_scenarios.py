"""Scenario-to-assertion traceability, using the real read-only HTTP executor offline."""
from copy import deepcopy
import json
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from task_server.services import requirement_api_joint as joint
from test_requirement_api_joint import RULE, SCOPE, _case, work


def scenario(**overrides):
    return dict(dict(id="balance", title="积分明细的可用积分", source_ref="P1", kind="normal",
                     precondition="测试账号有可用积分", steps=["查询积分明细", "核对可用积分"],
                     expected="可用积分为 19", baseline_id="base1", assertion_path="$.data.balance"), **overrides)


def rule(*items):
    return dict(RULE, scenarios=list(items))


@pytest.mark.parametrize("change", [
    {"source_ref": ""}, {"kind": "anything"}, {"unknown": "field"}, {"steps": []},
    {"steps": "查询"}, {"steps": [""]}, {"expected": "符合预期"}, {"expected": "查看 https://qa.invalid/"},
    {"title": "测试 13800138000"}, {"precondition": "Bearer abcdef"}, {"precondition": "密码: abc"},
    {"title": "查询\n明细"}, {"title": "\u202e数据"}, {"title": "A" * 121},
    {"assertion_path": "$.code"}, {"assertion_path": "$.success"}, {"assertion_path": "$"},
    {"assertion_path": "$.data.token"}, {"assertion_path": "$.data[?"}, {"assertion_path": "$.data.*"},
    {"assertion_path": "$.account.{{field}}"}, {"baseline_id": "extra"}, {"id": "../x"},
])
def test_malformed_or_unsafe_scenario_does_not_reach_queue(work, change):
    policy = rule(scenario(**change))
    assert joint.joint_applicability({"joint_api": policy}, version_id="206") == "unknown"
    assert work.call(rule=policy)["status"] == "api_scope_unconfigured"
    assert not work.service.submit_active_baselines.called


@pytest.mark.parametrize("policy", [
    rule(), dict(rule(scenario()), baseline_ids=["base1", "base2"]),
    rule(scenario(), scenario(id="alias")), rule(scenario(), scenario(assertion_path="$.data.income")),
    dict(rule(scenario()), applicable=False, reason="不适用", baseline_ids=[]),
    dict(rule(scenario()), scenarios=None),
])
def test_mapping_covers_the_exact_baselines_without_reusing_a_single_assertion(policy):
    assert joint.joint_applicability({"joint_api": policy}, version_id="206") == "unknown"


def test_order_does_not_change_scope_but_changed_acceptance_does():
    first, second = scenario(), scenario(id="income", source_ref="P2", assertion_path="$.data.income")
    assert joint._scope(rule(first, second)) == joint._scope(rule(second, first))
    assert joint._scope(rule(first)) != joint._scope(rule(dict(first, expected="可用积分为 99")))
    assert joint._scope(rule(first)) != joint._scope(RULE)


def test_design_has_no_dispatch_fields_and_detects_source_change():
    from task_server.services.requirement_api_scenarios import validate_design_item
    design = {k: v for k, v in scenario().items() if k not in {"id", "baseline_id", "assertion_path"}}
    assert validate_design_item(design) == design
    for invalid in [scenario(), dict(design, source_ref=""), dict(design, assertion_path="$.data.count"),
                    dict(design, steps=["token=private"]), dict(design, kind=None)]:
        with pytest.raises(ValueError):
            validate_design_item(invalid)
    source = dict(rule(scenario()), material_source_id="a"*64)
    assert joint._scope(source) != joint._scope(dict(source, material_source_id="b"*64))
    invalid = dict(source, material_source_id="invalid")
    assert joint.joint_applicability({"joint_api": invalid}, version_id="206") == "unknown"


def _plan(case, *items):
    return joint._plan_case("base1", case, NS(id="e1", method="GET", path="/balance", summary="积分明细"), items)


@pytest.mark.parametrize("change", ["missing", "disabled", "ambiguous", "weak", "dynamic_path", "dynamic_expected"])
def test_scenario_must_have_one_concrete_enabled_assertion(change):
    case = _case()
    field = case.assertions[-1]
    if change == "missing":
        field.path = "$.data.unrelated"
    elif change == "ambiguous":
        case.assertions.append(deepcopy(field))
    elif change == "disabled":
        field.enabled = False
    elif change == "weak":
        field.operator = "exists"
    elif change == "dynamic_path":
        field.path = "$.data.{{field}}"
    elif change == "dynamic_expected":
        field.expected = "{{current_user}}"
    with pytest.raises(ValueError):
        _plan(case, scenario())


def _prepare(work, *, balance=19, code=0, status_code=200, income=5, expected=19, field="balance"):
    from task_server.api_testing.executor import HttpExecutor, HttpResponseData

    case = _case()
    case.assertions[-1].path = f"$.data.{field}"
    case.assertions[-1].expected = expected
    case.assertions.append(NS(type="json_path", path="$.data.income", operator="equals", expected=5, enabled=True))
    first = scenario(assertion_path=f"$.data.{field}")
    other = scenario(id="income", source_ref="P2", title="新增积分", expected="本次增加 5 分",
                     assertion_path="$.data.income", kind="boundary")
    mapped = rule(first, other)
    work.plan[:] = [_plan(case, first, other)]
    runtime = NS(secrets={}, headers={}, base_url_for=lambda _: RULE["base_url"], render=lambda value: value)
    executor = HttpExecutor(NS(get_version=lambda _: case), NS(resolve_runtime=lambda *a, **kw: runtime))
    body = {"code": code, "data": {field: balance, "income": income}, "metadata": "hidden-raw-response"}
    executor._request = Mock(return_value=HttpResponseData(status_code, {}, {}, json.dumps(body), body, 1,
                                                          RULE["base_url"] + "/balance"))
    execution = executor.execute_case("v1", "env-qa", {}, joint_read_only=True)
    assert execution.status in ("PASSED", "FAILED")
    work.evidence.clear()
    work.evidence.update(execution.to_dict())
    work.case.update(status=execution.status, failure_category=execution.failure_category)
    pending = work.call(rule=mapped)
    assert pending["status"] == "api_executing"
    work.done()
    return mapped, pending


@pytest.mark.parametrize("balance", [19, 17])
def test_real_executor_verifies_every_mapped_business_result_and_identifies_only_the_failed_one(work, balance):
    policy, pending = _prepare(work, balance=balance)
    result = work.call(pending, rule=policy)
    failed = int(balance != 19)
    assert result["status"] == ("api_failed" if failed else "api_passed")
    assert result["api_scenario_coverage"] == dict(total=2, passed=2-failed, failed=failed, unverified=0)
    row, = result["api_cases"]
    assert row["defect_eligible"] is bool(failed)
    assert row["failed_scenario_ids"] == (["balance"] if failed else [])
    first, second = row["scenarios"]
    assert first["status"] == ("FAILED" if failed else "PASSED")
    assert second["status"] == "PASSED"
    assert "hidden-raw-response" not in json.dumps(result)
    if failed:
        assert (first["assertion_actual"], first["assertion_operator"], first["assertion_expected"]) == (17, "equals", 19)
    else:
        assert joint.joint_verified(result, **SCOPE, policy={"joint_api": policy})
    assert work.dispatch == ["execution"]


@pytest.mark.parametrize("value,expected,field", [
    ("hidden-label", "hidden-expected", "category"), (1234567890, 19, "amount"),
    (245, 19, "userId"), (45, 18, "mobile"), (12, 19, "addressCode"),
])
def test_no_raw_strings_personal_values_or_long_numbers_in_ticket_projection(work, value, expected, field):
    policy, pending = _prepare(work, balance=value, expected=expected, field=field)
    result = work.call(pending, rule=policy)
    row, = result["api_cases"]
    assert row["defect_eligible"]
    assert not ({"assertion_actual", "assertion_expected"} & row["scenarios"][0].keys())
    assert "hidden-" not in json.dumps(result)


@pytest.mark.parametrize("change", ["operator", "expected", "actual", "case_status", "body", "path", "extra",
                                     "reorder", "redacted", "partial", "material_changed", "definition_changed"])
def test_untrusted_or_changed_receipts_do_not_count_as_coverage_or_generate_a_ticket(work, change):
    policy, pending = _prepare(work)
    result = work.call(pending, rule=policy)
    assert result["api_evidence_verified"] and result["api_scenario_coverage"]["passed"] == 2
    assertions = work.evidence["assertions"]
    if change in ("operator", "expected", "actual"):
        assertions[-1][change] = "tampered"
    elif change == "case_status":
        assertions[-1]["passed"] = False
    elif change == "body":
        work.evidence["response"]["body"] = '{"code":0,"data":{"balance":19,"income":1}}'
    elif change == "path":
        assertions[-1]["path"] = "$.data.unrelated"
    elif change == "extra":
        assertions.append(deepcopy(assertions[-1]))
    elif change == "reorder":
        assertions[-1], assertions[-2] = assertions[-2], assertions[-1]
    elif change == "redacted":
        work.evidence["response"]["body"] = '{"code":0,"data":{"balance":19,"income":"***"}}'
    elif change == "partial":
        assertions.pop()
    elif change == "material_changed":
        policy["material_source_id"] = "c"*64
    elif change == "definition_changed":
        policy["scenarios"][0]["expected"] = "可用积分为 21"
    verified = work.call(result, rule=policy)
    assert verified["status"] == "api_coverage_blocked"
    assert not verified["api_cases"] and "api_scenario_coverage" not in verified
    assert not verified["api_evidence_verified"]
    assert work.dispatch == ["execution"]


@pytest.mark.parametrize("code,status", [(401, 200), (0, 403), (0, 500)])
def test_business_code_or_http_failures_cannot_masquerade_as_scenario_defects(work, code, status):
    policy, pending = _prepare(work, balance=18, code=code, status_code=status)
    result = work.call(pending, rule=policy)
    assert result["status"] == "api_failed"
    row, = result["api_cases"]
    assert not row["defect_eligible"] and not row["failed_scenario_ids"]
    assert all(item["status"] == "UNVERIFIED" for item in row["scenarios"])
    assert result["api_scenario_coverage"] == dict(total=2, passed=0, failed=0, unverified=2)


def test_old_receipt_remains_readable_but_cannot_claim_scenarios_or_ticket_eligibility(work):
    pending = work.call()
    work.done()
    result = work.call(pending)
    assert result["status"] == "api_passed"
    assert "api_scenario_coverage" not in result
    assert not result["api_cases"][0].get("defect_eligible")
    assert not result["api_cases"][0].get("scenarios")
    assert not joint.joint_verified(result, **SCOPE, policy={"joint_api": rule(scenario())})


@pytest.mark.parametrize("path,actual,expected,safe", [
    ("$.data.valid", False, True, True), ("$.data.price", 100, 90, True),
    ("$.data.amount", 2.01, 1.99, True), ("$.data.code", 100, 200, False),
    ("$.data.amount", float("inf"), 0, False), ("$.data.contactNo", 189, 123, False),
    ("$.data.balance", "100", 100, False), ("$.data.paymentId", 4, 5, False),
    ("$.data.model_id", 15, 16, False), ("$.data.mobile", 0, 1, False),
    ("$.data.key", 0, 1, False), ("$.data.token", 0, 1, False), (None, 1, 2, False),
])
def test_safe_comparison_requires_nonprivate_short_operands(path, actual, expected, safe):
    from task_server.services.requirement_api_scenarios import safe_comparison
    assert safe_comparison(path, actual, expected) is safe


@pytest.mark.parametrize("corruption", ["changed_request", "changed_response", "other_baseline", "success_false"])
def test_conflicting_trace_or_unexpected_unsuccessful_envelope_prevents_green(work, corruption):
    policy, pending = _prepare(work)
    if corruption == "changed_request":
        step = next(e for e in work.evidence["trace"] if e["phase"] == "request")
        step["request"]["method"] = "POST"
    if corruption == "changed_response":
        step = next(e for e in work.evidence["trace"] if e["phase"] == "response")
        step["response"]["status_code"] = 401
    if corruption == "other_baseline":
        pending["api_plan"][0]["scenarios"][0]["baseline_id"] = "unreviewed"
    if corruption == "success_false":
        response = work.evidence["response"]
        response["body"] = json.dumps(dict(json.loads(response["body"]), success=False))
        next(e for e in work.evidence["trace"] if e["phase"] == "response")["response"] = deepcopy(response)
    result = work.call(pending, rule=policy)
    assert not result["api_evidence_verified"] and result["status"] == "api_coverage_blocked"
    assert not result["api_cases"]


def test_ordinary_boundary_prose_is_not_treated_as_markup_or_an_external_link():
    from task_server.services.requirement_api_scenarios import validate_scenarios
    row = scenario(expected="0 < 可用积分 < 100，详情与汇总一致")
    assert validate_scenarios(rule(row)) == [row]
    for expected in ("<script>脚本</script>", "本次凭证 token 是 abcdef", "验证码为 198937"):
        with pytest.raises(ValueError):
            validate_scenarios(rule(scenario(expected=expected)))


def test_same_type_same_count_wrong_frozen_path_does_not_dispatch(work):
    approved = scenario()
    work.plan[:] = [_plan(_case(), approved)]
    work.plan[0]["assertion_specs"][-1]["path"] = "$.data.other"
    reply = work.call(rule=rule(approved))
    assert reply["status"] == "api_coverage_blocked"
    assert not work.service.submit_active_baselines.called


def test_current_material_binding_must_match_the_selected_build_before_submission(work):
    mapped = dict(rule(scenario()), material_source_id="b"*64)
    work.plan[:] = [_plan(_case(), scenario())]
    rejected = work.call(rule=mapped)
    assert rejected["status"] == "api_coverage_blocked"
    assert not work.dispatch and not work.service.submit_active_baselines.called
