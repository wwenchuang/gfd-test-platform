import pytest

from task_server.services import requirement_agent_command as command
from task_server.services import requirement_progress as progress


def test_progress_only_cannot_be_converted_to_execution():
    utterance = "多色线盒测到哪了，只查进度"
    assert command.parse_command(utterance, model=lambda _: dict(
        intent="check_progress", requirement="多色线盒")) == ("check_progress", "多色线盒", None)
    with pytest.raises(ValueError):
        command.parse_command(utterance, model=lambda _: dict(intent="run_tests", requirement="多色线盒"))


def test_progress_differentiates_business_failure_and_preflight_blocking():
    runs = [
        {"platform": "android", "batches": {"regression": {"status": "failed", "id": "android", "settled": True}}},
        {"platform": "ios", "batches": {"regression": {"status": "preflight_blocked", "id": "ios", "settled": True}}},
    ]
    snapshot = dict(stage="qa", version="33", configured=True)
    assert progress.next_steps(snapshot, runs, None) == [
        dict(kind="inspect_failure", platform="android", batch_id="android"),
        dict(kind="resolve_preflight", platform="ios", batch_id="ios"),
    ]


def test_signed_report_and_running_evidence_have_distinct_next_steps():
    snapshot = dict(stage="qa", version="33", configured=True)
    running = [{"platform": "ios", "batches": {"smoke": {"status": "running", "settled": False}}}]
    assert progress.next_steps(snapshot, running, None) == [{"kind": "execution_running"}]
    assert progress.next_steps(snapshot, [], {"status": "qa_completed"}) == [{"kind": "qa_finished"}]
    assert progress.next_steps(snapshot, [], None) == [{"kind": "awaiting_build"}]


def test_material_gap_precedes_calling_the_design_skill():
    snapshot = dict(stage="development", version="33", configured=True)
    assert progress.next_steps(snapshot, [], None) == [{"kind": "prepare_design"}]
    snapshot["materials"] = [{"source": "prd", "status": "blocked"}]
    assert progress.next_steps(snapshot, [], None) == [{"kind": "resolve_materials"}]


@pytest.mark.parametrize(("node", "expected_stage"), [
    ("qa测试环境验证", "qa"), ("产品发布前体验", "pre_release"), ("生产验收", "production"),
])
def test_progress_uses_the_live_qa_stage_and_fixed_planning_version(node, expected_stage):
    cfg = dict(project_key="space", work_item_type_key="story", app_id="app", mode="qa_build_smoke")
    policies = {"space": {"71": {"aliases": ["多色线盒"], "case_link_fields": ["case_url"],
                                 "required_platforms": ["android", "ios"]}}}
    link = "http://qa-agiletc.gongfudou.com/caseManager/3/3718/undefined/0"

    def post(path, body):
        assert path.endswith("/query")
        assert body["work_item_ids"] == [71]
        assert "planning_version" in body["fields"]
        return {"data": [{
            "id": 71, "project_key": "space", "simple_name": "spaces", "work_item_type_key": "story",
            "name": "多色线盒", "current_nodes": [{"id": "qa", "name": node}],
            "fields": [{"field_key": "planning_version", "field_value": [52]},
                       {"field_key": "case_url", "field_value": link}],
            "workflow_infos": {"workflow_nodes": [
                {"id": "smoke", "name": "测试冒烟", "actual_finish_time": 42},
                {"id": "qa", "name": node},
            ]},
        }]}

    observed = command.inspect_requirement("多色线盒已出报告了吗", [cfg], post=post, policies=policies,
                                           model=lambda _: {"intent": "check_progress", "requirement": "多色线盒"})
    assert observed["status"] == "requirement_progress"
    assert observed["progress"]["stage"] == expected_stage
    assert observed["progress"]["version"] == "52"
    assert observed["progress"]["case_url"] == link
    assert [stage["status"] for stage in observed["progress"]["milestones"]] == ["done", "active"]


def test_progress_route_uses_read_only_dispatch_for_submit_and_preview(tmp_path, monkeypatch):
    import json
    from unittest.mock import Mock
    from task_server import requirement_design_http as http
    from task_server.services import feishu_requirement_sync, requirement_command_jobs

    source = tmp_path / "source.json"
    source.write_text(json.dumps({"user_id": "u"}))
    monkeypatch.setenv("MIDSCENE_FEISHU_REQUIREMENT_CONFIG", str(source))
    monkeypatch.delenv("MIDSCENE_REQUIREMENT_COMMAND_POLICY", raising=False)
    monkeypatch.setattr(http, "_actor", lambda handler: ("u", "tester"))
    monkeypatch.setattr(feishu_requirement_sync, "_config", lambda cfg: None)
    monkeypatch.setattr(command, "inspect_requirement", lambda *args, **kwargs: {
        "status": "requirement_progress", "project": "space", "requirement_id": 71,
    })
    reader = Mock(return_value={"next_steps": [{"kind": "awaiting_build"}]})
    enqueue = Mock(side_effect=AssertionError("progress lookup must not queue execution"))
    monkeypatch.setattr(progress, "read", reader)
    monkeypatch.setattr(requirement_command_jobs, "enqueue", enqueue)
    routes = {}
    http.register_routes(lambda _: lambda fn: fn, lambda path: lambda fn: routes.setdefault(path, fn))
    for preview in (True, False):
        handler = Mock()
        handler._body.return_value = {"command": "多色线盒测到哪了", "preview": preview}
        routes[http.BASE + "/command"](handler, {})
        reply, code = handler._json.call_args.args
        assert code == 200 and reply["progress"]["next_steps"] == [{"kind": "awaiting_build"}]
    assert reader.call_count == 2
    enqueue.assert_not_called()



def test_pre_release_uses_current_node_with_historical_qa_failure_visible():
    failed = [{"platform": "android", "batches": {"regression": {"status": "failed", "id": "receipt", "settled": True}}}]
    context = {"stage": "pre_release", "version": "52", "configured": True}
    assert progress.next_steps(context, failed, None) == [{"kind": "pre_release_experience"}]


def test_progress_reads_active_design_fields_and_marks_unavailable_schedule_data():
    cfg = dict(project_key="space", work_item_type_key="story", app_id="app", mode="development_design")
    policies = {"space": {"71": {"aliases": ["得勋章送耗材方案"], "design_node_id": "design"}}}

    def post(path, body):
        assert path.endswith("/query") and body["expand"] == {"need_workflow": True}
        return {"data": [{
            "id": 71, "project_key": "space", "work_item_type_key": "story",
            "name": "得勋章送耗材方案", "current_nodes": [{"id": "design", "name": "测试用例设计"}],
            "fields": [{"field_key": "planning_version", "field_value": [52]}],
            "workflow_infos": {"workflow_nodes": [
                {"id": "review", "name": "测试用例评审"},
                {"id": "design", "name": "测试用例设计", "schedules": [
                    {"estimate_start_date": 42, "estimate_end_date": None, "points": None},
                ]},
            ]},
        }]}

    result = command.inspect_requirement("勋章测到哪了", [cfg], post=post, policies=policies,
                                         model=lambda _: {"intent": "check_progress", "requirement": "勋章"})
    review, design = result["progress"]["milestones"]
    assert review["status"] == "waiting" and "missing_fields" not in review
    assert design["status"] == "active" and design["missing_fields"] == ["schedule", "estimate"]

    assert command._node_schedule_summary({}) == {"schedule_verified": False}


def test_progress_shows_versioned_design_blockers_instead_of_generic_review(monkeypatch):
    from contextlib import nullcontext
    from task_server.services import business_line_service, my_test_versions, requirement_intake

    result = {"progress": dict(stage="development", version="52", configured=True, case_url="case"),
              "project": "space", "requirement_id": 71, "app_id": "app"}
    receipt = dict(id="c" * 64, status="figma_design_synced", case_count=28,
                   review_gaps=[{"code": "expectations_unresolved", "count": 7},
                                {"code": "script_not_ready", "case": "C1", "platform": "ios"},
                                {"code": "script_not_ready", "case": "C1", "platform": "android"}])
    monkeypatch.setattr(progress, "require_ui_actor", lambda *args, **kwargs: {"user_id": "owner"})
    monkeypatch.setattr(business_line_service, "configured_test_application", lambda _: {})
    monkeypatch.setattr(requirement_intake, "_db", lambda: nullcontext(None))
    monkeypatch.setattr(my_test_versions, "_receipts",
                        lambda *args, **kwargs: ({}, {("space", "71"): {"52": {"design_cases": receipt}}}))
    monkeypatch.setattr(my_test_versions, "_release_rows", lambda _: [])
    observed = progress.read({}, result, [], {}, preview_materials=lambda *_: [])
    assert observed["next_steps"] == [{"kind": "resolve_design_review"}]
    assert observed["design_task"] == dict(id=receipt["id"], status="figma_design_synced",
        version_verified=True, case_count=28, unresolved_expectations=7, script_cases=1, coverage_gaps=0)

    # An unversioned historical receipt can be inspected, but does not inform a current-stage decision.
    monkeypatch.setattr(my_test_versions, "_receipts",
                        lambda *args, **kwargs: ({}, {("space", "71"): {None: {"design_cases": receipt}}}))
    historical = progress.read({}, result, [], {}, preview_materials=lambda *_: [])
    assert historical["design_task"]["version_verified"] is False
    assert historical["next_steps"] == [{"kind": "review_cases"}]
