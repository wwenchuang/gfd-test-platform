"""Exercise the public generation path with deterministic, offline responses."""
import json

import pytest

from task_server.services import requirement_design_model as design


def source(*texts, **options):
    return dict(title="页面状态", version="2", app="测试", prototypes=[],
                clauses=[dict(id=f"P{i}", text=text) for i, text in enumerate(texts, 1)], **options)


def draft(*scenarios):
    points, cases = [], []
    for i, (ref, name) in enumerate(scenarios, 1):
        expected = name + "显示对应的选中状态"
        points.append(dict(id=f"T{i}", refs=[ref], title=name, expected=expected))
        cases.append(dict(id=f"C{i}", title=name, point_ids=[f"T{i}"], precondition="已登录",
                          steps=["选择" + name], expected=expected))
    return dict(points=points, cases=cases, questions=[])


@pytest.mark.parametrize("n", [1, 4, 12, 53])
def test_one_clause_can_cover_any_number_of_distinct_outcomes(monkeypatch, tmp_path, n):
    names = [f"条件{i}" for i in range(n)]
    calls = []

    def call(model, content, *, system_prompt):
        calls.append((content, system_prompt))
        return draft(*[("P1", name) for name in names]), {}, "request"

    monkeypatch.setattr(design, "_call", call)
    result = design.generate(source("分别选择" + "、".join(names), material_scope="description_only",
                                    design_case_limit=9), tmp_path)
    assert len(calls) == 1 and "case_limit" not in str(calls)
    assert [c["title"] for c in result["cases"]] == names
    assert result["coverage"]["case_limit"] is None
    assert not result["checks"]["partial"]


def test_review_keeps_several_branches_of_one_rule_and_ignores_unrelated_cases(monkeypatch, tmp_path):
    calls = []

    def call(model, content, *, system_prompt):
        calls.append(content)
        if len(calls) == 1:
            return draft(("P1", "入口")), {}, "initial"
        return draft(("P1", "重复入口"), ("P2", "首次"), ("P2", "再次")), {}, "review"

    monkeypatch.setattr(design, "_call", call)
    result = design.generate(source("显示入口", "首次与再次状态不同", pilot_focus="检查状态"), tmp_path)
    assert [c["title"] for c in result["cases"]] == ["入口", "首次", "再次"]
    assert len(result["coverage"]["requirements"][1]["case_ids"]) == 2
    assert "case_limit" not in str(calls)
    assert not result["checks"]["partial"]


@pytest.mark.parametrize("fail_first", [False, True])
def test_review_enumerates_all_gaps_even_after_one_batch_fails(monkeypatch, tmp_path, fail_first):
    pages = [f"选项{i:02d}" for i in range(27)]
    batches = []

    def call(model, content, *, system_prompt):
        request = json.loads(content[-1]["text"])
        if "missing_pages" not in request:
            return draft(("P1", pages[0])), {}, "initial"
        batches.append([row["page"] for row in request["missing_pages"]])
        if fail_first and len(batches) == 1:
            raise TimeoutError
        return draft(*[("P1", name) for name in batches[-1]]), {}, "repair"

    monkeypatch.setattr(design, "_call", call)
    result = design.generate(source("涉及页面：" + "、".join(pages)), tmp_path)
    assert len(batches) > 1 and sum(batches, []) == pages[1:]
    gaps = [r["subject"] for r in result["coverage"]["requirements"] if not r["case_ids"]]
    assert gaps == (batches[0] if fail_first else [])
    assert result["checks"]["partial"] is fail_first
    for key in ("cases", "points"):
        assert len({r["id"] for r in result[key]}) == len(result[key]) == len(pages) - len(gaps)
    assert not result["checks"]["uncovered_point_ids"]


def test_uncovered_point_on_an_already_linked_clause_is_reviewed(monkeypatch, tmp_path):
    calls = []

    def call(model, content, *, system_prompt):
        calls.append(content)
        if len(calls) == 1:
            initial = draft(("P1", "首次选择"), ("P1", "再次选择"))
            initial["cases"].pop()
            return initial, {}, "initial"
        followup = json.loads(content[-1]["text"])
        assert [p["title"] for p in followup["uncovered_points"]] == ["再次选择"]
        return draft(("P1", "再次选择")), {}, "repair"

    monkeypatch.setattr(design, "_call", call)
    result = design.generate(source("首次和再次选择要展示不同状态"), tmp_path)
    assert len(calls) == 2
    assert [c["point_ids"] for c in result["cases"]] == [["T1"], ["T2"]]
    assert len(result["coverage"]["requirements"][0]["case_ids"]) == 2
    assert not result["checks"]["uncovered_point_ids"] and not result["checks"]["partial"]


def test_dangling_point_in_supplement_must_remain_visible(monkeypatch, tmp_path):
    repair = draft(("P2", "首次"), ("P2", "再次"))
    repair["cases"].pop()
    replies = iter([draft(("P1", "入口")), repair])
    monkeypatch.setattr(design, "_call", lambda *a, **kw: (next(replies), {}, "reply"))
    result = design.generate(source("显示入口", "首次和再次显示不同状态"), tmp_path)
    assert result["checks"]["partial"]
    assert [p["title"] for p in result["points"] if p["id"] in result["checks"]["uncovered_point_ids"]] == ["再次"]


@pytest.mark.parametrize("same", [False, True])
def test_repairing_navigation_preserves_existing_business_coverage(monkeypatch, tmp_path, same):
    from task_server.services import requirement_scripts, ui_case_draft_service

    def mobile(name):
        response = draft(("P1", name))
        response["cases"][0]["plan"] = dict(kind="ui", platforms=["ios"], evidence="截图", prerequisites=[])
        return response

    first = mobile("保存冒烟")
    smoke = mobile("保存冒烟" if same else "入口冒烟")
    smoke["cases"][0]["navigation"] = {"ios": [{"label": "进入", "visible": "显示入口"}]}
    replies = iter([first, smoke])
    monkeypatch.setattr(design, "_call", lambda *a, **kw: (next(replies), {}, "reply"))
    monkeypatch.setattr(ui_case_draft_service, "_top3_examples", lambda *a: [])
    monkeypatch.setattr(requirement_scripts, "prepare", lambda c, *a: dict(ready=bool(c["navigation"]), reason="入口"))
    result = design.generate(source("入口和保存", requirement_ref={"requirement_id": "test"}), tmp_path)
    assert [c["title"] for c in result["cases"]] == (["保存冒烟"] if same else ["入口冒烟", "保存冒烟"])
    assert result["cases"][0]["scripts"]["ios"]["ready"]
    assert not result["checks"]["uncovered_point_ids"]
    assert result["evidence"]["repairs"][0]["accepted"]


def test_uncited_figma_in_pilot_can_be_added_without_replacing_previous_questions(monkeypatch, tmp_path):
    import hashlib
    from task_server.services.week1_probe import FIXTURE
    data = FIXTURE.read_bytes()
    (tmp_path / "page.png").write_bytes(data)
    story = source("展示选项", pilot_focus="核对布局")
    story["prototypes"] = [dict(id="V1", file="page.png", sha256=hashlib.sha256(data).hexdigest())]
    first, second = draft(("P1", "基本选项")), draft(("V1", "选项布局"))
    first["questions"] = ["权限待确认"]
    second["questions"] = ["间距待确认"]
    replies = iter([first, second])
    monkeypatch.setattr(design, "_call", lambda *a, **kw: (next(replies), {}, "reply"))
    result = design.generate(story, tmp_path)
    assert result["questions"] == ["权限待确认", "间距待确认"]
    assert [c["source_refs"] for c in result["cases"]] == [["P1"], ["V1"]]
    assert not result["checks"]["unreferenced_source_ids"]


def test_export_and_agiletc_keep_every_scenario_on_repeated_delivery(monkeypatch, tmp_path):
    from task_server.services import agiletc_requirement_sync, requirement_standard_export
    names = [f"组合条件{i}" for i in range(101)]
    response = draft(*[("P1", name) for name in names])
    monkeypatch.setattr(design, "_call", lambda *a, **kw: (response, {}, "reply"))
    src = source("选择" + "、".join(names), id="src")
    result = design.generate(src, tmp_path)
    document = requirement_standard_export.document(src, dict(id="run", result=result))
    assert [c["title"] for c in document["cases"]] == names
    root = dict(base="1", root=dict(data=dict(text="测试"), children=[]))
    merged = agiletc_requirement_sync.merge_design(root, "story", result["cases"])
    assert agiletc_requirement_sync.merge_design(merged, "story", result["cases"]) == merged
    nodes = merged["root"]["children"]
    if len(nodes) == 1:  # Earlier versions group all generated items in a shared branch.
        nodes = nodes[0]["children"]
    assert [node["data"]["text"] for node in nodes] == names


def test_truncated_reply_is_discarded_and_scopes_are_retried_separately(monkeypatch, tmp_path):
    scopes = []

    def call(model, content, *, system_prompt):
        scope = next(obj["requirement_scope"] for obj in (json.loads(b["text"]) for b in content)
                     if "requirement_scope" in obj)
        scopes.append([row["source"] for row in scope])
        if len(scopes) == 1:
            raise design._ResponseTooLong("invalid_model_response")
        return draft(*[(r["source"], r["text"]) for r in scope]), {}, "reply" + str(len(scopes))

    monkeypatch.setattr(design, "_call", call)
    result = design.generate(source("首次选择", "再次选择", "取消", "重试"), tmp_path)
    assert scopes == [["P1", "P2", "P3", "P4"], ["P1", "P2"], ["P3", "P4"]]
    assert [case["title"] for case in result["cases"]] == ["首次选择", "再次选择", "取消", "重试"]
    assert not result["checks"]["partial"]
    assert result["evidence"]["request_id"] == "reply2"
    assert result["evidence"]["repairs"][0]["request_id"] == "reply3"


def test_fallback_keeps_all_explicit_points_even_with_stale_generation_targets():
    from task_server.services import ai_skill_service as skills
    points = [f"验收场景{i:02d}" for i in range(17)]
    scenarios = skills._fallback_scenarios_from_analysis(
        "状态校验", "列表", {"requirement_points": points},
        targets={"target_scenarios": 3, "max_scenarios": 8}, error="timeout")
    assert [row["requirement_point"] for row in scenarios] == points


def test_full_generation_keeps_unclassified_branches_for_manual_review():
    from task_server.services import ai_skill_service as skills
    scenarios = [dict(scenario=f"选项{i:02d}", requirement_point="同一入口", expected=f"选项{i:02d}显示")
                 for i in range(12)]
    classified = [dict(title=s["scenario"], coverage=s["requirement_point"]) for s in scenarios[:8]]
    retained, audit = skills._preserve_unclassified_mindmap_scenarios(scenarios, classified, [], mode="full")
    assert audit["final_case_count"] == 12
    assert [row["title"] for row in retained] == [s["scenario"] for s in scenarios[8:]]
    assert all(row["executionLevel"] == "manual" and row["execution_status"] == "未执行" for row in retained)
