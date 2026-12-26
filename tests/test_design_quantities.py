"""Regression fixtures for the three revision-bound V2.0.10 decisions."""
import pytest

from task_server.services import confirmed_design_rules as rules, requirement_coverage as coverage

OFFSET, LIGHT, NETWORK = rules.BOOK
GOOD = "有出厂值，第 10 次调整后首行出厂值，其余九行最近九次成功记录"
BAD = "首行出厂值，另列 10 条成功调整"


def history(expected, **kwargs):
    return dict(title="Offset 历史记录", expected=expected, **kwargs)


@pytest.mark.parametrize("expected", [
    GOOD, "出厂基准固定在首行，最近9条成功调整", "首行出厂值，另有九条成功调整",
    "最多十行，含首行出厂值", "第10次调整后共10行，第一行出厂值，其他9条调整",
    "固件2.0.4，等待10秒，首行出厂值，其余九条记录",
])
def test_inclusive_limit(expected):
    assert not rules.findings(OFFSET, {"cases": [history(expected)]})


@pytest.mark.parametrize("expected", [
    BAD, "首行出厂值，另加十行", "出厂值固定首行，最多10条成功调整记录",
    "出厂值另加 10 行", "最近10条调整记录，另加首行出厂值",
    "首行出厂值，其余十条成功调整，共10行", "首行出厂值，最多12条",
    "只完成灵敏度测试就新增历史", "仅执行灵敏度测试成功后自动写入一条Offset历史",
])
def test_conflicts_cannot_be_hidden_by_other_cases(expected):
    payload = {"manual_cases": [history(expected)], "cases": [history(GOOD)]}
    assert any(group == "manual_cases" for group, _, _ in rules.findings(OFFSET, payload))


@pytest.mark.parametrize("expected", [
    "正常显示", "首行出厂值，等待10秒", "首行出厂值，第10次调整后正常显示",
    "首行出厂值，固件2.0.4，重复10次", "无出厂值，不展示出厂行",
])
def test_no_accidental_coverage(expected):
    assert rules.findings(OFFSET, {"cases": [history(expected)]}) == [("missing", None, 0)]


def test_split_actions_and_conditions():
    good = history("无出厂值，不展示出厂行")
    baseline = history(GOOD)
    assert not rules.findings(OFFSET, {"cases": [baseline, good]})
    assert not rules.findings(OFFSET, {"cases": [baseline, history("不新增历史", steps=["只完成灵敏度测试"])]})
    bad = history("新增一条历史记录", steps=["只完成灵敏度测试"])
    assert ("cases", 1, 1) in rules.findings(OFFSET, {"cases": [baseline, bad]})
    assert not rules.findings(OFFSET, {"cases": [baseline, history(
        "新增历史记录", steps=["灵敏度测试成功", "成功调整Offset", "重新进入页面"])]})


@pytest.mark.parametrize("policy, case, verdict", [
    (OFFSET, history(BAD), "conflict"),
    (OFFSET, history("正常显示"), "insufficient"),
    (LIGHT, dict(title="新固件故障", expected="红色慢闪"), "conflict"),
    (NETWORK, dict(title="网络强度", expected="网络强度恰好为 -60"), "pending"),
])
def test_diagnostics(policy, case, verdict):
    gaps = coverage.confirmed_rule_gaps(policy, {"cases": [case, case]})
    assert len([gap for gap in gaps if gap["verdict"] == verdict]) == 1
    first = gaps[0]
    assert first["sentence"] == case["expected"] and first["location"] == "cases[0]"
    assert first["verdict"] == verdict and first["reason"]
    if case["expected"] == BAD:
        assert "1 + 10 = 11" in first["reason"]


@pytest.mark.parametrize("expected", [
    "首行出厂值，最近九条调整。无出厂值时不展示出厂行",
    "首行出厂值，共10条，包含出厂值",
    "首行出厂值，其他 9 条调整历史，保留最近 9 条",
])
def test_combined_expectations(expected):
    assert not rules.findings(OFFSET, {"cases": [history(expected)]})


def test_mixed_conditions_do_not_hide_conflicts_or_invent_coverage():
    cases = [history(GOOD), history(BAD + "。无出厂值时不展示出厂行")]
    assert ("cases", 1, 0) in rules.findings(OFFSET, {"cases": cases})
    assert not rules.findings(OFFSET, {"cases": [
        history(GOOD), history("不展示出厂行", steps=["选择无出厂值的机器"])]})
    assert rules.findings(OFFSET, {"cases": [
        history("有出厂值时首行出厂值。无出厂值时展示10条记录")]}) == [("missing", None, 0)]


def test_sensitive_echo_and_nested_assertion():
    case = dict(title="Offset 历史", steps=[dict(action="查看", expected=BAD + "，token=secret")])
    gap = coverage.confirmed_rule_gaps(OFFSET, {"manual_cases": [case]})[0]
    assert "secret" not in gap["sentence"] and gap["verdict"] == "conflict"


def test_ambiguous_statement_does_not_prove_cap():
    assert rules.findings(OFFSET, {"cases": [history("首行出厂值，共10行待确认")]})
    assert rules.findings(OFFSET, {"cases": [history("首行出厂值，日志共10条")]})


@pytest.mark.parametrize("steps, expected, conflict", [
    (["灵敏度测试成功", "Offset调整失败"], "新增历史", True),
    ([], "只完成灵敏度测试，未调整Offset，新增历史", True),
    ([], "有出厂值时首行出厂值，另加10条；无出厂值时不展示出厂行", True),
    (["准备无出厂值的数据"], "不展示出厂行", False),
    ([], "首行出厂值，共10行，不应显示11行", False),
    (["灵敏度测试成功", "Offset调整成功"], "新增历史", False),
    (["灵敏度测试成功"], "不应自动新增Offset历史", False),
])
def test_negative_or_failed_adjustment_and_display_guards(steps, expected, conflict):
    cases = [history("首行出厂值，其余九条成功调整"), history(expected, steps=steps)]
    issues = rules.findings(OFFSET, {"cases": cases})
    assert bool(issues) is conflict
    if conflict:
        assert issues[0][:2] == ("cases", 1)


def test_step_only_trigger_returns_the_actual_evidence():
    step = "只完成灵敏度测试就新增历史"
    case = history("正常显示", steps=[dict(action=step, expected="正常显示")])
    gap = coverage.confirmed_rule_gaps(OFFSET, {"cases": [history(GOOD), case]})[0]
    assert gap["verdict"] == "conflict" and gap["sentence"] == step
