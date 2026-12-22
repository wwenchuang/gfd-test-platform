import xml.etree.ElementTree as ET
from contextlib import closing
import json

import pytest

from task_server.services import h5_defect_retest as h5
from task_server.services import requirement_change_hook as hooks
import runner_h5_retest


PROJECT = 'project'
STORY = '7169156657'
ISSUE = 7194571420
FIX = dict(environment='qa', module='sculpting', revision='git-a123456', sequence=102,
           requirement_id=STORY, issue_ids=[ISSUE])
CFG = [dict(mode=mode, project_key=PROJECT, app_id='com.kfb.model') for mode in
       ('development_design', 'qa_build_smoke')]


def test_ci_gate_and_same_revision_dedup(tmp_path, monkeypatch):
    monkeypatch.setenv('MIDSCENE_QA_H5_RELEASE_TOKEN', 'test-h5-token')
    path = tmp_path/'h5.sqlite3'
    monkeypatch.setattr(h5, 'DATABASE', path)
    marker = tmp_path/'pending'
    message = dict(token='test-h5-token', project_key=PROJECT, h5_release=FIX)
    with pytest.raises(PermissionError):
        hooks.receive('/hooks/qa/build', dict(message, token='wrong'), CFG, marker)
    assert not path.exists()
    for _ in range(2):
        hooks.receive('/hooks/qa/build', message, CFG, marker)
    assert marker.exists()
    with closing(h5.connect()) as db:
        assert db.execute('SELECT COUNT(*) FROM h5_releases').fetchone() == (1,)
        assert h5.latest_release(db, PROJECT, STORY, 'sculpting', ISSUE, 'qa') == FIX
        assert h5.latest_release(db, PROJECT, STORY, 'sculpting', ISSUE + 1, 'qa') is None
    with pytest.raises(ValueError):
        hooks.receive('/hooks/qa/build', dict(message, h5_release=dict(FIX, issue_ids=[ISSUE+1])), CFG, marker)
    with pytest.raises(ValueError):
        hooks.receive('/hooks/qa/build', dict(message, h5_release=dict(FIX, environment='production')), CFG, marker)


def test_only_target_webview_version_can_certify_the_attempt():
    root = ET.fromstring('<node class="android.webkit.WebView"><node text="QA H5 qa sculpting git-a123456"/></node>')
    assert runner_h5_retest.verify_page(root, FIX) == {'environment':'qa','module':'sculpting','revision':'git-a123456'}
    wrong = ET.fromstring('<node><node text="QA H5 qa sculpting git-a123456"/></node>')
    with pytest.raises(ValueError):
        runner_h5_retest.verify_page(wrong, FIX)
    stale = ET.fromstring('<node type="XCUIElementTypeWebView"><node label="QA H5 qa sculpting git-old"/></node>')
    with pytest.raises(ValueError):
        runner_h5_retest.verify_page(stale, FIX)
    mixed = ET.fromstring('<node class="android.webkit.WebView"><node text="QA H5 qa sculpting git-a123456"/>'
                         '<node text="QA H5 qa sculpting git-old"/></node>')
    with pytest.raises(ValueError):
        runner_h5_retest.verify_page(mixed, FIX)


def test_runner_proof_binds_revision_job_and_assertion():
    proof = {'environment':'qa','module':'sculpting','revision':'git-a123456','job_id':'job','device_id':'pad'}
    attempt = dict(job_id='job', device_id='pad', status='passed', started_ns=1, finished_ns=2,
                   stop_confirmed=True, step_progress_known=True, steps=[dict(step_id='drag',status='passed')],
                   result={'stdout':'QA_H5_VERSION '+json.dumps(proof)})
    assert h5.proven(attempt,FIX,'drag')
    assert not h5.proven(attempt,FIX,'some-other-step')
    assert not h5.proven(dict(attempt,job_id='another-job'),FIX,'drag')
    assert not h5.proven(attempt,dict(FIX,revision='new-release'),'drag')


def test_hd_workbench_waits_for_both_receipts_and_closes_only_after_page_assertion(tmp_path, monkeypatch):
    monkeypatch.setattr(h5, 'DATABASE', tmp_path/'h5.sqlite3')
    cfg = dict(user_id='owner',project_key=PROJECT,app_id='com.kfb.model')
    target = dict(project_key=PROJECT,work_item_type_key='issue')
    policy = dict(h5_retest_module='sculpting',defect_close={'from_state':'RESOLVED','closed_state':'CLOSED','transition_id':1})
    monkeypatch.setattr(h5.retest,'read_issue',lambda *a,**k: {
        'work_item_status':{'state_key':'RESOLVED'},
        'fields':[{'field_alias':'_field_linked_story','field_value':STORY}]})
    monkeypatch.setattr(h5,'require_ui_actor',lambda *a,**k:None)
    calls = []
    monkeypatch.setattr(h5,'_submit',lambda *a: calls.append('submit') or 'batch')
    proof = {'environment':'qa','module':'sculpting','revision':'git-a123456','job_id':'job','device_id':'pad'}
    attempt = dict(platform='android',case_id='case',case_revision='source-rev',attempt_no=1,
                   job_id='job',device_id='pad',status='passed',started_ns=1,finished_ns=2,
                   stop_confirmed=True,step_progress_known=True,steps=[dict(step_id='drag',status='passed')],
                   result={'stdout':'QA_H5_VERSION '+json.dumps(proof)})
    batch = dict(execution_settled=False,status='passed',case_attempts=[attempt])
    monkeypatch.setattr(h5.execution,'get_ui_batch',lambda *a:batch)
    monkeypatch.setattr(h5.retest,'finish',lambda *a: calls.append('close') or {'status':'defect_closed'})

    with closing(h5.connect()) as db:
        def tick():
            h5.advance(db,{},cfg,target,STORY,ISSUE,policy,{})

        tick()
        assert h5.statuses('owner')[0]['status']=='h5_release_and_case_required'
        h5.record(PROJECT,FIX)
        tick()
        assert h5.statuses('owner')[0]['status']=='defect_retest_binding_missing'
        with db:
            db.execute('INSERT INTO h5_defect_sources VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                       ('owner',PROJECT,ISSUE,STORY,'sculpting',h5.HD_APP,'android','old','case','source-rev','drag'))
        tick()
        tick()
        assert calls==['submit']
        batch['execution_settled']=True
        tick()
        tick()
        assert calls==['submit','close']
        assert h5.statuses('owner')[0]['status']=='defect_closed'
