"""Test the independent inboxes against persisted commands, with no Feishu or devices."""
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from task_server.services import feishu_build_plan as plan, mobile_smoke_node as smoke
from task_server.services import requirement_command_jobs as jobs, requirement_design as designs
from task_server.services import operation_attribution, ui_execution_service, mobile_defect_retest as defects

CFG = dict(project_key='p', app_id='app', user_id='owner', username='worker')
BUILD = dict(build_id='m1', platform='ios', version_name='2.0.8', version_code='51', package='app.ios',
             environment='qa', source_id='source')
EVENT = dict(source='feishu-project:p', requirement_id='7', revision='original', app_id='app')
SCOPE = dict(requirement_id='7', message_id='m1', platform='ios', version='2.0.8', code='51', package='app.ios',
             build='251', device='device', source_id='source', design_id='design',
             proof=dict(project_key='p', planning_version_ids=['200']))
ROW = dict(id='job', owner='owner', intent='run_tests', story='7', config_key=json.dumps(['p','app']),
           due=0, worker_lease=1000)


@pytest.fixture
def db(tmp_path,monkeypatch):
    monkeypatch.setattr(designs,'_root',lambda:tmp_path)
    def save(result=None,row=ROW):
        with designs._db() as store:
            jobs._schema(store)
            store.execute('INSERT OR REPLACE INTO requirement_commands VALUES (?,?,?,?,?,?,?)',
                          (row['id'],row['owner'],row['config_key'],row['story'],row['intent'],
                           json.dumps(result if result is not None else dict(status='joint_api_pending',joint_required=True,
                                     planning_version_ids=['200'],builds=[BUILD],joint_api=dict(status='api_executing'))),
                           row['worker_lease']))
    save()
    return save


@pytest.fixture
def phases(db,monkeypatch):
    actions=[]
    def submit(event,origin,build_plan):
        actions.append(build_plan[0][1]['cases'])
        return dict(status='submitted',batches=[dict(ui_batch_id='smoke-id')])
    monkeypatch.setattr(plan,'_frozen_plan',lambda *a,**k:dict(smoke={'cases':'smoke'},remaining='remaining'))
    monkeypatch.setattr(plan.intake,'submit',submit)
    monkeypatch.setattr(plan.intake,'read',lambda *a:None)
    monkeypatch.setattr(plan.intake.execution,'get_ui_batch',lambda *a:dict(status='passed'))
    monkeypatch.setattr(plan,'_smoke_gate',lambda *a:'continue')
    def run(cfg=CFG,event=EVENT,build=BUILD):
        return plan.submit_design(cfg,event,'source',build['platform'],build,{},origin='integration')
    return SimpleNamespace(run=run,actions=actions)


def test_legacy_timer_cannot_advance_after_smoke_even_for_different_owner(phases):
    assert phases.run(dict(CFG,user_id='other'))['status']=='joint_api_blocked'
    assert phases.actions==['smoke']


def test_existing_remaining_is_observed_without_another_submission(phases,monkeypatch):
    live=dict(status='submitted',batches=[dict(ui_batch_id='in-flight')],build_context=dict(phase='remaining'))
    monkeypatch.setattr(plan.intake,'read',lambda *a:live)
    assert phases.run()==live
    assert phases.actions==['smoke']


def test_existing_scope_does_not_hold_a_new_build_or_unrelated_workflow(phases):
    for key,value in [('build_id','new'),('platform','android'),('package','other'),('version_name','2.0.9'),
                      ('version_code','52')]:
        phases.run(build=dict(BUILD,**{key:value}))
    phases.run(cfg=dict(CFG,_joint_planning_version_id='201'))
    phases.run(event=dict(EVENT,requirement_id='8'))
    phases.run(cfg=dict(CFG,app_id='other'),event=dict(EVENT,app_id='other'))
    phases.run(cfg=dict(CFG,project_key='different'),event=dict(EVENT,source='feishu-project:different'))
    assert phases.actions==['smoke','remaining']*9


def test_unclaimed_legacy_and_unbound_commands_do_not_hold_phases(db,phases):
    for result in [dict(joint_required=True),dict(builds=[BUILD]),dict(joint_required=True,selection={'id':'m1'})]:
        db(result)
        phases.run()
    assert phases.actions==['smoke','remaining']*3


@pytest.mark.parametrize('intent',['design_cases','regress_build','run_tests'])
def test_nested_lifecycle_and_replay_hold_exact_build(db,phases,intent):
    state=dict(builds=[BUILD],planning_version_ids=['200'],status='joint_api_failed',joint_api={'status':'api_failed'})
    if intent=='design_cases':
        state=dict(full_lifecycle=True,lifecycle_execution=state)
    db(dict(state,joint_required=True),dict(ROW,intent=intent))
    assert phases.run()['status']=='joint_api_blocked'
    phases.run(build=dict(BUILD,build_id='m2'))
    assert phases.actions==['smoke','smoke','remaining']


def test_completed_joint_task_does_not_hold_later_reconciliation(db,phases):
    db(dict(joint_required=True,builds=[BUILD],status='completed',planning_version_ids=['200'],
            joint_api={'status':'api_passed','api_evidence_verified':True}))
    phases.run()
    assert phases.actions==['smoke','remaining']


def test_only_authorized_command_context_releases_its_own_claim(phases):
    from task_server.services import requirement_joint_guard as guard
    with guard.approved('not-my-id'):
        assert phases.run()['status']=='joint_api_blocked'
    with guard.approved('job'):
        assert phases.run(dict(CFG,user_id='other'))['status']=='joint_api_blocked'
        phases.run()
    assert phases.run()['status']=='joint_api_blocked'
    assert phases.actions==['smoke','smoke','smoke','remaining','smoke']


def test_reserved_before_first_dispatch_and_checks_active_lease(db,phases):
    from task_server.services import requirement_joint_guard as guard
    db(dict(joint_required=True,status='queued',title='keep this'))
    with pytest.raises(ValueError,match='joint_reservation_unverified'):
        guard.reserve(dict(ROW,worker_lease=0),CFG,'200',[BUILD])
    guard.reserve(ROW,CFG,'200',[dict(BUILD,url='must-not-escape')])
    guard.reserve(ROW,CFG,'200',[BUILD])
    with pytest.raises(ValueError,match='joint_reservation_unverified'):
        guard.reserve(ROW,CFG,'200',[dict(BUILD,build_id='other')])
    with designs._db() as store:
        stored=store.execute('select result,due from requirement_commands').fetchone()
        assert stored['due']==1000 and 'must-not-escape' not in stored['result']
        result=json.loads(stored['result'])
        assert result['status']=='queued' and result['title']=='keep this'
        assert result['_joint_reservation']=={'version_id':'200','builds':[BUILD]}
    assert phases.run()['status']=='joint_api_blocked'


def test_legacy_smoke_node_not_written_while_joint_held(db,monkeypatch):
    monkeypatch.setattr(operation_attribution,'actor_from_trusted_username',lambda _:dict(kind='user',user_id='owner'))
    monkeypatch.setattr(ui_execution_service,'get_ui_batch',lambda *a:dict(execution_settled=True,owner_user_id='owner',
        selection={'expected_build':BUILD},started_ns=1,finished_ns=2,case_attempts=[
            dict(platform='ios',device_id='device',status='passed',job_id='runner')]))
    monkeypatch.setattr(designs,'completed_design',lambda *a:(dict(requirement_ref=EVENT,clauses=[{'id':'1'}]),{}))
    monkeypatch.setattr(smoke.client,'project_headers',lambda:pytest.fail('unexpected Feishu write path'))
    conn=sqlite3.connect(':memory:')
    conn.execute('CREATE TABLE mobile_release_runs(owner, scope, smoke)')
    conn.execute('INSERT INTO mobile_release_runs VALUES (?,?,?)',('owner',json.dumps(SCOPE),'smoke'))
    rule=dict(story_id='7',smoke_node_id='n',builds={'ios':dict(version='2.0.8',build=251,device='device')})
    assert smoke.reconcile(conn,CFG,rule)=='joint_api_blocked'


def test_legacy_defect_retest_waits_only_for_same_linked_build(db,monkeypatch):
    conn=sqlite3.connect(':memory:')
    defects.schema(conn)
    project=Mock(return_value={'state':'closed'})
    monkeypatch.setattr(defects,'project_record',project)
    monkeypatch.setattr(defects.retest,'close_rule',lambda _:dict(closed_state='closed'))
    for mid in ['m1','different']:
        defects._advance(conn,{},CFG,dict(work_item_type_key='issue'),{},['7'],99,
                         (dict(SCOPE,message_id=mid),None,None),{})
    assert project.call_count==1


def test_legacy_smoke_guard_rechecks_before_writing_when_reservation_arrives_during_remote_read(db,monkeypatch):
    monkeypatch.setattr(operation_attribution,'actor_from_trusted_username',lambda _:dict(kind='user',user_id='owner'))
    monkeypatch.setattr(ui_execution_service,'get_ui_batch',lambda *a:dict(execution_settled=True,owner_user_id='owner',
        selection={'expected_build':BUILD},started_ns=1,finished_ns=2,case_attempts=[
            dict(platform='ios',device_id='device',status='passed',job_id='runner')]))
    monkeypatch.setattr(designs,'completed_design',lambda *a:(dict(requirement_ref=EVENT,clauses=[{'id':'1'}]),{}))
    db({'status':'queued','joint_required':True})
    monkeypatch.setattr(smoke.client,'project_headers',lambda:{})
    monkeypatch.setattr(smoke.client,'project_put_node',lambda *a,**kw:pytest.fail('late schedule write'))
    def post(path,*args,**kwargs):
        assert path.endswith('/query'), 'unexpected confirmation'
        db()
        story=dict(id=7,current_nodes=[dict(id='n')],workflow_infos=dict(workflow_nodes=[
            dict(id='n',name='测试冒烟',schedules=[dict(owners=['owner'])])]))
        return {'data':[story]}
    monkeypatch.setattr(smoke.client,'project_post',post)
    conn=sqlite3.connect(':memory:')
    conn.execute('CREATE TABLE mobile_release_runs(owner, scope, smoke)')
    conn.execute('INSERT INTO mobile_release_runs VALUES (?,?,?)',('owner',json.dumps(SCOPE),'smoke'))
    rule=dict(story_id='7',smoke_node_id='n',builds={'ios':dict(version='2.0.8',build=251,device='device')})
    assert smoke.reconcile(conn,CFG,rule)=='joint_api_blocked'


def test_database_failure_cannot_release_or_reserve(db,monkeypatch):
    from task_server.services import requirement_joint_guard as guard
    monkeypatch.setattr(designs,'_db',Mock(side_effect=sqlite3.OperationalError('busy')))
    assert guard.held(CFG,'7',BUILD)
    with pytest.raises(ValueError,match='joint_reservation_unverified'):
        guard.reserve(ROW,CFG,'200',[BUILD])


def test_preexisting_retest_is_preserved_until_original_joint_is_ready(db,monkeypatch):
    conn=sqlite3.connect(':memory:')
    defects.schema(conn)
    conn.execute('insert into mobile_defect_retests values (?,?,?,?,?,?,?)',
                 ('owner','p','issue',99,'m1','defect_retest_running','original'))
    monkeypatch.setattr(defects,'project_record',lambda *a:pytest.fail('should not sign off'))
    defects._advance(conn,{},CFG,dict(work_item_type_key='issue'),{},['7'],99,(SCOPE,None,None),{})
    assert conn.execute('select batch from mobile_defect_retests').fetchone()==('original',)


def test_approved_scope_does_not_leak_on_exception(db):
    from task_server.services import requirement_joint_guard as guard
    with pytest.raises(RuntimeError):
        with guard.approved('job'):
            assert not guard.held(CFG,'7',BUILD)
            raise RuntimeError()
    assert guard.held(CFG,'7',BUILD)
    assert not guard.release_held(CFG,'7',dict(SCOPE,proof=dict(project_key='p',planning_version_ids=['201'])))


def test_unrelated_issue_is_not_blocked_by_specified_build(db):
    from task_server.services import requirement_joint_guard as guard
    db(dict(joint_required=True,selection={'issue':95},status='joint_api_pending',builds=[BUILD],
            planning_version_ids=['200']),dict(ROW,intent='regress_build'))
    assert guard.release_held(CFG,'7',SCOPE,issue=95)
    assert not guard.release_held(CFG,'7',SCOPE,issue=96)
