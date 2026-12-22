import sqlite3
import pytest
from task_server.services import mobile_notice_acceptance as acceptance


def test_same_message_keeps_one_plan_across_restart(tmp_path):
    path = tmp_path / 'notices.db'
    scope = {'requirement_id': '7082224050', 'source_id': 'source', 'design_id': 'design'}
    for _ in range(2):
        with sqlite3.connect(path) as db:
            acceptance.schema(db)
            acceptance.pin(db, 'om_example', scope)
    with sqlite3.connect(path) as db:
        assert db.execute('select count(*) from mobile_acceptance').fetchone()[0] == 1
        with pytest.raises(ValueError, match='scope_changed'):
            acceptance.pin(db, 'om_example', dict(scope, design_id='changed'))


def test_report_keeps_the_two_phases_separate():
    row = {'status':'submitted', 'batches':[{'ui_batch_id':'a','status':'passed'}],
           'build_context':{'phase':'remaining'}}
    assert acceptance.phase_result(row) == ('remaining','a','passed')
    row.update(status='smoke_blocked', build_context={'phase':'smoke'})
    assert acceptance.phase_result(row) == ('smoke','a','smoke_blocked')


def test_original_bug_is_updated_only_for_newer_verified_build(monkeypatch):
    from task_server.services import mobile_notice_retest as retest
    db=sqlite3.connect(':memory:')
    cfg=dict(user_id='qa',app_id='app',project_key='project')
    scope=dict(message_id='om_first',platform='android',build='522',version='2.0.5',requirement_id='12')
    target=dict(work_item_type_key='bug',project_key='project')
    attempt=dict(attempt_id='attempt',platform='android',case_id='preset',case_revision='1',
                 attempt_no=1,status='failed',device_id='phone',stop_confirmed=True)
    batch=dict(owner_user_id='qa',app_id='app',execution_settled=True,ui_batch_id='first',
               case_attempts=[attempt],selection={'expected_build':{'environment':'qa','build_id':'om_first'}})
    review=dict(attempts=[dict(attempt_id='attempt',issue_id=86,status='submitted')])
    retest.observe(db,cfg,scope,batch,review,target)
    calls=[]
    monkeypatch.setattr(retest.project,'project_headers',lambda:{})
    def send(path,data,headers):
        calls.append(path)
        return {'data':123}
    monkeypatch.setattr(retest.project,'project_post',send)
    attempt['status']='passed'
    retest.observe(db,cfg,scope,batch,None,target)
    assert not calls
    scope.update(build='523',message_id='om_fix')
    batch['ui_batch_id']='retest'
    batch['selection']['expected_build']['build_id']='om_fix'
    for _ in range(2):
        retest.observe(db,cfg,scope,batch,None,target)
    assert calls==['/open_api/project/work_item/bug/86/comment/create']


def test_lost_comment_response_is_reconciled(monkeypatch):
    from task_server.services import mobile_notice_retest as retest
    db=sqlite3.connect(':memory:')
    retest.schema(db)
    def lost(*args,**kwargs):
        raise retest.project.ProjectUnavailable('lost')
    monkeypatch.setattr(retest.project,'project_headers',lambda:{})
    monkeypatch.setattr(retest.project,'project_post',lost)
    with pytest.raises(retest.project.ProjectUnavailable):
        retest.write_once(db,'p','bug',86,'batch','QA result')
    monkeypatch.setattr(retest.project,'find_comment',lambda *args: 201)
    assert retest.write_once(db,'p','bug',86,'batch','QA result')==201
