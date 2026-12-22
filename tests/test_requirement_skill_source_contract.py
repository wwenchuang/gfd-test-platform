"""Offline checks for the original requirement-to-scenario Skill path."""
from copy import deepcopy
import json

import pytest

from task_server.services import ai_skill_service as skill


def _contract(*flows):
    return {"source": "requirement_candidates", "candidateOnly": True, "businessFlows": list(flows)}


def _analysis(*flows):
    return skill.apply_source_requirement_contract({"requirement_points": ["建议项"]}, _contract(*flows))


def _payload(analysis, *cases):
    return {"analysis": analysis, "scenarios": [{"scenario": point, "requirement_point": point}
            for point in analysis["requirement_points"]], "cases": list(cases)}


def _case(ref, *results, conditions=()):
    return dict(title="检查明细", executionLevel="executable", requirementRefs=[ref],
                preconditions=list(conditions), steps=["进入明细"], assertions=list(results))


def test_nine_branches_times_nine_checks_survive_normalization_and_runner_bounds():
    flows = [dict(branch=f"分支{i}", checks=[f"核对交易{i:02d}_{j:02d}" for j in range(1, 10)])
             for i in range(1, 10)]
    analysis = _analysis(*flows)
    assert len(analysis["requirement_points"]) == 9
    assert analysis["requirement_points"][-1].endswith("核对交易09_09")
    assert analysis["requirement_contract"]["acceptance_check_count"] == 81
    assert analysis["requirement_acceptance_checks"][-1]["id"] == "REQ-009-CHECK-09"
    assert analysis["ai_suggested_requirement_points"] == ["建议项"]
    targets = skill.generation_targets_for_scope(analysis, scope_plan={"targetCaseCount": 81, "smokeCount": 81})
    assert targets["max_automation_cases"] == 8 and targets["smoke_cases"] == 3
    cases = [_case(f"REQ-{i:03d}", *flow["checks"]) for i, flow in enumerate(flows, 1)]
    cases[-1]["assertions"].pop()
    audit = skill.executable_yaml_portfolio_audit(_payload(analysis, *cases))
    assert not audit["ok"] and audit["coveredAcceptanceCheckCount"] == 80
    assert len(audit["coveredAcceptanceCheckIds"]) == 80
    assert [item["id"] for item in audit["missingAcceptanceChecks"]] == ["REQ-009-CHECK-09"]
    cases[-1]["assertions"].append("核对交易09_09")
    assert skill.executable_yaml_portfolio_audit(_payload(analysis, *cases))["ok"]


def test_last_uncovered_check_is_available_to_repair_even_after_summary_limits():
    analysis = _analysis(*(dict(branch=f"分支{i}", checks=[f"结果{i:02d}验收"]) for i in range(33)))
    audit = skill.executable_yaml_portfolio_audit(_payload(analysis, _case("REQ-001", "结果00验收")))
    assert audit["missingAcceptanceCheckCount"] == 32
    assert audit["missingAcceptanceChecks"][-1]["id"] == "REQ-033-CHECK-01"
    assert audit["missingRequirementPoints"][-1].endswith("结果32验收")
    compact = skill._compact_analysis_for_automation_filter(analysis, requirement_limit=3)
    assert len(compact["requirement_points"]) == 33


def test_same_name_conditions_and_expected_results_remain_independent():
    common = dict(id="shared", branch="领取奖励", steps=["查看奖励"], checks=["状态已刷新"])
    free = dict(common, preconditions=["未达标"], expected="积分不变")
    earned = dict(common, preconditions=["已达标"], expected="积分增加")
    raw = _contract(free, deepcopy(free), earned, dict(earned, preconditions=["奖励已过期"]))
    normalized = skill.normalize_source_requirement_contract(raw)
    assert skill.normalize_source_requirement_contract(normalized) == normalized
    flows = normalized["businessFlows"]
    assert len(flows) == len({item["id"] for item in flows}) == 3
    points = skill.source_requirement_contract_points(normalized)
    assert "未达标" in points[0] and "积分不变" in points[0]
    assert "已达标" in points[1] and "积分增加" in points[1]
    assert "奖励已过期" in points[2]
    analysis = skill.apply_source_requirement_contract({}, normalized)
    cases = [_case("REQ-001", "状态已刷新", "积分不变", conditions=["未达标"]),
             _case("REQ-002", "状态已刷新", "积分增加", conditions=["已达标"])]
    audit = skill.executable_yaml_portfolio_audit(_payload(analysis, *cases))
    assert {item["requirementId"] for item in audit["missingAcceptanceChecks"]} == {"REQ-003"}
    assert not skill.normalize_source_requirement_contract(dict(raw, candidateOnly=False))


def test_same_name_with_distinct_source_checks_or_paths_is_not_collapsed():
    raw = _contract(dict(branch="账单", checks=["扣款成功"]), dict(branch="账单", checks=["已退款"]),
                    dict(branch="账单", checks=["已退款"], steps=["通过消息进入账单"]))
    assert len(skill.source_requirement_contract_points(raw)) == 3


def test_a_covered_branch_does_not_hide_a_missing_condition_or_a_missing_expected_result():
    analysis = _analysis(dict(branch="领取奖励", preconditions=["未达标"], checks=["状态已刷新"], expected="积分不变"),
                         dict(branch="领取奖励", preconditions=["已达标"], checks=["状态已刷新"], expected="积分增加"))
    cases = [_case("REQ-001", "状态已刷新", "积分不变", conditions=["未达标"]),
             _case("REQ-002", "状态已刷新", "积分不变", conditions=["未达标"])]
    audit = skill.executable_yaml_portfolio_audit(_payload(analysis, *cases))
    assert not audit["ok"] and any(c["text"] == "积分增加" for c in audit["missingAcceptanceChecks"])
    cases[1]["assertions"][-1] = "积分增加"
    assert not skill.executable_yaml_portfolio_audit(_payload(analysis, *cases))["ok"]
    cases[1]["preconditions"] = ["已达标"]
    assert skill.executable_yaml_portfolio_audit(_payload(analysis, *cases))["ok"]


@pytest.mark.parametrize("field", ["missing_case_points", "missing_scenario_points", "missing_requirement_points"])
def test_model_cannot_mark_explicit_gaps_as_covered(monkeypatch, field):
    monkeypatch.setattr(skill, "run_ai_skill", lambda *a, **kw: {"ok": True, field: ["末条未核对"]})
    result = skill.call_coverage_auditor_skill("需求", "模块", {"cases": [_case("REQ-001", "内容已刷新")]})
    assert result["ok"] is False


def test_design_uses_manual_evidence_and_count_shortfall_never_creates_a_fake_gap(monkeypatch):
    analysis = _analysis(dict(branch="订单", checks=["确认入账", "原路退回"]))
    payload = _payload(analysis, _case("REQ-001", "确认入账"))
    monkeypatch.setattr(skill, "AI_COVERAGE_MODEL_WHEN_LOCAL_OK", False)
    monkeypatch.setattr(skill, "run_ai_skill", lambda *a, **kw: {"ok": True})
    _, gap = skill.improve_case_coverage("需求", "模块", payload, time_budget_seconds=5)
    assert not gap["ok"] and any("原路退回" in p for p in gap["missing_case_points"])
    payload["manual_cases"] = [dict(_case("REQ-001", "原路退回"), executionLevel="manual")]
    _, covered = skill.improve_case_coverage("需求", "模块", payload, time_budget_seconds=5,
                                             targets={"min_automation_cases": 8})
    assert covered["ok"] and not covered["missing_case_points"]
    assert not skill.executable_yaml_portfolio_audit(payload)["ok"]


def test_repair_output_cannot_remove_source_check(monkeypatch):
    analysis = _analysis(dict(branch="订单", checks=["确认入账", "原路退回"]))
    payload = _payload(analysis, _case("REQ-001", "确认入账"))
    monkeypatch.setattr(skill, "AI_COVERAGE_MODEL_WHEN_LOCAL_OK", True)
    monkeypatch.setattr(skill, "run_ai_skill", lambda *a, **kw: {"ok": False, "missing_case_points": ["原路退回"]})
    monkeypatch.setattr(skill, "build_case_coverage_repair_prompt", lambda *a, **kw: "repair")
    monkeypatch.setattr(skill, "dashscope_chat_content", lambda *a, **kw: json.dumps(dict(payload, analysis={})))
    monkeypatch.setattr(skill, "validate_ai_skill_output", lambda *a, **kw: None)
    repaired, audit = skill.improve_case_coverage("需求", "模块", payload, time_budget_seconds=90)
    assert repaired["analysis"]["requirement_points"] == analysis["requirement_points"]
    assert not audit["ok"] and any("原路退回" in p for p in audit["missing_case_points"])


def test_distinct_visible_results_are_not_covered_by_the_same_generic_display_claim():
    analysis = _analysis(dict(branch="奖励", checks=["显示 10 积分"]), dict(branch="奖励", checks=["显示 20 积分"]))
    payload = _payload(analysis, _case("REQ-001", "显示10积分"), _case("REQ-002", "显示10积分"))
    wrong = skill.executable_yaml_portfolio_audit(payload)
    assert not wrong["ok"]
    assert [item["id"] for item in wrong["missingAcceptanceChecks"]] == ["REQ-002-CHECK-01"]
    payload["cases"][1]["assertions"] = ["显示20积分"]
    assert skill.executable_yaml_portfolio_audit(payload)["ok"]


def test_duplicate_named_flows_with_otherwise_equal_checks_preserve_their_conditions():
    analysis = _analysis(dict(branch="领奖", preconditions=["未达标"], checks=["余额不变"]),
                         dict(branch="领奖", preconditions=["达标"], checks=["余额不变"]))
    payload = _payload(analysis, _case("REQ-001", "余额不变", conditions=["未达标"]),
                       _case("REQ-002", "余额不变", conditions=["未达标"]))
    wrong = skill.executable_yaml_portfolio_audit(payload)
    assert not wrong["ok"]
    assert [item["id"] for item in wrong["missingAcceptanceChecks"]] == ["REQ-002-CHECK-01"]


def test_unambiguous_condition_and_result_can_be_paraphrased():
    analysis = _analysis(dict(branch="奖励", preconditions=["用户已完成账号登录"],
                              checks=["奖励详情可见"], expected="领取成功后页面应显示最新的积分余额"))
    case = _case("REQ-001", "奖励详情可见", "显示领取后的新积分余额", conditions=["已登录"])
    audit = skill.executable_yaml_portfolio_audit(_payload(analysis, case))
    assert audit["ok"] and audit["coveredAcceptanceCheckCount"] == 2


def test_paths_that_first_differ_after_ten_steps_still_describe_distinct_scenarios():
    shared = [f"准备步骤{i}" for i in range(10)]
    raw = _contract(*(dict(branch="账单", steps=shared+[last], checks=["显示账单"])
                      for last in ("从订单进入", "从消息进入")))
    contract = skill.normalize_source_requirement_contract(raw)
    assert [flow["steps"][-1] for flow in contract["businessFlows"]] == ["从订单进入", "从消息进入"]
