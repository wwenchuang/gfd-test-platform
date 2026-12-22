"""Pure in-memory checks for preserving requirement coverage before Runner selection."""

from types import SimpleNamespace

import pytest

from task_server.services import agent_service as agent


def _flows(size):
    return [{
        "id": f"FLOW-{i:03d}",
        "branch": f"入口{i:02d}",
        "name": f"验证入口{i:02d}",
        "steps": [f"在入口{i:02d}操作{n}" for n in range(14)],
        "checks": [f"结果{n}" for n in range(15)],
        "preconditions": [f"条件{n}" for n in range(9)],
        "requirementRefs": [f"REQ-{i:02d}-{n:02d}" for n in range(14)],
    } for i in range(1, size + 1)]


@pytest.fixture
def no_external_context(monkeypatch):
    monkeypatch.setattr(agent, "get_prompt_center", lambda: SimpleNamespace(enrich=lambda _run: {}))


def test_explicit_entries_are_kept_through_the_planning_request(no_external_context):
    entries = [f"业务页面{i:02d}" for i in range(36)]
    run = {"target": "新增收藏入口", "artifacts": {}, "normalizedInput": {
        "requirementText": "首页业务入口：" + "、".join(entries[:30]) + "。详情页业务入口：" + "、".join(entries[30:]) + "。入口可见。"
    }}
    constraint = agent._ensure_business_flow_constraint(run)
    assert constraint["candidateOnly"] and not constraint["strict"]
    assert not constraint["businessFlow"]
    request = agent._agent_mindmap_plan_request(run, {})
    assert [row["branch"] for row in request["requirementCoverageContract"]["businessFlows"]] == entries


def test_mindmap_plan_and_strict_constraint_preserve_scenarios(no_external_context):
    flows = _flows(25)
    coverage = [{"id": flow["id"]} for flow in flows]
    scenarios = [dict(flow, feature=flow["branch"], assertions=flow["checks"]) for flow in flows]
    result = {"cases": {
        "analysis": {"coverage_matrix": coverage},
        "scenarios": scenarios,
        "review": {"skill_pipeline": "requirement_analyzer.v1 -> scenario_designer.v1"},
    }}
    run = {"target": "核对入口", "artifacts": {}}
    plan, issues = agent._agent_business_plan_from_mindmap(run, result, {})
    assert not issues
    assert [row["id"] for row in plan["businessFlows"]] == [row["id"] for row in flows]
    assert plan["coverage"] == coverage
    assert plan["executionStrategy"]["smokeFlowIds"] == [row["id"] for row in flows[:3]]
    assert plan["executionStrategy"]["remainingFlowIds"] == [row["id"] for row in flows[3:]]
    run["artifacts"]["plan"] = plan
    strict = agent._ensure_business_flow_constraint(run)
    assert strict["strict"] and not strict["candidateOnly"]
    compact = agent._compact_business_flow_constraint(strict)
    assert len(compact["businessFlows"]) == len(flows)
    for actual, expected in zip(compact["businessFlows"], flows):
        for key in ("steps", "checks", "preconditions", "requirementRefs"):
            assert actual[key] == expected[key]


def test_source_recovery_keeps_every_branch_check_and_reference():
    flows = _flows(12)
    partial = dict(flows[0], checks=["额外检查"], requirementRefs=["额外依据"])
    plan, issues = agent._normalize_agent_business_plan(
        {"businessFlows": [partial]}, {}, {"candidateOnly": True, "businessFlows": flows}
    )
    assert not issues
    assert len(plan["recoveredSourceContractFlows"]) == 11
    first, *rest = plan["businessFlows"]
    assert first["checks"] == ["额外检查", *flows[0]["checks"]]
    assert first["requirementRefs"] == ["额外依据", *flows[0]["requirementRefs"]]
    for actual, expected in zip(rest, flows[1:]):
        assert actual["checks"] == expected["checks"]
        assert set(expected["requirementRefs"]) <= set(actual["requirementRefs"])


def test_plan_timeout_keeps_source_contract_without_widening_smoke():
    flows = _flows(12)
    constraint = agent._compact_business_flow_constraint({"candidateOnly": True, "businessFlows": flows})
    plan, issues = agent._agent_plan_timeout_fallback({}, {}, constraint, "timeout")
    assert not issues
    assert plan["degraded"] and not plan["aiGenerated"]
    assert len(plan["businessFlows"]) == len(flows)
    assert len(plan["executionStrategy"]["smokeFlowIds"]) == 3
    assert len(plan["executionStrategy"]["remainingFlowIds"]) == 9
    for actual, expected in zip(plan["businessFlows"], flows):
        for key in ("steps", "checks", "preconditions", "requirementRefs"):
            assert actual[key] == expected[key]


def test_distinct_source_states_on_one_page_do_not_share_checks():
    rows = [
        {"id": "A", "branch": "活动页", "steps": ["进入首页", "打开活动页"],
         "preconditions": ["未领取"], "checks": ["可领取"], "expected": "按钮可用"},
        {"id": "B", "branch": "活动页", "steps": ["进入首页", "打开活动页"],
         "preconditions": ["已领取"], "checks": ["不可重复领取"], "expected": "按钮禁用"},
        {"id": "C", "branch": "我的", "steps": ["进入首页", "打开我的"], "checks": ["展示奖励"]},
    ]
    constraint = agent._compact_business_flow_constraint({"candidateOnly": True, "businessFlows": rows})
    plan, issues = agent._normalize_agent_business_plan({"businessFlows": [rows[1], rows[2]]}, {}, constraint)
    assert not issues
    assert [row["id"] for row in plan["businessFlows"]] == ["A", "B", "C"]
    assert plan["businessFlows"][0]["checks"] == ["可领取", "按钮可用"]
    assert plan["businessFlows"][1]["checks"] == ["不可重复领取", "按钮禁用"]


def test_invalid_scenario_beyond_old_limit_blocks_automatic_plan():
    flows = _flows(9)
    flows[-1]["checks"] = []
    plan, issues = agent._normalize_agent_business_plan({"businessFlows": flows}, {}, {})
    assert plan is None
    assert any("入口09" in issue and "验收点" in issue for issue in issues)


def test_same_page_conflicting_states_require_review():
    source = [
        {"branch": "活动页", "preconditions": ["未领取"], "checks": ["可领取"]},
        {"branch": "活动页", "preconditions": ["已领取"], "checks": ["禁止领取"]},
    ]
    candidate = dict(source[0], steps=["进入首页", "打开活动页"], checks=["禁止领取"])
    plan, issues = agent._normalize_agent_business_plan(
        {"businessFlows": [candidate]}, {}, {"candidateOnly": True, "businessFlows": source}
    )
    assert plan is None
    assert any("活动页" in issue for issue in issues)


def test_reused_entry_prefix_does_not_hide_a_missing_source_branch():
    source = [
        {"id": f"S{i}", "branch": f"入口{i}", "steps": ["进入首页", f"打开入口{i}"], "checks": ["可用"]}
        for i in (1, 10)
    ]
    plan, issues = agent._normalize_agent_business_plan(
        {"businessFlows": [source[1]]}, {}, {"candidateOnly": True, "businessFlows": source}
    )
    assert not issues
    assert [row["id"] for row in plan["businessFlows"]] == ["S1", "S10"]
    assert [row["id"] for row in plan["recoveredSourceContractFlows"]] == ["S1"]


def test_explicit_entries_stop_at_line_end_and_continue_on_a_new_list():
    assert agent._requirement_entry_branches("入口：收藏、分享\n业务入口：兑换、领奖\n标题显示数量") == [
        "收藏", "分享", "兑换", "领奖"
    ]


def test_source_preconditions_survive_a_partial_plan():
    flows = _flows(1)
    plan, issues = agent._normalize_agent_business_plan(
        {"businessFlows": [dict(flows[0], preconditions=["已登录"])]},
        {}, {"candidateOnly": True, "businessFlows": flows}
    )
    assert not issues
    assert plan["businessFlows"][0]["preconditions"] == ["已登录", *flows[0]["preconditions"]]


def test_complementary_assertions_and_expected_results_are_retained_once():
    flow = dict(_flows(1)[0], checks=["入口可见"], assertions=["入口可见", "文案正确"],
                expected="目标页可达", expected_result="已展示登录状态")
    compact = agent._compact_business_flow_constraint({"businessFlows": [flow]})
    assert compact["businessFlows"][0]["checks"] == ["入口可见", "文案正确", "目标页可达", "已展示登录状态"]


def test_missing_state_without_a_recoverable_path_is_not_counted_as_covered():
    rows = [
        {"branch": "活动页", "steps": ["进入首页", "打开活动页"], "checks": ["未领取"]},
        {"branch": "活动页", "checks": ["已领取"]},
    ]
    plan, issues = agent._normalize_agent_business_plan(
        {"businessFlows": [rows[0]]}, {}, {"candidateOnly": True, "businessFlows": rows}
    )
    assert plan is None
    assert any("活动页" in issue for issue in issues)
