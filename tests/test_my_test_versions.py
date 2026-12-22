"""Version membership, time window, and assignment regressions."""
from task_server.services import my_test_versions as versions

NOW = 1796191200000
PROJECT = "project-3d"
CFG = {"project_key": PROJECT, "work_item_type_key": "story", "app_id": "com.kfb.model"}
VERSION_TYPE = "release-type"


def field(key, value):
    return {"field_key": key, "field_value": value}


def requirement(item, version, *, active="qa", finish=False, owner="me", updated=NOW):
    return {
        "id": item, "project_key": PROJECT, "work_item_type_key": "story", "simple_name": "3d",
        "name": f"需求 {item}", "updated_at": updated,
        "fields": [field("planning_version", [version])],
        "relation_fields_detail": [{"field_key": "planning_version", "detail": [
            {"story_id": version, "work_item_type_key": VERSION_TYPE, "project_key": PROJECT},
        ]}],
        "current_nodes": [{"id": active, "name": "QA 测试环境验证" if active == "qa" else "研发",
                           "owners": [owner]}] if active else [],
        "workflow_infos": {"workflow_nodes": [
            {"id": "smoke", "name": "测试冒烟", "owners": [owner], "actual_finish_time": NOW},
            {"id": "qa", "name": "QA 测试环境验证", "owners": [owner],
             "actual_finish_time": NOW if finish else None},
        ]},
    }


def test_recent_version_includes_older_assigned_requirements_but_excludes_other_people():
    current = requirement(101, 201)
    old_story = requirement(102, 201, active=None, finish=True, updated=NOW - 40 * versions.DAY_MS)
    covered_by_other = requirement(103, 201, owner="someone_else")
    old_version_story = requirement(104, 202)
    seen = []

    def read(path, request):
        seen.append(path)
        if path.endswith("/query"):
            assert request["work_item_ids"] == [201, 202, 203]
            return {"data": [
                {"id": n, "project_key": PROJECT, "work_item_type_key": VERSION_TYPE,
                 "name": f"版本 {n}", "sub_stage": "started", "updated_at": modified}
                for n, modified in [(201, NOW), (202, NOW - 31 * versions.DAY_MS), (203, NOW)]
            ]}
        criterion = request["search_group"]["search_params"][0]
        if criterion["param_key"] == "updated_at":
            if path.endswith("/story/search/params"):
                return {"data": [current, old_version_story]}
            assert path.endswith("/" + VERSION_TYPE + "/search/params")
            return {"data": [{"id": 203, "project_key": PROJECT, "work_item_type_key": VERSION_TYPE,
                              "updated_at": NOW}]}
        assert criterion["value"] == [201, 203]
        return {"data": [current, old_story, covered_by_other, current]}

    result = versions.collect(CFG, "me", NOW, read)
    assert len(seen) == 4
    assert [group["id"] for group in result["versions"]] == ["201"]
    group = result["versions"][0]
    assert group["status"] == "in_progress"
    assert [(item["id"], item["status"]) for item in group["requirements"]] == [
        ("101", "todo"), ("102", "done"),
    ]
    assert group["requirements"][0]["steps"][0]["status"] == "done"
    assert group["requirements"][0]["steps"][1]["status"] == "todo"


def test_only_one_explicit_version_can_receive_build_and_batch_evidence():
    base = {"requirement_id": "101", "platform": "android", "package": CFG["app_id"],
            "proof": {"project_key": PROJECT, "planning_version_ids": ["201"]}}
    assert versions.matches_release(base, PROJECT, {CFG["app_id"]}, "101", "201")
    assert not versions.matches_release(base, PROJECT, {CFG["app_id"]}, "101", "202")
    assert not versions.matches_release(base, "other-project", {CFG["app_id"]}, "101", "201")
    assert not versions.matches_release(base, PROJECT, {"other-app"}, "101", "201")
    assert not versions.matches_release(dict(base, proof=dict(base["proof"], planning_version_ids=["201", "202"])),
                                        PROJECT, {CFG["app_id"]}, "101", "201")


def test_preflight_is_visible_without_overriding_personal_node_status():
    evidence = {
        "status": "failed", "execution_settled": True,
        "case_attempts": [
            {"status": "passed"},
            {"status": "failed", "block_code": "fixture_preflight", "result": {"business_executed": False}},
        ],
    }
    assert versions.batch_outcome(evidence) == "preflight_blocked"
    runs = [{"batches": {"regression": {"status": "preflight_blocked", "settled": True}}}]
    assert versions.personal_status("todo", runs) == "todo"
    evidence["case_attempts"].append({"status": "failed", "result": {"business_executed": True}})
    assert versions.batch_outcome(evidence) == "failed"
    runs[0]["batches"]["regression"] = {"status": "running", "settled": False}
    assert versions.personal_status("todo", runs) == "running"
    assert versions.personal_status("done", runs) == "done"


def test_version_commands_only_attach_evidence_with_one_consistent_version():
    from contextlib import closing
    import json
    import sqlite3
    from task_server.services import requirement_command_jobs

    receipts = [
        ("run_tests", {"planning_version_ids": ["201"]}),
        ("run_api_tests", {"selection": {"planning_version_id": "201"}, "api_execution_id": "old_report"}),
        ("run_api_tests", {"selection": {"planning_version_id": "202"}, "api_execution_id": "report"}),
        ("qa_report", {"selection": {"planning_version_id": "201"}, "qa_report": {"planning_version_id": "202"}}),
        ("design_cases", {"status": "awaiting_materials"}),
        ("regress_build", {"planning_version_ids": ["201", "202"]}),
    ]
    with closing(sqlite3.connect(":memory:")) as db:
        requirement_command_jobs._schema(db)
        db.execute("""CREATE TABLE requirement_stage_progress
            (owner,source,app_id,requirement_id,stage,status,design_source)""")
        for index, (intent, value) in enumerate(receipts):
            db.execute("INSERT INTO requirement_commands VALUES (?,?,?,?,?,?,?)", (
                index, "owner", json.dumps([PROJECT, CFG["app_id"]]), "101",
                intent, json.dumps(dict(value, updated_at=index)), 0))
        _, records = versions._receipts(db, "owner", {PROJECT: {CFG["app_id"]}}, by_version=True)
    current, unverified = versions.version_commands(records[PROJECT, "101"], "201")
    assert set(current) == {"run_tests", "run_api_tests"}
    assert current["run_api_tests"]["api_execution_id"] == "old_report"
    assert set(unverified) == {"design_cases"}
    newer, _ = versions.version_commands(records[PROJECT, "101"], "202")
    assert set(newer) == {"run_api_tests"}
    assert newer["run_api_tests"]["api_execution_id"] == "report"


def test_version_requirement_materials_show_links_without_claiming_read_access():
    from task_server.services.my_test_versions import _material_status

    fields = [
        {'field_key':'wiki','field_value':{'link':'https://example.feishu.cn/wiki/abc'}},
        {'field_key':'field_4','field_value':{'link':'https://www.figma.com/design/abc/Example?node-id=1-2'}},
    ]
    assert _material_status(fields, 'wiki', 'field_4') == {'prd':'linked','figma':'linked'}
    assert _material_status(fields[:1], 'wiki', 'field_4') == {'prd':'linked','figma':'missing'}
