import pytest
from test_review_report_evidence import batch, CFG, SCOPE, SMOKE, REGRESSION, NEW, run_command
from task_server.services import requirement_qa_report as qa, requirement_version_report as ver

@pytest.mark.parametrize('bound', [False, True])
def test_newer_build_cannot_be_superseded_by_late_rerun_of_old_package(bound):
    # Build 526 ran first and failed. An older 524 was replayed later and passed.
    # The issue is identical, but there is no verified evidence on 526.
    rows = {SMOKE: batch(SMOKE, 3), REGRESSION: batch(REGRESSION, 4), NEW: batch(NEW, 1)}
    rows[NEW]['status']=rows[NEW]['case_attempts'][0]['status']='failed'
    rows[NEW]['selection']['expected_build'].update(build_id='next',version_code='61')
    newer = dict(SCOPE,build='526',message_id='next',code='61')
    releases = [(SCOPE,'passed',SMOKE,REGRESSION,True), (newer,'failed',NEW,None,True)]
    report = qa.summarize(CFG,'owner','7','102',['android'],releases,run_command() if bound else {},rows.get)
    assert not report['accepted'], (report['platforms'][0]['build'],report['execution_source_conflict'])

def test_newer_queued_build_does_not_lose_to_older_row_when_command_is_missing():
    rows={SMOKE:batch(SMOKE,3), REGRESSION:batch(REGRESSION,4)}
    releases=[(SCOPE,'passed',SMOKE,REGRESSION,True),
              (dict(SCOPE,build='526',message_id='next',code='61'),'queued',None,None,False)]
    report=qa.summarize(CFG,'owner','7','102',['android'],releases,{},rows.get)
    assert not report['accepted'], (report['platforms'][0]['build'],report['execution_source_conflict'])

def test_no_unconditional_acceptance_with_missing_archive_or_open_issues():
    requirements=[dict(title='模型', acceptance=dict(stage='验收完成',testing_complete=True), cases=dict(status='missing',count=0))]
    defects=dict(status='ready',count=1,states={'已关闭':0})
    result=ver._conclusion(requirements,defects,requested='通过',execution=None)
    assert result['verdict']!='通过', result

import copy, json
from test_requirement_command_jobs import workflow
from task_server.services import my_test_versions, feishu_project_defects, requirement_command_jobs as jobs


def test_source_report_changes_between_link_and_confirmation(workflow,tmp_path,monkeypatch):
    workflow.story["fields"].append(dict(field_key="planning_version", field_value=[52]))
    command = dict(workflow.run(), app_id="app", build_sequence="524")
    assert command["status"] == "completed"
    monkeypatch.setattr(jobs.designs, "_root", lambda: tmp_path)
    monkeypatch.setattr(feishu_project_defects, "batch_review", lambda _: {})
    monkeypatch.setattr(my_test_versions, "_release_rows", lambda _: [])
    monkeypatch.setenv('MIDSCENE_QA_REPORT_BASE_URL', 'https://example.invalid')
    workflow.policy['qa_report'] = dict(node_id='qa',link_field='qa_link')
    # Pin this UI-only fixture to its original version before testing changes to the report.
    workflow.policy.update(planning_version_id='52', joint_api=dict(
        planning_version_id='52', applicable=False, reason='仅本地布局'))
    monkeypatch.setattr(jobs.project, 'project_post', lambda *a, **kw: {'data': []})
    initial = dict(selection={"planning_version_id": "52", "finish_qa": True})
    row = dict(workflow.row,id='a'*64,result=json.dumps(initial))
    calls=[]
    def publish(*args):
        calls.append(1)
        return dict(status='qa_completed',feishu_finished_at=9999)
    monkeypatch.setattr(jobs.qa_report,'publish',publish)
    def advance():
        return jobs._advance_qa_report(row,workflow.cfg,{"user_id":"owner"},workflow.policy,execution_receipt=command)
    first=advance()
    assert first['status']=='qa_report_publish_pending'
    # Older successful snapshot was linked when all stages passed. Another command now supplies a different run.
    original=copy.deepcopy(first)
    original['qa_report']['platforms'][0]['regression']['id']='android-reg-old'
    original['qa_report']['platforms'][0]['build']='520'
    row['result']=json.dumps(dict(initial,**original,feishu_report_submitted=True))
    result = advance()
    assert not calls, (result["status"],result['qa_report']['platforms'][0]['regression']['id'])

import hashlib
from test_review_design_materials import version
from task_server.services import requirement_version_case_design as flow


def test_same_figma_url_changed_frame_before_review(version, monkeypatch):
    run, prior, item, _, calls, _, _ = version
    review=item['workflow_infos']['workflow_nodes'][1]
    review['owners']=['other']
    prior.update(run())
    assert prior['status']=='case_review_owner_unverified' and prior['figma_frame_count']==3
    review['owners']=['tester']
    saved_run=flow.requirement_design.completed_design('owner','source','run')[1]
    saved={'figma_refs':[dict(file_key='Mobile',node_id='2:1',version='v1')],
           'prototypes':[dict(id='V1',sha256=hashlib.sha256(b'old-frame').hexdigest())]}
    monkeypatch.setattr(flow.requirement_design,'completed_design',lambda *_: (saved,saved_run))
    checked=[]
    def changed(cfg,url):
        checked.append('frame')
        return dict(file_key='Mobile',node_id='2:1',version='v2'),b'changed-frame'
    def current(*args,**kwargs):
        checked.append('metadata')
        return dict(version='v2',document=dict(id='2:1',name='changed',type='FRAME'))
    monkeypatch.setattr(flow.generation,'_prototype',changed)
    monkeypatch.setattr(flow.materials.knowledge_service,'figma_api_json',current)
    result=run()
    assert result.get('status')!='completed' and 'review' not in calls,(result['status'],checked,calls)
