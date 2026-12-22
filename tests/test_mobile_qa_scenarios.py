"""Offline contracts for the reviewed mobile scenarios. Never enqueue a batch."""
import hashlib
import re

import pytest
import yaml

from task_server.services import mobile_qa_scenarios as scenes
from task_server.services import requirement_scripts as scripts
from task_server.services.ui_attempt_progress import stable_step_ids
from task_server.services.ui_case_compiler import compile_ui_case
from task_server.services.ui_case_draft_contract import SHORT_TIMEOUT_MS

MEDAL = "7170091271"
DRESS = "7170255146"
PACKAGES = {"android": "com.kfb.model", "ios": "com.kfb.3d"}
SCOPES = [(MEDAL, ""), (DRESS, "EPONE"), (DRESS, "EP7")]


def flow(case):
    assert set(case) == {"id", "title", "expected", "yaml_content"}
    doc = yaml.safe_load(case["yaml_content"])
    task, = doc["tasks"]
    assert set(doc) == {"android", "tasks"} and doc["android"] == {}
    assert set(task) == {"name", "flow"} and task["name"] == case["title"]
    steps = task["flow"]
    assert steps[0] == {"launch": PACKAGES["android"]}
    assert steps[-1] == {"aiAssert": case["expected"]}
    return steps


def test_catalog_keeps_design_differences_separate_from_actual_controls():
    rows = {row["story_id"]: row for row in scenes.catalog()}
    assert set(rows) == {MEDAL, DRESS}
    for row in rows.values():
        assert row["title"] and row["summary"] and row["prerequisites"]
        assert set(row["platforms"]) == set(PACKAGES)
    assert rows[MEDAL]["models"] == []
    assert rows[DRESS]["models"] == ["EPONE", "EP7"]
    differences = "".join(rows[MEDAL]["differences"])
    assert all(s in differences for s in ("分享勋章成就", "取消", "左上角", "保存至相册"))
    rows[DRESS]["models"].clear()
    assert next(x for x in scenes.catalog() if x["story_id"] == DRESS)["models"] == ["EPONE", "EP7"]


@pytest.mark.parametrize("story,platform,model", [
    ("", "ios", ""), (7170091271, "ios", ""), (MEDAL, "both", ""), (MEDAL, "ios", "EP7"),
    (DRESS, "web", "EP7"), (DRESS, "ios", "EP3"), (DRESS, "android", "EPONEPlus"),
    (DRESS, "android", "EP7 Pro"), (DRESS, "ios", None), (DRESS, "ios", ["EP7"]),
])
def test_reject_unapproved_scope(story, platform, model):
    with pytest.raises(ValueError):
        scenes.cases_for(story, platform, model)


def test_absent_model_blocks_instead_of_selecting_first_available():
    with pytest.raises(ValueError, match="EPONE.*EP7"):
        scenes.cases_for(DRESS, "android")


@pytest.mark.parametrize("platform", PACKAGES)
@pytest.mark.parametrize("model,case_id", [("EPONE", "dressone"), ("EP7", "dressseven")])
def test_model_is_checked_before_entry_and_after_return(platform, model, case_id):
    case, = scenes.cases_for(DRESS, platform, model)
    assert case["id"] == case_id
    steps = flow(case)
    look = next(i for i, s in enumerate(steps) if "我的设备" in s.get("aiTap", ""))
    entry = next(i for i, s in enumerate(steps) if "机器装扮" in s.get("aiTap", ""))
    checks = [s["aiAssert"] for s in steps[look+1:entry] if "aiAssert" in s]
    assert any(all(t in c for t in ("测试前提", "当前设备", model, "完整", "型号")) for c in checks)
    assert all(t in steps[entry-1]["aiWaitFor"] for t in (model, "配图下方", "机器装扮"))
    assert all(t in steps[entry]["aiTap"] for t in (model, "配图下方", "机器装扮"))
    assert any(all(t in s.get("aiAssert", "") for t in ("双列", "作者", "打印数", "名称", "装饰图"))
               for s in steps[entry+1:])
    assert all(t in case["expected"] for t in ("当前设备", model, "机器装扮"))
    assert "EP3" not in case["yaml_content"]
    assert [s["aiTap"] for s in steps[look+1:] if "aiTap" in s] == [
        steps[entry]["aiTap"], "装扮列表标题栏左上角的返回箭头"]


@pytest.mark.parametrize("platform", PACKAGES)
def test_share_preview_save_and_closing_have_separate_evidence(platform):
    cases = {case["id"]: case for case in scenes.cases_for(MEDAL, platform)}
    assert list(cases) == ["medal4", "save", "wechat", "moments"]
    for case in cases.values():
        steps = flow(case)
        assert any("勋章挑战进行中" in s.get("aiTap", "") and "去看看" in s["aiTap"] for s in steps)
        assert any("炫一下" in s.get("aiTap", "") for s in steps)
        assert any(all(t in s.get("aiWaitFor", "") for t in
                       ("「分享」", "微信好友", "朋友圈", "保存至相册", "左上角")) for s in steps)
    close = flow(cases["medal4"])
    assert any(all(t in s.get("aiAssert", "") for t in ("月挑战勋章", "打印个数", "获得日期", "二维码"))
               for s in close)
    assert "左上角" in [s["aiTap"] for s in close if "aiTap" in s][-1]
    assert "炫一下" in close[-1]["aiAssert"]
    saved = flow(cases["save"])
    assert "保存至相册" in saved[-3]["aiTap"]
    assert "保存成功" in saved[-2]["aiWaitFor"] and "权限" in saved[-2]["aiWaitFor"]
    assert "权限" in saved[-1]["aiAssert"]
    for key, target in [("wechat", "微信好友"), ("moments", "朋友圈")]:
        steps = flow(cases[key])
        assert target in steps[-3]["aiTap"]
        assert "aiWaitFor" in steps[-2]
        assert all(t in steps[-1]["aiAssert"] for t in ("勋章", "登录", "授权"))
    assert "预览" in cases["wechat"]["expected"] and "联系人列表" in cases["wechat"]["expected"]
    assert "预填" in cases["moments"]["expected"]


@pytest.mark.parametrize("platform", PACKAGES)
@pytest.mark.parametrize("story,model", SCOPES)
def test_native_validation_score_dry_run_and_target_compilation(platform, story, model):
    rows = scenes.cases_for(story, platform, model)
    assert rows == scenes.cases_for(story, platform, model)
    target = dict(ok=True, platform=platform, app_id=PACKAGES["android"],
                  target_package=PACKAGES[platform], platform_mappings=PACKAGES,
                  capabilities=dict(ui_execution_contract="ui-v1",
                                    ui_actions=["launch", "aiTap", "aiWaitFor", "aiAssert"]))
    for row in rows:
        steps = flow(row)
        for index, step in enumerate(steps[1:], 1):
            if "aiTap" in step:
                assert set(step) == {"aiTap"} and "aiWaitFor" in steps[index-1]
                assert not re.search("打印|配网|切换|下拉|授权|允许|发送|发表|联系人|登录|同步|删除|重试", step["aiTap"])
            elif "aiWaitFor" in step:
                assert set(step) == {"aiWaitFor", "timeout"} and 0 < step["timeout"] <= SHORT_TIMEOUT_MS
            else:
                assert set(step) == {"aiAssert"}
        text = row["yaml_content"]
        static = scripts.validate_yaml_static_executable(text, strict=True)
        assert static["ok"] and not static["warnings"], static
        roles = ["launch" if "launch" in s else "guard" if "aiWaitFor" in s else "business" for s in steps]
        score = scripts.score_midscene_yaml_executable(text, generated=True, compiler_roles=[roles])
        assert score["ok"] and score["executionLevel"] == "executable", score
        dry = scripts.dry_run_midscene_yaml(text, app_package=PACKAGES["android"])
        assert dry["ok"] and not dry["runnerTouched"] and not dry["deviceTouched"], dry
        ids = stable_step_ids(row["id"], hashlib.sha256(text.encode()).hexdigest(), text)
        result = compile_ui_case({"yaml_content": text, "step_ids": ids}, target)
        assert result["ok"] and set(result["step_map"]) == set(ids[0]), result
        doc = yaml.safe_load(result["yaml_content"])
        assert set(doc) == {platform, "tasks"}
        assert doc["tasks"][0]["flow"] == [{"launch": PACKAGES[platform]}, *steps[1:]]


@pytest.mark.parametrize('platform',PACKAGES)
def test_late_activity_at_business_launch_is_handled_before_profile_read(platform):
    for story, model in SCOPES:
        for row in scenes.cases_for(story,platform,model):
            steps = flow(row)
            launch, early, optional = steps[:3]
            clear, profile = steps[5:7] if story == MEDAL else steps[3:5]
            assert '活动' in early['aiWaitFor'] and '系统' in early['aiWaitFor']
            assert '圆形叉号' in optional['aiTap'] and '我的' in optional['aiTap']
            assert '没有弹窗' in clear['aiWaitFor']
            assert profile == {'aiTap':'底部导航最右侧的「我的」'}


@pytest.mark.parametrize("platform", PACKAGES)
@pytest.mark.parametrize("model,features", [("EPONE", ("更换耗材","调平")), ("EP7", ("耗材颜色","自检校准"))])
def test_selected_model_uses_complete_segment_not_entire_serial_label(platform,model,features):
    case, = scenes.cases_for(DRESS,platform,model)
    before, _, after = [s["aiAssert"] for s in flow(case) if "aiAssert" in s]
    for assertion in (before,after):
        assert all(w in assertion for w in (model+"-","编号","第一个短横线","完整型号","不接受",*features))
        assert "完整型号严格等于" not in assertion


@pytest.mark.parametrize("platform", PACKAGES)
def test_share_home_never_taps_the_christmas_cta(platform):
    for case in scenes.cases_for(MEDAL, platform):
        _, first, close, second, dismiss, clear, profile = flow(case)[:7]
        assert '圣诞打印季' in first['aiWaitFor'] and '赢好礼' in first['aiWaitFor']
        assert '寻找关注科技教育的你' in second['aiWaitFor']
        assert '圣诞' not in second['aiWaitFor'] and '教育' not in first['aiWaitFor']
        for gate, action in ((first, close), (second, dismiss)):
            assert all(t in gate['aiWaitFor'] for t in ('没有系统询问','圆形叉号','无遮挡','仅有'))
            assert all(t in action['aiTap'] for t in ('下方','圆形叉号','主按钮外侧','无遮挡','我的'))
            assert not any(t in action['aiTap'] for t in ('打印','加入','确定','同意','允许','前往'))
        assert '圣诞' in close['aiTap'] and '教育' in dismiss['aiTap']
        assert '没有弹窗' in clear['aiWaitFor']
        assert profile == {'aiTap': '底部导航最右侧的「我的」'}
    for model in ("EPONE","EP7"):
        assert '圣诞' not in scenes.cases_for(DRESS, platform, model)[0]['yaml_content']
