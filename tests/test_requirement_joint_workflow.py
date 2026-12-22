"""Work through the same command state machine used by the workbench timer."""
import json
import pytest

from test_requirement_command_jobs import workflow  # noqa: F401
from task_server.services import (requirement_api_command as api, requirement_agent_command as agent,
                                  requirement_command_jobs as jobs, my_test_versions as versions)


def setup_joint(workflow, monkeypatch, state="api_executing"):
    workflow.story["fields"].append({"field_key": "planning_version", "field_value": [52]})
    workflow.row.update(id="c"*64, config_key=json.dumps(["project", "app"]),
                        result=json.dumps({"joint_required": True, "selection": {"planning_version_id": "52"}}))
    outcome = {"status": state, "api_evidence_verified": state in {"api_passed", "api_failed"}, "api_execution_id": "test-run"}
    def submitted(row, cfg, policy, *, version_id, builds, prior=None):
        assert version_id == "52" and [v["build_id"] for v in builds] == ["android-524", "ios-524"]
        assert row["story"] == "7" and row["id"] == "c"*64
        workflow.calls.append(("api", (prior or {}).get("api_execution_id")))
        return outcome.copy()
    monkeypatch.setattr(api, "advance_joint", submitted, raising=False)
    return outcome


def test_enqueue_normal_and_lifecycle_enable_joint_once(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs.designs, "_root", lambda: tmp_path)
    base = dict(project="project", app_id="app", requirement_id=7, title="示例需求")
    for intent, status in [("run_tests", "prepare_and_run"), ("regress_build", "prepare_specified_build"),
                           ("design_cases", "prepare_cases")]:
        command = dict(base, intent=intent, status=status, selection=dict(planning_version_id="52", version_case_design=intent=="design_cases"))
        start = jobs.enqueue("owner", command, full_lifecycle=intent=="design_cases")
        assert jobs.read("owner", start["id"])["joint_required"] is True
        assert start["id"] == jobs.enqueue("owner", command, full_lifecycle=intent=="design_cases")["id"]
    for intent,status in (("design_cases", "prepare_cases"), ("run_api_tests", "prepare_api_tests")):
        assert not jobs.enqueue("owner", dict(base, intent=intent, status=status)).get("joint_required")


@pytest.mark.parametrize("api_state,expected", [
    ("api_executing","joint_api_pending"), ("api_failed","joint_api_failed"),
    ("api_scope_unconfigured","joint_api_blocked"), ("api_coverage_blocked","joint_api_blocked"),
    ("api_passed","completed")])
def test_joint_gates_smoke_node_and_remaining(workflow, monkeypatch, api_state, expected):
    setup_joint(workflow, monkeypatch, api_state)
    result = workflow.run()
    assert result["status"] == expected
    assert ("api", None) in workflow.calls
    assert result["joint_api"]["status"] == api_state and len(result["smoke"]) == 2
    assert ("node_verified" in workflow.calls) == (expected == "completed")
    assert (("ios", False) in workflow.calls) == (expected == "completed")


def test_prior_receipt_is_reused_while_mobile_smoke_pending(workflow, monkeypatch):
    setup_joint(workflow, monkeypatch)
    workflow.phases["android"] = "smoke_running"
    workflow.row["result"] = json.dumps({"joint_required": True, "joint_api": {"api_execution_id": "old"}})
    assert workflow.run()["status"] == "smoke_pending"
    assert ("api", "old") in workflow.calls


def test_joint_cannot_advance_when_version_changed(workflow, monkeypatch):
    setup_joint(workflow, monkeypatch)
    workflow.story["fields"][-1]["field_value"] = [53]
    assert workflow.run()["status"] == "qa_version_unverified"
    assert not workflow.calls


def test_no_agiletc_or_devices_before_audit(workflow):
    workflow.draft["coverage"]["requirements"][0]["case_ids"] = []
    blocked = workflow.run()
    assert blocked["status"] == "prd_design_coverage_pending" and blocked["review_gaps"][0]["code"] == "scope_uncovered"
    assert not workflow.calls


@pytest.mark.parametrize("text", ["帮我测一下机器装扮，同步测试 API", "机器装扮 UI 和接口一起测", "回归机器装扮，同时跑接口"])
def test_skill_joint_intent_cannot_be_downgraded_to_debug(text):
    def model(intent):
        return lambda _: {"intent":intent, "requirement":"机器装扮"}
    assert agent.parse_command(text, model=model("run_tests"))[0] == "run_tests"
    with pytest.raises(ValueError):
        agent.parse_command(text, model=model("run_api_tests"))


def test_verified_mobile_does_not_mask_missing_api(workflow, tmp_path, monkeypatch):
    from task_server.services import feishu_project_defects
    workflow.story["fields"].append(dict(field_key="planning_version", field_value=[52]))
    command = dict(workflow.run(), app_id="app", joint_required=True)
    monkeypatch.setattr(jobs.designs, "_root", lambda: tmp_path)
    monkeypatch.setattr(versions, "_release_rows", lambda _: [])
    monkeypatch.setattr(feishu_project_defects, "batch_review", lambda _: {})
    row = dict(workflow.row, id="a"*64, result=json.dumps({"selection": {"planning_version_id":"52","finish_qa":True}}))
    result = jobs._advance_qa_report(row, workflow.cfg, {"user_id":"owner"}, workflow.policy, execution_receipt=command)
    assert all(p["regression"]["status"]=="passed" for p in result["qa_report"]["platforms"])
    assert result["status"] == "qa_report_incomplete" and not result["qa_report"]["accepted"]
    assert result["qa_report"]["joint_api"]["status"] == "api_scope_unconfigured"


@pytest.mark.parametrize("mode", ["running","blocked","failed","exempt","verified"])
def test_workbench_card_and_private_receipt_keep_only_visible_details(mode):
    from task_server.services import requirement_joint
    api_row = dict(status="api_"+mode, api_target={"job_id":"x"}, api_scope={"project":"secret"},
                   api_plan=[{"token":"secret"}], api_cases=[{"name":"测试"}], api_execution_id="run")
    receipt = dict(status="lifecycle_pending", full_lifecycle=True,
                   lifecycle_execution=dict(joint_api=api_row),joint_api=api_row,qa_report=dict(joint_api=api_row))
    for details in (True, False):
        visible = requirement_joint.display(receipt, details=details)
        assert "secret" not in str(visible)
        assert ("测试" in str(visible)) == details
        card = versions.summarize_command(receipt, include_api=details)
        assert ("joint_api" in card) == details and "secret" not in str(card)
    assert "api_plan" in receipt["joint_api"]


@pytest.mark.parametrize("command",["只测 Android 机器装扮的接口","机器装扮只跑 API","只测机器装扮的接口，同步生成用例"])
def test_no_mobile_dispatch_for_explicit_api_only(command):
    with pytest.raises(ValueError):
        agent.parse_command(command,model=lambda _: dict(intent="run_tests",requirement="机器装扮"))


def test_finished_smoke_failure_keeps_polling_original_api_without_relaunch(workflow,monkeypatch):
    outcome=setup_joint(workflow,monkeypatch)
    workflow.phases["ios"]="smoke_blocked"
    first=workflow.run()
    assert first["status"]=="joint_api_finishing"
    assert first["mobile_status"]=="smoke_blocked"
    outcome.update(status="api_passed",api_evidence_verified=True)
    source=dict(title="示例需求",clauses=[dict(text="检查示例")],requirement_ref={
        "source":"feishu-project:project","app_id":"app","requirement_id":"7","revision":"requirements-v1"})
    monkeypatch.setattr(jobs.designs,"completed_design",lambda *a:(source,{"result":workflow.draft}))
    workflow.row["result"]=json.dumps(first)
    second=workflow.run()
    assert second["status"]=="smoke_blocked" and second["joint_api"]["status"]=="api_passed"
    assert workflow.calls.count(("ios",True))==1 and "node_verified" not in workflow.calls


def test_formal_report_rechecks_live_platform_scope(workflow, tmp_path, monkeypatch):
    from task_server.services import feishu_project_defects
    workflow.story["fields"].extend([dict(field_key="planning_version", field_value=[52]),
                                     dict(field_key="pf",field_value=[{"label":"Android"}])])
    command = dict(workflow.run(), app_id="app", joint_required=True)
    monkeypatch.setattr(jobs.designs, "_root", lambda: tmp_path)
    monkeypatch.setattr(versions, "_release_rows", lambda _: [])
    monkeypatch.setattr(feishu_project_defects, "batch_review", lambda _: {})
    monkeypatch.setattr(jobs.project,"project_post",lambda *a,**k:{"data":[{"field_name":"平台","field_key":"pf"}]})
    workflow.policy.update(planning_version_id="52",joint_api=dict(planning_version_id="52",applicable=False,reason="本地显示"))
    row = dict(workflow.row,id="a"*64,result=json.dumps({"selection":{"planning_version_id":"52","finish_qa":True}}))
    result=jobs._advance_qa_report(row, workflow.cfg, {"user_id":"owner"}, workflow.policy,execution_receipt=command)
    assert result["status"]=="qa_report_incomplete" and result["qa_report"]["scope"]["status"]=="conflict"


@pytest.mark.parametrize('change', ['new_build', 'lost', 'changed', 'other_version'])
def test_retry_after_reservation_uses_original_builds_only(workflow, monkeypatch, change):
    from task_server.services import feishu_build_plan
    from test_requirement_command_jobs import _build
    setup_joint(workflow, monkeypatch)
    expected = [_build(p) for p in ('android', 'ios')]
    marker = dict(version_id='53' if change == 'other_version' else '52', builds=expected)
    workflow.row['result'] = json.dumps(dict(joint_required=True, _joint_reservation=marker))
    monkeypatch.setattr(feishu_build_plan, 'current_builds',
                        lambda *_: [dict(b, build_id=b['platform']+'-526') for b in expected])

    def lookup(cfg, event, source, selection):
        p = selection['platform']
        assert selection['id'] == p+'-524' and source == 'source'
        if change == 'lost' and p == 'ios':
            return 'specified_build_missing', None, None
        build = _build(p)
        if change == 'changed':
            build['version_code'] = '525'
        return 'ready', build, 524

    monkeypatch.setattr(feishu_build_plan, 'specified_build', lookup)
    result = workflow.run()
    if change == 'new_build':
        assert result['builds'] == expected and result['status'] == 'joint_api_pending'
        assert result['build_sequences']['ios'] == dict(sequence=524, build_id='ios-524')
    else:
        assert result['status'] in {'qa_build_scope_mismatch','qa_version_unverified'}
        assert ('ios', True) not in workflow.calls and ('android', True) not in workflow.calls


def test_lifecycle_keeps_initial_reservation_across_worker_restart(monkeypatch):
    marker = dict(version_id='52', builds=[dict(build_id='snapshot')])
    prior = dict(selection=dict(planning_version_id='52'), design={}, agiletc_url='link', material_revision='r',
                 prd_review_revision='p', joint_required=True, _joint_reservation=marker)

    def advance(row, *_args):
        assert json.loads(row['result'])['_joint_reservation'] == marker
        return dict(status='joint_api_pending')

    monkeypatch.setattr(jobs, 'advance', advance)
    assert jobs._advance_lifecycle({}, [], {}, prior)['lifecycle_status'] == 'joint_api_pending'


def test_conflicting_feishu_platform_blocks_before_smoke_or_writeback(workflow,monkeypatch):
    setup_joint(workflow,monkeypatch,'api_passed')
    workflow.policy.update(planning_version_id='52',joint_api=dict(planning_version_id='52',applicable=False,reason='布局'))
    workflow.story['fields'].append(dict(field_key='pf',field_value=[{'label':'Android'}]))
    monkeypatch.setattr(jobs.project,'project_post',lambda *a,**k:{'data':[{'field_name':'平台','field_key':'pf'}]})
    assert workflow.run()['status']=='qa_build_scope_mismatch'
    assert not workflow.calls


@pytest.mark.parametrize('new_time', [10, 11])
def test_newer_unstarted_execution_prevents_acceptance_of_old_pass(workflow, tmp_path, monkeypatch, new_time):
    from task_server.services import requirement_intake, feishu_project_defects
    workflow.story['fields'].append(dict(field_key='planning_version',field_value=[52]))
    old = workflow.run()
    monkeypatch.setattr(jobs.designs, '_root', lambda: tmp_path)
    monkeypatch.setattr(versions, '_release_rows', lambda _: [])
    monkeypatch.setattr(feishu_project_defects, 'batch_review', lambda _: {})
    new = dict(full_lifecycle=True, selection=dict(planning_version_id='52'),joint_required=True)
    with requirement_intake._db() as db:
        jobs._schema(db)
        for identifier, intent, result in [('old','run_tests',dict(old,updated_at=10)),
                                           ('new','design_cases',dict(new,updated_at=new_time))]:
            db.execute('INSERT INTO requirement_commands VALUES (?,?,?,?,?,?,?)',
                       (identifier,'owner',json.dumps(['project','app']),'7',intent,json.dumps(result),jobs.TERMINAL_DUE))
    workflow.row.update(intent='qa_report')
    workflow.policy.update(planning_version_id='52',joint_api=dict(planning_version_id='52',applicable=False,reason='布局'))
    monkeypatch.setattr(jobs.project,'project_post',lambda *a,**k:{'data':[]})
    assert workflow.run()['qa_report']['accepted'] is False
