import json
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from task_server.services import (
    feishu_build_plan, feishu_development_design, feishu_wiki_acceptance, requirement_command_jobs as jobs,
    requirement_build_replay, requirement_intake, ui_execution_service,
)


def _build(platform):
    return dict(platform=platform, package="app." + platform, source_id="source",
                build_id=platform + "-524", environment="qa", version_name="2.0.6", version_code="524")


def _batch(identifier):
    platform = identifier.split("-")[0]
    return dict(ui_batch_id=identifier, owner_user_id="owner", app_id="app",
                execution_settled=True, status="passed", report_status="ready", report_revision="a"*64, finished_ns=1_700_000_000,
                selection={"expected_build": _build(platform)},
                case_attempts=[dict(platform=platform, status="passed", job_id="job-" + identifier)])


@pytest.fixture
def workflow(monkeypatch):
    calls = []
    phase = {"android": "smoke_passed", "ios": "smoke_passed"}
    platforms = ["android", "ios"]
    default_prd = "https://tenant.feishu.cn/wiki/Story"
    story = {"id": 7, "name": "示例需求", "current_nodes": [{"id": "smoke"}], "fields": [
        {"field_key": "wiki", "field_value": default_prd},
        {"field_key": "design", "field_value": "https://www.figma.com/design/Mobile/name?node-id=1-2"},
    ]}

    def wiki_clauses(link):
        if link != default_prd:
            feishu_wiki_acceptance.wiki_reference(link)
        return ["检查示例"]

    monkeypatch.setattr(feishu_wiki_acceptance, "read_wiki_clauses", wiki_clauses)
    monkeypatch.setattr(feishu_wiki_acceptance, "read_wiki_material",
                        lambda link: feishu_wiki_acceptance.DocumentMaterial(wiki_clauses(link)))
    monkeypatch.setattr(jobs.design_materials.knowledge_service, "figma_api_json", lambda *a: {
        "version": "v1",
        "document": {"type": "DOCUMENT", "children": [{"id": "1:2", "type": "FRAME", "name": "示例需求"}]},
    })
    event = {"revision": "requirements-v1", "acceptance_criteria": ["检查示例"]}
    result = {"status": "design_completed", "source_id": "source", "design_id": "design"}
    cfg = dict(project_key="project", work_item_type_key="story", username="qa", app_id="app",
               mode="qa_build_smoke", current_node_ids=["smoke"], build_source="packaging_hook",
               figma_field="design", figma_files=["Mobile"], qa_packages={p: "app." + p for p in platforms})
    policy = dict(aliases=["示例需求"], case_link_fields=["case_link"], design_node_name="测试用例设计",
                  design_node_id="design", smoke_node_id="smoke", required_platforms=platforms)
    row = dict(story="7", owner="owner", intent="run_tests", result=json.dumps({"status": "queued"}))
    monkeypatch.setattr(jobs, "_story", lambda *a: story)
    monkeypatch.setattr(jobs.project, "project_headers", lambda: {"X-USER-KEY": "qa-feishu"})
    monkeypatch.setattr(jobs, "actor_from_trusted_username", lambda _: {"user_id": "owner"})
    monkeypatch.setattr(jobs, "actor_context", lambda _: nullcontext())
    monkeypatch.setattr(jobs, "require_ui_actor", lambda *a, **k: None)
    monkeypatch.setattr(jobs.designs, "authorized", lambda *a: True)
    monkeypatch.setattr(jobs, "_item", lambda *a, **kw: (event, None))
    monkeypatch.setattr(requirement_intake, "_event", lambda x: x)
    monkeypatch.setattr(requirement_intake, "record_stage", lambda *a: None)
    monkeypatch.setattr(feishu_development_design, "create_design", lambda *a: result)
    draft = {"cases": [{"id": "C1", "plan": {"kind": "ui", "platforms": platforms},
                        "scripts": {p: {"ready": True} for p in platforms}}],
             "checks": {"draft_complete": True},
             "coverage": {"requirements": [{"source": "P1", "case_ids": ["C1"]}]}}
    source = dict(figma_refs=[dict(file_key='Mobile',node_id='1:2',version='v1')],
                  prototypes=[dict(id='V1',sha256='a'*64)])
    monkeypatch.setattr(jobs.designs, "completed_design", lambda *a: (source, {"result": draft}))
    monkeypatch.setattr(feishu_build_plan, "current_builds", lambda *a: [
        _build(p) for p in platforms
    ])

    def sync(*a):
        calls.append("case_link_verified")
        return "agiletc_url"

    def submit(cfg, event, link, build, *, current_source, hold_remaining):
        p = build["platform"]
        calls.append((p, hold_remaining))
        return {"status": phase[p] if hold_remaining else "submitted", "batches": [{"platform": p, "ui_batch_id": p + ("-smoke" if hold_remaining else "-reg") }]}

    def finish(cfg, requirement, label, identifier, fetch, headers):
        if identifier == "design":
            story["current_nodes"] = [{"id": "review"}]
            calls.append("design_verified")
        elif identifier == "review":
            calls.append("review_verified")
        else:
            calls.append("node_verified")
        return "completed"

    monkeypatch.setattr(jobs, "_sync_and_writeback", sync)
    monkeypatch.setattr(jobs, "_finish_node", finish)
    monkeypatch.setattr(feishu_build_plan, "submit_build", submit)
    monkeypatch.setattr(requirement_build_replay, "prepare", lambda *a: {"status": "ready"})
    monkeypatch.setattr(requirement_build_replay, "submit", lambda *a, hold_remaining:
                        submit(None, None, None, {"platform": "android"}, current_source=None,
                               hold_remaining=hold_remaining))
    monkeypatch.setattr(ui_execution_service, "get_ui_batch", lambda actor, identifier: _batch(identifier))
    return SimpleNamespace(run=lambda: jobs.advance(row, [cfg], policy), calls=calls, phases=phase, story=story,
                           row=row, cfg=cfg, draft=draft, policy=policy)


def test_smoke_then_node_writeback_then_remaining(workflow):
    assert workflow.run()["status"] == "completed"
    assert workflow.calls == ["case_link_verified", ("android", True), ("ios", True),
                              "node_verified", ("android", False), ("ios", False)]


def test_failed_smoke_keeps_receipts_without_remaining_or_node_write(workflow):
    workflow.phases["ios"] = "smoke_blocked"
    result = workflow.run()
    assert result["status"] == "smoke_blocked"
    assert len(result["smoke"]) == 2
    assert workflow.calls == ["case_link_verified", ("android", True), ("ios", True)]


def test_stage_changed_stops_before_agiletc_or_device_access(workflow):
    workflow.story["current_nodes"] = [{"id": "development"}]
    assert workflow.run()["status"] == "stage_changed"
    assert workflow.calls == []


def test_case_design_only_completes_when_link_design_and_review_nodes_verified(workflow):
    workflow.story["current_nodes"] = [{"id": "design"}]
    workflow.story["workflow_infos"] = {"workflow_nodes": [
        {"id": "review", "name": "测试用例评审", "owners": ["qa-feishu"]},
    ]}
    workflow.row["intent"] = "design_cases"
    workflow.cfg["mode"] = "development_design"
    outcome = workflow.run()
    assert outcome["status"] == outcome["design_node"] == outcome["review_node"] == "completed"
    assert workflow.calls == ["case_link_verified", "design_verified", "review_verified"]


def test_review_blocks_completion_if_scripts_are_not_executable(workflow):
    workflow.story["current_nodes"] = [{"id": "design"}]
    workflow.row["intent"] = "design_cases"
    workflow.cfg["mode"] = "development_design"
    workflow.draft["cases"][0]["scripts"]["ios"]["ready"] = False
    assert workflow.run()["status"] == "case_review_blocked"
    assert workflow.calls == ["case_link_verified"]


def test_specified_build_never_falls_back_or_advances_the_shared_smoke_node(workflow, monkeypatch):
    workflow.row["intent"] = "regress_build"
    workflow.row["result"] = json.dumps({"selection": {"sequence": 524, "platform": "android"}})
    monkeypatch.setattr(feishu_build_plan, "specified_build", lambda *a: ("specified_build_missing", None, None))
    assert workflow.run()["status"] == "specified_build_missing"
    assert workflow.calls == ["case_link_verified"]
    workflow.calls.clear()
    monkeypatch.setattr(feishu_build_plan, "specified_build", lambda *a: (
        "ready", _build("android"), 524))
    assert workflow.run()["status"] == "completed"
    assert workflow.calls == ["case_link_verified", ("android", True), ("android", False)]


def test_material_wait_precedes_case_sync_and_resumes_same_command(workflow, monkeypatch):
    wiki = "https://tenant.feishu.cn/wiki/LineBox"
    workflow.cfg.update(acceptance_field="wiki", figma_field="old", figma_files=["Mobile"])
    workflow.policy["figma_field"] = "design"
    workflow.story["fields"] = [
        {"field_key": "wiki", "field_value": wiki},
        {"field_key": "design", "field_value": "https://www.figma.com/design/Mobile/name?node-id=1-2"},
    ]
    pl = []
    monkeypatch.setattr(feishu_development_design, "create_design",
                        lambda cfg,event,link: pl.append((cfg["figma_field"],link)) or
                        {"status":"design_completed", "source_id":"source", "design_id":"design"})
    monkeypatch.setenv("MIDSCENE_FEISHU_DOCS_HOST", "tenant.feishu.cn")
    monkeypatch.setenv("MIDSCENE_FEISHU_DOCS_IDENTITY", "user")
    monkeypatch.setenv("MIDSCENE_FEISHU_DOCS_USER_DOCUMENTS", "wiki/Puzzle")
    parked = workflow.run()
    assert parked["status"] == "awaiting_materials"
    assert [(row["source"],row["status"]) for row in parked["materials"]] == [("prd","blocked")]
    assert not workflow.calls and not pl

    workflow.row["result"] = json.dumps(parked)
    monkeypatch.setenv("MIDSCENE_FEISHU_DOCS_USER_DOCUMENTS", "wiki/Puzzle wiki/LineBox")
    assert workflow.run()["status"] == "completed"
    assert pl == [("design", [workflow.story["fields"][1]["field_value"]])]


def test_worker_rechecks_parked_task_and_clears_old_blocker(workflow, tmp_path, monkeypatch):
    import sqlite3
    import time

    db_path = tmp_path / "commands.sqlite3"
    source = tmp_path / "source.json"
    policy = tmp_path / "policy.json"
    # A new run is version-bound. These two archive/material fixtures are UI-only.
    from task_server.services import requirement_api_joint
    workflow.story["fields"].append(dict(field_key="planning_version", field_value=[52]))
    workflow.policy["joint_api"] = dict(planning_version_id="52", applicable=False, reason="界面展示")
    workflow.policy["planning_version_id"] = "52"
    monkeypatch.setattr(jobs.project, "project_post", lambda *a, **kw: {"data":[]})
    monkeypatch.setattr(requirement_api_joint, "current_actor", lambda: dict(kind="user", username="qa", user_id="owner"))
    workflow.cfg["user_id"] = "owner"
    source.write_text(json.dumps([workflow.cfg]))
    policy.write_text(json.dumps({"project":{"7":workflow.policy}}))
    monkeypatch.setenv("MIDSCENE_FEISHU_REQUIREMENT_CONFIG", str(source))
    monkeypatch.setenv("MIDSCENE_REQUIREMENT_COMMAND_POLICY", str(policy))

    def db():
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        return conn

    monkeypatch.setattr(jobs.designs, "_db", db)
    monkeypatch.setattr(jobs, "_config", lambda cfg: None)
    decision = dict(status="prepare_and_run", project="project", app_id="app",
                    requirement_id=7, intent="run_tests", title="示例需求")
    queued = jobs.enqueue("owner", decision)
    current = time.time()
    with monkeypatch.context() as clock:
        clock.setattr(jobs.time, "time", lambda: current)
        def denied(_):
            raise ValueError("prd_document_out_of_scope")

        clock.setattr(feishu_wiki_acceptance, "read_wiki_material", denied)
        jobs.tick()
    parked = jobs.read("owner", queued["id"])
    assert parked["status"] == "awaiting_materials" and parked["materials"]
    assert not workflow.calls
    assert jobs.enqueue("owner", decision)["id"] == queued["id"]
    monkeypatch.setattr(jobs.time, "time", lambda: current + 61)
    jobs.tick()
    ready = jobs.read("owner", queued["id"])
    assert ready["status"] == "completed"
    assert "materials" not in ready
    jobs.tick()
    assert workflow.calls.count(("android", True)) == 1


def test_opted_in_design_resumes_a_synced_receipt_once(tmp_path, monkeypatch):
    import sqlite3

    def db():
        conn = sqlite3.connect(tmp_path / "design-node.sqlite3")
        conn.row_factory = sqlite3.Row
        return conn

    monkeypatch.setattr(jobs.designs, "_db", db)
    command = dict(status="prepare_cases", project="project", app_id="app", requirement_id=7,
                   intent="design_cases", title="勋章")
    task = jobs.enqueue("owner", command)
    synced = dict(status="figma_design_synced", design={"source_id": "existing", "design_id": "old-design"},
                  agiletc_url="https://example.test/cases/3736", title="勋章", case_count=28)
    with db() as conn:
        conn.execute("UPDATE requirement_commands SET result=?,due=? WHERE id=?",
                     (json.dumps(synced), jobs.TERMINAL_DUE, task["id"]))
    assert jobs.enqueue("owner", command)["status"] == "figma_design_synced"
    resumed = jobs.enqueue("owner", command, resume_synced_design=True)
    assert resumed["id"] == task["id"] and resumed["status"] == "design_node_pending"
    assert resumed["case_count"] == 28 and resumed["design"] == synced["design"]
    assert jobs.enqueue("owner", command, resume_synced_design=True) == resumed
    with db() as conn:
        assert conn.execute("SELECT due FROM requirement_commands WHERE id=?", (task["id"],)).fetchone()["due"] == 0
        completed = {**resumed, "status": "completed", "design_node": "completed"}
        conn.execute("UPDATE requirement_commands SET result=?,due=? WHERE id=?",
                     (json.dumps(completed), jobs.TERMINAL_DUE, task["id"]))
    assert jobs.enqueue("owner", command, resume_synced_design=True)["status"] == "completed"
    retry = jobs.enqueue("owner", command, resume_synced_design=True, resume_completed_design=True)
    assert retry["id"] == task["id"] and retry["status"] == "design_node_pending"
    assert retry["design"] == synced["design"] and retry["case_count"] == 28
    with db() as conn:
        completed["review_node"] = "completed"
        conn.execute("UPDATE requirement_commands SET result=?,due=? WHERE id=?",
                     (json.dumps(completed), jobs.TERMINAL_DUE, task["id"]))
    assert jobs.enqueue("owner", command, resume_synced_design=True,
                        resume_completed_design=True)["review_node"] == "completed"


def test_description_retry_reuses_only_unsynced_terminal_task(tmp_path, monkeypatch):
    import sqlite3

    def db():
        conn = sqlite3.connect(tmp_path / "description.sqlite3")
        conn.row_factory = sqlite3.Row
        return conn

    monkeypatch.setattr(jobs.designs, "_db", db)
    command = dict(status="prepare_cases", project="project", app_id="app", requirement_id=7,
                   intent="design_cases", title="字体兜底")
    task = jobs.enqueue("owner", command)
    failed = {"status": "description_changed", "design": {"source_id": "outdated"}}
    with db() as conn:
        conn.execute("UPDATE requirement_commands SET result=?,due=? WHERE id=?",
                     (json.dumps(failed), jobs.TERMINAL_DUE, task["id"]))
    assert jobs.enqueue("owner", command)["status"] == "description_changed"
    failed["agiletc_url"] = "https://example.test/cases/3742"
    with db() as conn:
        conn.execute("UPDATE requirement_commands SET result=? WHERE id=?", (json.dumps(failed), task["id"]))
    assert jobs.enqueue("owner", command, resume_unsynced_description=True)["status"] == "description_changed"
    failed.pop("agiletc_url")
    with db() as conn:
        conn.execute("UPDATE requirement_commands SET result=? WHERE id=?", (json.dumps(failed), task["id"]))
    resumed = jobs.enqueue("owner", command, resume_unsynced_description=True)
    assert resumed["id"] == task["id"] and resumed["status"] == "queued"
    assert "design" not in resumed
    assert jobs.enqueue("owner", command, resume_unsynced_description=True) == resumed


def test_workbench_parks_then_confirms_prd_only_then_adds_figma(workflow, monkeypatch):
    workflow.cfg.update(mode="development_design", figma_files=[])
    workflow.story["current_nodes"] = [{"id": "design"}]
    workflow.story["workflow_infos"] = {"workflow_nodes": [
        {"id": "review", "name": "测试用例评审", "owners": ["qa-feishu"]},
    ]}
    prd, frame = workflow.story["fields"]
    workflow.story["fields"] = [prd, {"field_key": "planning_version", "field_value": [52]}]
    workflow.row["intent"] = "design_cases"
    logged = []

    def generate(cfg, event, link):
        logged.append((cfg.get("material_scope"), link))
        return {"status": "design_completed", "source_id": "source", "design_id": "design"}

    monkeypatch.setattr(feishu_development_design, "create_design", generate)
    monkeypatch.setattr(feishu_development_design, "store_source", lambda *a: "new-source")
    waiting = workflow.run()
    assert waiting["status"] == "awaiting_design_confirmation"
    assert waiting["planning_version_ids"] == ["52"]
    assert not logged and not workflow.calls

    workflow.row["result"] = json.dumps({**waiting, "prd_only_revision": waiting["confirmation_revision"]})
    synced = workflow.run()
    assert synced["status"] == "prd_only_design_synced"
    assert logged == [("prd_only", None)]
    assert workflow.calls == ["case_link_verified"]

    workflow.row["result"] = json.dumps({**json.loads(workflow.row["result"]), **synced})
    assert workflow.run()["status"] == "prd_only_design_synced"
    assert len(logged) == 1 and len(workflow.calls) == 1

    workflow.story["fields"][1]["field_value"] = [53]
    assert workflow.run()["status"] == "awaiting_design_confirmation"
    assert len(logged) == 1

    workflow.story["fields"].append(frame)
    assert workflow.run()["status"] == "completed"
    assert logged[-1] == (None, [frame["field_value"]])
    assert workflow.calls[-2:] == ["design_verified", "review_verified"]


def test_pinned_qa_continues_without_new_prd_or_figma_discovery(workflow, monkeypatch):
    workflow.phases["ios"] = "smoke_pending"
    first = workflow.run()
    assert first["status"] == "smoke_pending"
    workflow.row["result"] = json.dumps(first)
    source = {
        "requirement_ref": {"source": "feishu-project:project", "app_id": "app", "requirement_id": "7",
                            "revision": "requirements-v1"},
        "title": "示例需求", "clauses": [{"text": "检查示例"}],
    }
    monkeypatch.setattr(jobs.designs, "completed_design", lambda *a: (source, {"result": workflow.draft}))
    monkeypatch.setattr(jobs.design_materials, "document", lambda *a: pytest.fail("must use frozen PRD"))
    monkeypatch.setattr(jobs.design_materials, "document_material", lambda *a: pytest.fail("must use frozen PRD"))
    monkeypatch.setattr(jobs.design_materials, "discover_figma", lambda *a: pytest.fail("must use frozen Figma"))
    workflow.phases["ios"] = "smoke_passed"
    assert workflow.run()["status"] == "completed"
    assert workflow.calls.count("case_link_verified") == 1


def test_design_never_syncs_if_document_changes_during_generation(workflow, monkeypatch):
    workflow.story["current_nodes"] = [{"id": "design"}]
    workflow.cfg["mode"] = "development_design"
    workflow.row["intent"] = "design_cases"
    current_doc = ["原业务规则"]
    monkeypatch.setattr(feishu_wiki_acceptance, "read_wiki_material",
                        lambda _: feishu_wiki_acceptance.DocumentMaterial(list(current_doc)))

    def generate(*a):
        current_doc[0] = "新业务规则"
        return {"status": "design_completed", "source_id": "source", "design_id": "design"}

    monkeypatch.setattr(feishu_development_design, "create_design", generate)
    assert workflow.run()["status"] == "design_inputs_changed"
    assert not workflow.calls


def test_version_design_node_verifies_identity_and_active_stage():
    from task_server.services.requirement_version_case_design import design_node

    node = {'name':'测试用例设计','id':'state_49','owners':['tester']}
    story = {'current_nodes':[{'name':'版本交付','id':'state_21'}],
             'workflow_infos':{'workflow_nodes':[node]}}
    assert design_node(story, 'tester') == (node, False)
    assert design_node(story, 'another-user') == (None, False)
    story['current_nodes'] = [node]
    assert design_node(story, 'tester') == (node, True)
    story['workflow_infos']['workflow_nodes'].append({**node, 'id':'state_76'})
    assert design_node(story, 'tester') == (None, False)


def test_version_card_start_binds_exact_owned_story_before_enqueue(monkeypatch):
    from task_server.services import requirement_command_jobs as jobs, requirement_version_case_design as workflow

    node = {'name':'测试用例设计','id':'state_49','owners':['tester']}
    item = {'id':7170091271,'name':'展示优化、新增去炫耀','simple_name':'example',
            'fields':[{'field_key':'planning_version','field_value':[7179546040]}],
            'workflow_infos':{'workflow_nodes':[node]}, 'current_nodes':[node]}
    config = {'mode':'development_design','work_item_type_key':'story','app_id':'com.kfb.model','project_key':'p'}
    monkeypatch.setattr(workflow.project,'project_headers',lambda: {'X-USER-KEY':'tester'})
    monkeypatch.setattr(jobs,'_story',lambda cfg, story, fields, headers: item)
    monkeypatch.setattr(jobs,'enqueue',lambda owner, result, **opts: {**result, **opts})
    link = 'https://project.feishu.cn/example/story/detail/7170091271'
    assert workflow.start('user',[config],link,'7179546040')['selection'] == {
        'planning_version_id':'7179546040','version_case_design':True}
    assert workflow.start('user',[config],link,'7179546040',full_lifecycle=True)['status'] == 'case_review_node_unverified'
    item['workflow_infos']['workflow_nodes'].append({'name':'测试用例评审','id':'state_50','owners':['tester']})
    assert workflow.start('user',[config],link,'7179546040',full_lifecycle=True)['full_lifecycle'] is True
    assert workflow.start('user',[config],link,'7179546041')['status'] == 'version_design_scope_changed'


def test_full_lifecycle_keeps_the_original_design_and_report_on_one_command(monkeypatch):
    row = {'id':'origin', 'owner':'owner', 'story':'7', 'intent':'design_cases'}
    cfg = {'mode':'qa_build_smoke', 'username':'qa', 'app_id':'app'}
    prior = {'selection':{'planning_version_id':'52', 'version_case_design':True},
             'design':{'source_id':'snapshot', 'design_id':'reviewed'}, 'agiletc_url':'case',
             'review_node':'completed', 'material_revision':'prd', 'prd_review_revision':'approval'}
    calls = []

    def run(scoped, rules, policy):
        assert (scoped['id'], scoped['intent']) == ('origin', 'run_tests')
        seed = json.loads(scoped['result'])
        assert seed['design'] == prior['design'] and seed['lifecycle_version'] == '52'
        calls.append('execution')
        return dict(status='completed', planning_version_ids=['52'], builds=[{'platform':'android'}],
                    smoke=[{'status':'smoke_passed'}], remaining=[{'status':'completed'}])

    def report(scoped, config, actor, policy, *, execution_receipt):
        assert scoped['id'] == 'origin'
        assert json.loads(scoped['result'])['selection'] == {'planning_version_id':'52', 'finish_qa':True}
        assert execution_receipt['planning_version_ids'] == ['52'] and execution_receipt['app_id'] == 'app'
        calls.append('report')
        return dict(status='qa_completed', feishu_report_submitted=True)

    monkeypatch.setattr(jobs,'advance',run)
    monkeypatch.setattr(jobs,'_advance_qa_report',report)
    monkeypatch.setattr(jobs,'actor_from_trusted_username',lambda _: {'user_id':'owner'})
    monkeypatch.setattr(jobs,'actor_context',lambda _: nullcontext())
    monkeypatch.setattr(jobs.designs,'authorized',lambda *_: True)
    first = jobs._advance_lifecycle(row,[cfg],{},prior)
    assert first['status'] == 'lifecycle_pending' and first['smoke'] == [{'status':'smoke_passed'}]
    final = jobs._advance_lifecycle(row,[cfg],{},{**prior, **first})
    assert final['status'] == 'qa_completed' and final['feishu_report_submitted']
    assert calls == ['execution', 'report']


def test_version_default_cannot_override_an_explicit_binding_or_cross_apps():
    from task_server.services.requirement_version_case_design import version_case_policy

    existing = {'agiletc': {'case_id': 51}, 'case_link_fields': ['existing']}
    policies = {'123': existing, '_version_case_sync': {'52': {
        'app_id': 'home', 'case_link_fields': ['all_cases'],
        'agiletc': {'product_line_id': 1, 'biz_id': 'home', 'username': 'qa', 'version_label': 'V2.0.8'},
    }}}
    assert version_case_policy(policies, 'home', '123', '52') == existing
    assert version_case_policy(policies, 'shared', '124', '52') == {}
    assert version_case_policy(policies, 'home', '124', '53') == {}
    assert version_case_policy(policies, 'home', '124', '52')['agiletc']['create_for_version'] == '52'


@pytest.mark.parametrize('has_figma, expected_calls', [
    (True, ['create', 'sync', 'finish']), (False, []),
])
def test_version_card_only_creates_and_finishes_with_verified_design(monkeypatch, has_figma, expected_calls):
    from task_server.services import requirement_version_case_design as flow

    calls = []
    node = {'id': 'design', 'name': flow.DESIGN_NODE, 'owners': ['tester']}
    item = {'id': 123, 'name': '示例', 'simple_name': 'project', 'fields': [
        {'field_key': 'planning_version', 'field_value': ['52']},
    ], 'workflow_infos': {'workflow_nodes': [node]}, 'current_nodes': [node]}
    row = {'owner': 'qa', 'story': '123', 'result': json.dumps({
        'selection': {'planning_version_id': '52'}, 'prd_only_revision': 'revision',
    })}
    cfg = {'project_key': 'project', 'acceptance_field': 'wiki'}
    policy = {'case_link_fields': ['all_cases'], 'agiletc': {
        'create_for_version': '52', 'product_line_id': 1, 'biz_id': 'home',
        'username': 'qa', 'version_label': 'V2.0.8',
    }}
    url = 'http://qa-agiletc.gongfudou.com/caseManager/1/51/undefined/0'
    monkeypatch.setattr(flow.project, 'project_headers', lambda: {'X-USER-KEY': 'tester'})
    monkeypatch.setattr(jobs, '_story', lambda *args: item)
    from task_server.services.feishu_wiki_acceptance import DocumentImage, DocumentMaterial
    image = DocumentImage('规则图', b'protected image')
    monkeypatch.setattr(flow.materials, 'document_material', lambda *args: DocumentMaterial(['一条验收条件'], (image,)))
    monkeypatch.setattr(flow.materials, 'approval_revision', lambda *args, **kwargs: 'revision')
    monkeypatch.setattr(flow.materials, 'current_inputs_match', lambda *args, **kwargs: True)
    monkeypatch.setattr(flow.materials, 'discover_figma', lambda *args, **kwargs: flow.materials.FigmaDesign(
        ['https://www.figma.com/design/Mobile/name?node-id=1-2'] if has_figma else []))
    monkeypatch.setattr(flow, '_item', lambda *args, **kwargs: (
        {'acceptance_criteria': ['一条验收条件'], 'revision': 'r1'}, None))
    monkeypatch.setattr(flow.requirement_intake, '_event', lambda value: value)
    def create_design(source_cfg, *args):
        assert source_cfg['prd_images'] == (image,)
        return {'status': 'design_completed', 'source_id': 'source', 'design_id': 'design'}

    monkeypatch.setattr(flow.generation, 'create_design', create_design)
    snapshot = dict(figma_refs=[dict(file_key='Mobile',node_id='1:2',version='v1')] if has_figma else [],
                    prototypes=[dict(id='V1',sha256='a'*64)] if has_figma else [])
    monkeypatch.setattr(flow.materials.knowledge_service, 'figma_api_json', lambda *_:
                        dict(version='v1',document=dict(id='1:2',type='FRAME')))
    monkeypatch.setattr(flow.requirement_design, 'completed_design', lambda *args: (
        snapshot, {'result': {'cases': [{'id': 'c1', 'source_refs': ['P1']}]}}))
    monkeypatch.setattr(flow.requirement_coverage, 'review_gaps', lambda *args: [])

    def create(target, requirement_url, title):
        assert requirement_url == 'https://project.feishu.cn/project/story/detail/123'
        assert title == '示例'
        calls.append('create')
        return 51

    def sync(cfg, story, rule, fields, headers, design, fetch):
        assert rule['agiletc']['case_id'] == 51 and design['result']['cases'] == [{'id': 'c1'}]
        calls.append('sync')
        item['fields'].append({'field_key': 'all_cases', 'field_value': url})
        return url

    def finish(cfg, story, name, identifier, fetch, headers):
        assert identifier == 'design'
        fetch()
        calls.append('finish')
        return 'completed'

    monkeypatch.setattr(flow, 'resolve_case_set', create)
    monkeypatch.setattr(jobs, '_sync_and_writeback', sync)
    monkeypatch.setattr(jobs, '_finish_node', finish)
    if not has_figma:
        pending = {**row, 'result': json.dumps({'selection': {'planning_version_id': '52'}})}
        monkeypatch.setattr(flow.materials, 'confirmation', lambda *args: {
            'status': 'awaiting_design_confirmation', 'confirmation_revision': 'plain-text-revision',
        })
        assert flow.advance(pending, cfg, policy)['confirmation_revision'] == 'revision'
        assert not calls
    result = flow.advance(row, cfg, policy)
    assert calls == expected_calls
    assert result['case_count'] == 1
    assert result['status'] == ('completed' if has_figma else 'prd_only_design_ready')
    if has_figma:
        return

    revision = result['prd_sync_confirmation_revision']
    saved_receipt = json.loads(row['result'])
    row['result'] = json.dumps({**saved_receipt, 'prd_sync_approved_revision': revision})
    item['current_nodes'] = [{'id': 'delivery'}]
    assert flow.advance(row, cfg, policy)['status'] == 'prd_sync_waiting_node'
    assert not calls
    item['current_nodes'] = [node]

    monkeypatch.setattr(flow.requirement_coverage, 'review_gaps', lambda *args: [{'code': 'scope_uncovered'}])
    assert flow.advance(row, cfg, policy)['status'] == 'prd_design_coverage_pending'
    assert not calls
    monkeypatch.setattr(flow.requirement_coverage, 'review_gaps', lambda *args: [])

    item['fields'].append({'field_key': 'design', 'field_value': 'changed-design-link'})
    cfg['figma_field'] = 'design'
    changed = flow.advance(row, cfg, policy)
    assert changed['status'] == 'prd_only_design_ready'
    assert changed['prd_sync_confirmation_revision'] != revision
    assert not calls

    row['result'] = json.dumps({**saved_receipt, 'prd_sync_approved_revision': changed['prd_sync_confirmation_revision']})
    done = flow.advance(row, cfg, policy)
    assert done['status'] == 'completed' and done['agiletc_url'] == url
    assert calls == ['create', 'sync', 'finish']


def test_confirming_prd_sync_is_scoped_to_the_owned_draft_revision(monkeypatch, tmp_path):
    import sqlite3
    from contextlib import contextmanager, closing

    @contextmanager
    def db():
        with closing(sqlite3.connect(tmp_path/'commands.db')) as connection, connection:
            connection.row_factory = sqlite3.Row
            yield connection

    monkeypatch.setattr(jobs.designs, '_db', db)
    nonce = '2' * 64
    receipt = {'status': 'prd_only_design_ready', 'selection': {'version_case_design': True},
               'updated_at': 100, 'prd_sync_confirmation_revision': nonce}
    with db() as conn:
        jobs._schema(conn)
        conn.execute('INSERT INTO requirement_commands VALUES (?,?,?,?,?,?,?)',
                     ('id', 'owner', '["p","app"]', '7', 'design_cases', json.dumps(receipt), 400))
    with pytest.raises(jobs.designs.Missing):
        jobs.confirm_prd_sync('someone-else', 'id', nonce)
    with pytest.raises(ValueError):
        jobs.confirm_prd_sync('owner', 'id', '3'*64)
    saved = jobs.confirm_prd_sync('owner', 'id', nonce)
    assert saved['prd_sync_approved_revision'] == nonce and saved['status'] == 'prd_only_sync_queued'
    assert jobs.confirm_prd_sync('owner', 'id', nonce) == saved
    with db() as conn:
        assert conn.execute('SELECT due FROM requirement_commands').fetchone()[0] == 0



def test_version_review_waits_for_matching_persisted_cases(monkeypatch):
    from task_server.services import requirement_version_case_design as flow
    from task_server.services.feishu_wiki_acceptance import DocumentMaterial

    node = {'id': 'review', 'name': '测试用例评审'}
    row = {'owner': 'qa', 'story': '123'}
    url = 'http://qa-agiletc.gongfudou.com/caseManager/1/51/undefined/0'
    item = {'id': 123, 'simple_name': 'project', 'fields': [
        {'field_key': 'all_cases', 'field_value': url},
    ], 'workflow_infos': {'workflow_nodes': [node]}}
    design = {'cases': [{'id': 'c1', 'source_refs': ['P1']}], 'coverage': {'requirements': [{}]}}
    receipt = {'design_node': 'completed', 'agiletc_url': url, 'prd_review_revision': 'revision',
               'design': {'source_id': 'source', 'design_id': 'design'}}
    policy = {'case_link_fields': ['all_cases'], 'agiletc': {'case_id': 51}}
    monkeypatch.setattr(flow.materials, 'document_material', lambda *args: DocumentMaterial(['条件']))
    monkeypatch.setattr(flow.materials, 'approval_revision', lambda *args, **kwargs: 'revision')
    monkeypatch.setattr(flow.requirement_design, 'completed_design', lambda *args: ({}, {'result': design}))
    monkeypatch.setattr(flow.requirement_coverage, 'review_gaps', lambda *args: [])
    calls = []

    def advance_review(cfg, story, verified, headers, *, expected_id):
        assert expected_id == 'review'
        assert verified() == item
        calls.append(story)
        return {'status': 'completed', 'review_node': 'completed'}

    monkeypatch.setattr(jobs, '_finish_review_node', advance_review)
    valid = False

    def verify(rule, requirement, story, cases):
        assert rule['case_id'] == 51 and requirement.endswith('/123')
        assert cases == [{'id': 'c1'}]
        return valid

    monkeypatch.setattr(flow.agiletc, 'verify_review_cases', verify)
    blocked = flow._review_synced_design(row, {}, policy, receipt, lambda: item, {})
    assert blocked['status'] == 'case_review_blocked' and not calls

    valid = True
    stale = dict(receipt, reason=blocked['reason'])
    done = flow._review_synced_design(row, {}, policy, stale, lambda: item, {})
    assert done['review_node'] == 'completed' and calls == ['123']
    assert 'reason' not in done


def test_completed_version_can_queue_material_refresh_without_reopening_original(monkeypatch, tmp_path):
    from contextlib import contextmanager
    from contextlib import closing
    import sqlite3

    @contextmanager
    def db():
        with closing(sqlite3.connect(tmp_path/'refresh.db')) as conn, conn:
            conn.row_factory = sqlite3.Row
            yield conn

    monkeypatch.setattr(jobs.designs, '_db', db)
    official = {'status': 'completed', 'design_node': 'completed', 'agiletc_url': 'original',
                'design': {'source_id': 'original', 'design_id': 'old-preview'}}
    with db() as conn:
        jobs._schema(conn)
        conn.execute('INSERT INTO requirement_commands VALUES (?,?,?,?,?,?,?)',
                     ('task', 'qa', '[]', '31', 'design_cases', json.dumps(official), jobs.TERMINAL_DUE))
    with pytest.raises(jobs.designs.Missing):
        jobs.queue_material_refresh('someone-else', 'task')
    first = jobs.queue_material_refresh('qa', 'task')
    assert first['material_refresh']['status'] == 'queued'
    assert all(first[key] == value for key, value in official.items())
    assert jobs.queue_material_refresh('qa', 'task')['material_refresh'] == first['material_refresh']


def test_refresh_reads_live_prd_and_figma_for_completed_story_without_writeback(monkeypatch):
    from task_server.services import requirement_version_case_design as flow
    from task_server.services.feishu_wiki_acceptance import DocumentMaterial

    item = {'name': '新分享入口', 'id': 31, 'fields': [
        {'field_key': 'wiki', 'field_value': 'https://tenant.feishu.cn/wiki/latest'},
        {'field_key': 'figma', 'field_value': 'https://www.figma.com/design/Approved/x?node-id=4-1'},
        {'field_key': 'planning_version', 'field_value': [71]},
    ], 'workflow_infos': {'workflow_nodes': [
        {'id': 'design', 'name': '测试用例设计', 'owners': ['user'], 'actual_finish_time': 'completed'},
    ]}}
    row = {'story':'31','owner':'qa','result':json.dumps({'status':'completed',
        'selection':{'planning_version_id':'71'}, 'design': {'source_id':'historic'}})}
    latest = ['去分享。', '保存图片后检查相册']
    frame = 'https://www.figma.com/design/Approved/x?node-id=4-1'
    monkeypatch.setattr(flow.project, 'project_headers', lambda: {'X-USER-KEY':'user'})
    monkeypatch.setattr(jobs, '_story', lambda *args: item)
    monkeypatch.setattr(jobs, '_sync_and_writeback', lambda *args: pytest.fail('draft may not write back'))
    monkeypatch.setattr(jobs, '_finish_node', lambda *args: pytest.fail('draft may not finish a node'))
    monkeypatch.setattr(flow.materials, 'document_material', lambda *args: DocumentMaterial(latest))
    def pick(cfg, item, prd, policy, **opts):
        assert prd == latest and opts['include_prd_links']
        return flow.materials.FigmaDesign([frame], 'feishu')
    monkeypatch.setattr(flow.materials, 'discover_figma', pick)
    monkeypatch.setattr(flow.requirement_intake, '_event', lambda event: event)
    def generate(cfg, event, links, refresh_id):
        assert event['acceptance_criteria'] == latest and links == [frame] and refresh_id == 'fresh-request'
        return {'status':'design_completed','source_id':'fresh-material','design_id':'fresh-run'}
    monkeypatch.setattr(flow.generation, 'create_refresh_design', generate)
    monkeypatch.setattr(flow.requirement_design, 'completed_design', lambda *args: ({}, {'result':{'cases':[{'id':'C1'}]}}))
    monkeypatch.setattr(flow.requirement_coverage, 'review_gaps', lambda *args: [])
    cfg = {'project_key':'p','app_id':'app','figma_field':'figma','mode':'development_design'}
    result = flow.refresh_materials(row,cfg,{},'fresh-request')
    assert result['status'] == 'draft_ready' and result['review_node'] == 'not_configured'
    assert result['design']['source_id'] == 'fresh-material' and result['case_count'] == 1


@pytest.mark.parametrize('problem',['same_batch','other_platform','duplicate','smoke_phase'])
def test_regression_never_reuses_smoke_or_crosses_platform(workflow, monkeypatch, problem):
    def respond(cfg, event, link, build, *, current_source, hold_remaining):
        p = build['platform']
        result = dict(status='smoke_passed' if hold_remaining else 'submitted',
                      build_context={'phase':'smoke' if hold_remaining else 'remaining'},
                      batches=[dict(platform=p, ui_batch_id=p + ('-smoke' if hold_remaining else '-reg'))])
        if not hold_remaining and p=='ios':
            if problem=='same_batch':
                result['batches'][0]['ui_batch_id']='ios-smoke'
            if problem=='other_platform':
                result['batches'][0]['platform']='android'
            if problem=='duplicate':
                result['batches'][0]['ui_batch_id']='android-reg'
            if problem=='smoke_phase':
                result['build_context']['phase']='smoke'
        return result
    monkeypatch.setattr(feishu_build_plan,'submit_build',respond)
    assert workflow.run()['status']=='regression_unverified'


@pytest.mark.parametrize("stage", ["smoke", "reg"])
@pytest.mark.parametrize("problem", [
    "owner", "app", "batch", "platform", "build", "package", "version_code", "environment",
    "no_job", "preflight", "unfinished", "unsettled", "archive_failed", "archive_pending",
])
def test_phase_requires_verified_business_and_archive(workflow, monkeypatch, stage, problem):
    def read(actor, identifier):
        batch = _batch(identifier)
        if identifier == "ios-" + stage:
            attempt = batch["case_attempts"][0]
            build = batch["selection"]["expected_build"]
            if problem in {"owner", "app", "batch"}:
                batch[{"owner": "owner_user_id", "app": "app_id", "batch": "ui_batch_id"}[problem]] = "other"
            elif problem == "platform":
                attempt["platform"] = "android"
            elif problem in {"build", "package", "version_code", "environment"}:
                build["build_id" if problem == "build" else problem] = "other"
            elif problem == "no_job":
                attempt.pop("job_id")
            elif problem == "preflight":
                attempt["result"] = {"business_executed": False}
            elif problem == "unfinished":
                batch.pop("finished_ns")
            elif problem == "unsettled":
                batch["execution_settled"] = False
            elif problem.startswith("archive_"):
                batch["report_status"] = problem.split("_")[1]
        return batch

    monkeypatch.setattr(ui_execution_service, "get_ui_batch", read)
    outcome = workflow.run()
    pending = problem in {"unsettled", "archive_pending"}
    if stage == "smoke":
        assert outcome["status"] == ("smoke_pending" if pending else "smoke_blocked")
        assert "node_verified" not in workflow.calls and ("android", False) not in workflow.calls
    else:
        assert outcome["status"] == ("remaining_pending" if pending else "regression_unverified")


@pytest.mark.parametrize("problem", ["wrong_package", "missing_code", "mixed_versions", "duplicate"])
def test_unbound_builds_never_submit(workflow, monkeypatch, problem):
    builds = [_build(p) for p in ("android", "ios")]
    if problem == "wrong_package":
        builds[0]["package"] = builds[1]["package"]
    if problem == "missing_code":
        builds[0]["version_code"] = ""
    if problem == "mixed_versions":
        builds[0]["version_name"] = "2.0.7"
    if problem == "duplicate":
        builds.append(builds[0])
    monkeypatch.setattr(feishu_build_plan, "current_builds", lambda *a: builds)
    assert workflow.run()["status"] == "qa_build_scope_mismatch"
    assert workflow.calls == ["case_link_verified"]


def test_mismatched_submission_context_cannot_finish_smoke(workflow, monkeypatch):
    submit = feishu_build_plan.submit_build

    def crossed(*args, **kwargs):
        return dict(submit(*args, **kwargs), build_context={"build_id": "unrelated"})

    monkeypatch.setattr(feishu_build_plan, "submit_build", crossed)
    assert workflow.run()["status"] == "smoke_blocked"
    assert "node_verified" not in workflow.calls


@pytest.mark.parametrize("problem", ["none", "stale_smoke", "unexecuted", "failed"])
def test_defect_close_only_after_two_current_verified_phases(workflow, monkeypatch, problem):
    from task_server.services import requirement_defect_retest

    workflow.row.update(intent="regress_build", result=json.dumps({
        "selection": {"sequence": 524, "platform": "android", "issue": 123}}))
    monkeypatch.setattr(feishu_build_plan, "specified_build", lambda *a: ("ready", _build("android"), 524))
    closed = []
    monkeypatch.setattr(requirement_defect_retest, "close_verified",
                        lambda *args: closed.append(args[7]) or {"status": "completed"})

    def read(actor, identifier):
        batch = _batch(identifier)
        if identifier == "android-smoke" and problem == "stale_smoke" and ("android", False) in workflow.calls:
            batch["report_status"] = "failed"
        if identifier == "android-reg" and problem == "unexecuted":
            batch["case_attempts"][0]["block_code"] = "fixture_preflight"
        if identifier == "android-reg" and problem == "failed":
            batch["status"] = batch["case_attempts"][0]["status"] = "failed"
        return batch

    monkeypatch.setattr(ui_execution_service, "get_ui_batch", read)
    result = workflow.run()
    assert "node_verified" not in workflow.calls
    if problem == "none":
        assert result["status"] == "completed"
        assert [[row["ui_batch_id"] for row in group] for group in closed] == [["android-smoke", "android-reg"]]
    else:
        assert not closed
        assert result["status"] == {"failed": "regression_failed", "stale_smoke": "smoke_blocked",
                                    "unexecuted": "regression_unverified"}[problem]


@pytest.mark.parametrize("inline", [False, True])
def test_report_selects_current_version_including_inline_execution(workflow, tmp_path, monkeypatch, inline):
    from task_server.services import my_test_versions, feishu_project_defects

    workflow.story["fields"].append(dict(field_key="planning_version", field_value=[52]))
    run = workflow.run()
    monkeypatch.setattr(jobs.designs, "_root", lambda: tmp_path)
    monkeypatch.setattr(my_test_versions, "_release_rows", lambda _: [])
    monkeypatch.setattr(feishu_project_defects, "batch_review", lambda _: {})
    with requirement_intake._db() as db:
        jobs._schema(db)
        current = dict(full_lifecycle=True, lifecycle_execution=run) if inline else run
        for key, intent, result in [
            ("current", "design_cases" if inline else "run_tests", dict(current, updated_at=10)),
            ("newer", "run_tests", dict(planning_version_ids=["53"], updated_at=20)),
        ]:
            db.execute("INSERT INTO requirement_commands VALUES (?,?,?,?,?,?,?)",
                       (key, "owner", json.dumps(["project", "app"]), "7", intent, json.dumps(result), jobs.TERMINAL_DUE))
    workflow.row.update(intent="qa_report")
    workflow.policy.update(planning_version_id="52", joint_api=dict(
        planning_version_id="52", applicable=False, reason="仅本地布局"))
    monkeypatch.setattr(jobs.project, "project_post", lambda *a, **kw: {"data":[]})
    report = workflow.run()["qa_report"]
    assert report["accepted"] is True
    assert [row["regression"]["id"] for row in report["platforms"]] == ["android-reg", "ios-reg"]


def test_regression_waits_for_both_platforms_before_final_outcome(workflow, monkeypatch):
    def read(actor, identifier):
        batch = _batch(identifier)
        if identifier == "android-reg":
            batch["status"] = batch["case_attempts"][0]["status"] = "failed"
        if identifier == "ios-reg":
            batch.update(execution_settled=False, status="running")
        return batch

    monkeypatch.setattr(ui_execution_service, "get_ui_batch", read)
    assert workflow.run()["status"] == "remaining_pending"


@pytest.mark.parametrize("selection", [{"sequence": 525}, {"id": "android-525"}])
def test_retest_checks_original_build_selection_before_dispatch(workflow, monkeypatch, selection):
    workflow.row.update(intent="regress_build", result=json.dumps({"selection": selection}))
    monkeypatch.setattr(feishu_build_plan, "specified_build", lambda *a: ("ready", _build("android"), 524))
    assert workflow.run()["status"] == "qa_build_scope_mismatch"
    assert workflow.calls == ["case_link_verified"]


def test_archive_worker_retries_same_command_before_advancing(workflow, tmp_path, monkeypatch):
    # A new run is version-bound. These two archive/material fixtures are UI-only.
    from task_server.services import requirement_api_joint
    workflow.story["fields"].append(dict(field_key="planning_version", field_value=[52]))
    workflow.policy["joint_api"] = dict(planning_version_id="52", applicable=False, reason="界面展示")
    workflow.policy["planning_version_id"] = "52"
    monkeypatch.setattr(jobs.project, "project_post", lambda *a, **kw: {"data":[]})
    monkeypatch.setattr(requirement_api_joint, "current_actor", lambda: dict(kind="user", username="qa", user_id="owner"))
    workflow.cfg["user_id"] = "owner"
    for name, payload in [
        ("MIDSCENE_FEISHU_REQUIREMENT_CONFIG", [workflow.cfg]),
        ("MIDSCENE_REQUIREMENT_COMMAND_POLICY", {"project": {"7": workflow.policy}}),
    ]:
        path = tmp_path / name
        path.write_text(json.dumps(payload))
        monkeypatch.setenv(name, str(path))
    monkeypatch.setattr(jobs.designs, "_root", lambda: tmp_path)
    monkeypatch.setattr(jobs, "_config", lambda cfg: None)
    source = dict(figma_refs=[dict(file_key='Mobile',node_id='1:2',version='v1')],
                  prototypes=[dict(id='V1',sha256='a'*64)],
                  requirement_ref=dict(source="feishu-project:project", app_id="app", requirement_id="7",
                                       revision="requirements-v1"), title="示例需求", clauses=[{"text": "检查示例"}])
    monkeypatch.setattr(jobs.designs, "completed_design", lambda *a: (source, {"result": workflow.draft}))
    archives = {"ios-smoke": "pending", "android-reg": "pending"}
    monkeypatch.setattr(ui_execution_service, "get_ui_batch", lambda actor, identifier:
                        dict(_batch(identifier), report_status=archives.get(identifier, "ready")))
    decision = dict(status="prepare_and_run", project="project", app_id="app", requirement_id=7,
                    intent="run_tests", title="示例需求")
    now = 1700000000
    monkeypatch.setattr(jobs.time, "time", lambda: now)
    task = jobs.enqueue("owner", decision)
    jobs.tick()
    assert jobs.read("owner", task["id"])["status"] == "smoke_pending"
    assert "node_verified" not in workflow.calls
    now += 61
    archives["ios-smoke"] = "ready"
    jobs.tick()
    assert jobs.read("owner", task["id"])["status"] == "remaining_pending"
    assert "node_verified" in workflow.calls
    now += 61
    archives["android-reg"] = "ready"
    jobs.tick()
    assert jobs.read("owner", task["id"])["status"] == "completed"
    assert workflow.calls.count("case_link_verified") == 1


def test_lifecycle_checks_newer_build_before_automatic_acceptance(workflow, tmp_path, monkeypatch):
    from task_server.services import my_test_versions, feishu_project_defects

    workflow.story["fields"].append(dict(field_key="planning_version", field_value=[52]))
    command = dict(workflow.run(), app_id="app", build_sequence="524")
    assert command["status"] == "completed"
    monkeypatch.setattr(jobs.designs, "_root", lambda: tmp_path)
    monkeypatch.setattr(feishu_project_defects, "batch_review", lambda _: {})
    newer = dict(requirement_id="7", proof=dict(project_key="project", planning_version_ids=["52"]),
                 platform="android", package="app.android", version="2.0.6", code="526", build="526",
                 message_id="android-526")
    monkeypatch.setattr(my_test_versions, "_release_rows",
                        lambda _: [(newer, "queued", None, None, False)])
    monkeypatch.setattr(jobs.qa_report, "publish", lambda *args: pytest.fail("must not close QA"))
    row = dict(workflow.row, id="a" * 64, result=json.dumps({"selection": {"planning_version_id": "52", "finish_qa": True}}))
    result = jobs._advance_qa_report(row, workflow.cfg, {"user_id": "owner"}, workflow.policy,
                                     execution_receipt=command)
    assert not result["qa_report"]["accepted"]
    assert result["qa_report"]["execution_source_conflict"]
    assert result["status"] == "qa_report_incomplete"


@pytest.mark.parametrize("invalid", [{"app_id": "elsewhere"}, {"planning_version_ids": ["51"]}, {"builds": []}])
def test_lifecycle_rejects_an_unbound_command_without_falling_back_to_history(workflow, monkeypatch, invalid):
    from task_server.services import my_test_versions

    workflow.story["fields"].append(dict(field_key="planning_version", field_value=[52]))
    receipt = dict(workflow.run(), app_id="app")
    receipt.update(invalid)
    monkeypatch.setattr(my_test_versions, "_release_rows", lambda _: pytest.fail("no historical fallback"))
    result = jobs._advance_qa_report(workflow.row, workflow.cfg, {"user_id": "owner"}, workflow.policy,
                                     execution_receipt=receipt)
    assert result == {"status": "qa_version_unverified"}


# Preserve the real inbox selection function before the workflow fixture stubs its I/O.
_read_inbox = feishu_build_plan.current_builds


@pytest.mark.parametrize(("historical", "conflict"), [(518, False), (535, True)])
def test_automatic_build_sequences_are_scoped_and_do_not_change_frozen_payload(workflow, monkeypatch, historical, conflict):
    from unittest.mock import Mock
    from task_server.services import my_test_versions as versions, requirement_version_execution as execution

    workflow.cfg["user_id"] = "owner"
    workflow.story["fields"].append(dict(field_key="planning_version", field_value=[52]))
    notices = [dict(_build("ios"), build_sequence=737), dict(_build("android"), build_sequence=524),
               dict(_build("android"), build_id="older", build_sequence=518)]
    db = Mock()
    db.execute.return_value = [dict(material=json.dumps(row)) for row in notices]
    monkeypatch.setattr(feishu_build_plan.requirement_design, "_db", lambda: nullcontext(db))
    monkeypatch.setattr(feishu_build_plan, "current_builds", lambda cfg, event, *args:
                        _read_inbox(cfg, dict(event, requirement_id="7"), *args))
    receipt = dict(workflow.run(), app_id="app")
    assert receipt["status"] == "completed"
    assert receipt["builds"] == [_build("ios"), _build("android")]
    earlier = dict(requirement_id="7", proof=dict(project_key="project", planning_version_ids=["52"]),
                   platform="android", package="app.android", version="2.0.6", code=str(historical),
                   build=str(historical), message_id="android-" + str(historical))
    report = jobs.qa_report.summarize(workflow.cfg, "owner", "7", "52", ["android", "ios"],
                                      [(earlier, "blocked", None, None, False)], receipt, _batch)
    assert report["execution_source_conflict"] is conflict
    assert report["accepted"] is not conflict
    expected = {"android": 524, "ios": 737}
    assert {row["platform"]: row["build"] for row in report["platforms"]} == expected
    packages = {"app": workflow.cfg["qa_packages"]}
    runs = versions._runs({"user_id": "owner"}, [], "project", {"app"}, packages, "7", "52", {"run_tests": receipt})
    assert {row["platform"]: row["build"] for row in runs} == expected
    summary = execution.summarize("owner", "project", "52", "2.0.6", ["7"], packages, [],
                                  [("7", "app", receipt)], _batch)
    assert {p: cell["build"] for p, cell in summary["coverage"]["7"].items()} == expected
