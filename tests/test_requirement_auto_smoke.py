import json
from unittest.mock import Mock

import pytest

from task_server import requirement_design_http as http
from task_server.services import (
    feishu_requirement_sync as sync, requirement_agent_command as commands,
    requirement_auto_smoke as smoke, requirement_command_jobs as jobs,
    requirement_design as designs, requirement_intake as intake,
)

TITLE = 'NPS+问卷调研（APP、Pad）'
STORY = '7227905793'
VERSION = '7185490258'
CONFIG = dict(project_key='p', work_item_type_key='story', user_id='u', username='qa',
              app_id=smoke.PHONE, mode='qa_build_smoke', current_node_ids=['state_65'],
              title_contains='【APP】', search_group={})
ACTOR = dict(user_id='u', username='qa', kind='user')


@pytest.fixture
def workflow(tmp_path, monkeypatch):
    plan = dict(field_key='planning_version', field_value=[int(VERSION)])
    item = dict(id=int(STORY), name=TITLE, project_key='p', work_item_type_key='story',
                fields=[plan, dict(field_name='平台', field_value=[{'label':'iOS'}, {'label':'Android'}])],
                relation_fields_detail=[dict(field_key='planning_version', detail=[
                    dict(story_id=int(VERSION), project_key='p', work_item_type_key='version')])],
                workflow_infos=dict(workflow_nodes=[
                    dict(name='测试冒烟', id='state_65', owners=['tester'], actual_finish_time=42)]),
                current_nodes=[dict(name='qa测试环境验证', id='state_51', owners=['tester'])])
    def post(path, body, **kwargs):
        if '/version/query' in path:
            return dict(data=[dict(id=int(VERSION), name='智小白3D-v2.1.0', project_key='p')])
        return dict(data=[item])
    config = tmp_path/'config.json'
    config.write_text(json.dumps([CONFIG]))
    monkeypatch.setenv('MIDSCENE_FEISHU_REQUIREMENT_CONFIG', str(config))
    monkeypatch.delenv('MIDSCENE_REQUIREMENT_COMMAND_POLICY', raising=False)
    monkeypatch.setattr(designs, '_root', lambda: tmp_path)
    monkeypatch.setattr(smoke.project, 'project_post', post)
    monkeypatch.setattr(smoke.project, 'project_headers', lambda: {'X-USER-KEY':'tester'})
    monkeypatch.setattr(smoke.runner_service, 'list_runners', lambda: {})
    monkeypatch.setattr(smoke, 'require_ui_actor', lambda *a, **kw: None)
    monkeypatch.setattr(smoke.builds, 'submit_build', lambda *a, **kw: pytest.fail('unexpected launch'))
    monkeypatch.setattr(sync, '_config', lambda cfg: None)
    monkeypatch.setattr(http, '_actor', lambda handler: ('u', 'qa'))
    monkeypatch.setattr(http, 'current_actor', lambda: ACTOR)
    monkeypatch.setattr(jobs, 'actor_from_trusted_username', lambda name: ACTOR)
    monkeypatch.setattr(designs, 'authorized', lambda *a: True)
    inspect = commands.inspect_requirement
    monkeypatch.setattr(commands, 'inspect_requirement', lambda *a, **kw: inspect(
        *a, **kw, model=lambda *args: dict(intent='run_tests', requirement=TITLE)))
    routes = {}
    http.register_routes(lambda _: lambda f:f, lambda path:lambda f:routes.setdefault(path, f))
    def request(**kwargs):
        handler = Mock()
        handler._body.return_value = dict(command='帮我测一下 '+TITLE, **kwargs)
        routes[http.BASE+'/command'](handler, {})
        data, code = handler._json.call_args.args
        assert code == 200, data
        return data
    return item, request


def test_confirm_before_scheduling_and_never_complete_node(workflow):
    item, request = workflow
    first = request()
    assert first['status'] == 'confirm_smoke_replay', first
    assert first['auto_version'] == '2.1.0' and len(first['auto_targets']) == 4
    ticket = first['smoke_confirmation']
    assert request(confirm_smoke='wrong')['status'] == 'stage_changed'
    item['updated_at'] = 11
    assert request(confirm_smoke=ticket)['status'] == 'stage_changed'
    with designs._db() as db:
        assert db.execute('select count(*) from requirement_commands').fetchone()[0] == 0
    ticket = request()['smoke_confirmation']
    job = request(confirm_smoke=ticket)
    assert job['status'] == 'queued'
    assert request(confirm_smoke=ticket)['id'] == job['id']
    with designs._db() as db:
        db.execute('update requirement_commands set due=610')
        row, = db.execute('select * from requirement_commands').fetchall()
    jobs._tick_claimed(row, 10, [CONFIG], {})
    with designs._db() as db:
        result, due = db.execute('select result,due from requirement_commands').fetchone()
        assert json.loads(result)['status'] == 'auto_smoke_blocked', result
        assert due == jobs.TERMINAL_DUE


def test_existing_batch_after_preview_stops_submission(workflow):
    _, request = workflow
    ticket = request()['smoke_confirmation']
    with intake._db() as db:
        for phase, env, batch in [('remaining','qa','a'),('smoke','prod','b'),('smoke','qa','c')]:
            material = dict(revision=batch, source='feishu-project:p', requirement_id=STORY)
            db.execute('insert into requirement_intakes values(?,?,?,?,?,?)',
                       (batch,'u',json.dumps(material),'integration',smoke.PHONE,0))
            db.execute('insert into requirement_handoffs values(?,?,?,?,?)',(batch,'ios','{}',batch,None))
            db.execute('insert into requirement_build_context values(?,?,?,?)',
                       ('u',smoke.PHONE,batch,json.dumps(dict(phase=phase,environment=env,version_name='2.1.0'))))
    result = request(confirm_smoke=ticket)
    assert result['status'] == 'auto_smoke_exists' and result['smoke_history'] == ['c']
    assert 'smoke_confirmation' not in result


def test_cannot_replay_for_different_owner_or_unreadable_history(workflow, monkeypatch):
    item, request = workflow
    node = item['workflow_infos']['workflow_nodes'][0]
    node['owners'] = ['other']
    assert request()['status'] == 'auto_smoke_blocked'
    node['owners'] = ['tester']
    monkeypatch.setattr(smoke, 'previous_batches', Mock(side_effect=OSError()))
    assert request()['status'] == 'auto_smoke_unverified'


def test_separate_phone_and_tablet_and_versions():
    apps = [dict(package=p, installed=True, version_name='2.1.0', version_code=49)
            for p in ['com.kfb.3d', 'com.kfb.3dhd']]
    devices = [dict(model=m, device_id=m, installed_apps=apps, platform='ios', status='online')
               for m in ('iPad15,7','iPhone14,5')]
    runners = {'mac':dict(online=True, devices=devices)}
    for app, model in [(smoke.PHONE,'iPhone14,5'), (smoke.HD,'iPad15,7')]:
        match, = smoke.device_options(runners, app, 'ios', '2.1.0')
        assert match[0]['device_id'] == model
        assert not smoke.device_options(runners, app, 'ios', '2.0.0')


def test_recover_exact_owned_design_outside_active_filter(workflow, monkeypatch):
    item, request = workflow
    post = smoke.project.project_post
    monkeypatch.setattr(smoke.project, 'project_post', lambda path, *args, **kwargs:
                        dict(data=[]) if path.endswith('/search/params') else post(path,*args,**kwargs))
    assert request()['status'] == 'requirement_not_found'
    with designs._db() as db:
        jobs._schema(db)
        for user in ['other', 'u']:
            db.execute('insert into requirement_commands values(?,?,?,?,?,?,?)', (
                user,user,json.dumps(['p',smoke.PHONE]),STORY,'design_cases',
                json.dumps(dict(title=TITLE, status='completed')),jobs.TERMINAL_DUE))
    assert request()['status'] == 'confirm_smoke_replay'
    item['name'] = '不同需求'
    assert request()['status'] == 'requirement_not_found'


def test_only_confirmed_matching_qa_build_may_dispatch(workflow, monkeypatch):
    item, request = workflow
    item['workflow_infos']['workflow_nodes'].extend(
        dict(name=name, id=key, actual_finish_time=17) for key,name in
        [('a','测试用例设计'),('b','测试用例评审')])
    cfg = dict(CONFIG, qa_packages={'ios':'com.kfb.3d'})
    event = dict(source='feishu-project:p', app_id=smoke.PHONE, requirement_id=STORY, revision='rev')
    build = dict(platform='ios', package='com.kfb.3d', environment='qa',
                 version_name='2.1.0', version_code='84', source_id='sid')
    monkeypatch.setattr(smoke, 'case_set', lambda item: dict(id='3806',smoke=['TC-001']))
    monkeypatch.setattr(smoke, '_item', lambda *args: (event,None))
    monkeypatch.setattr(smoke, '_target', lambda actor, runners, cfg, app, platform, version:
                        ({}, ({'runner_id':'mac','device_id':'phone'},'84') if
                         (app,platform) == (smoke.PHONE,'ios') else None))
    monkeypatch.setattr(smoke.builds,'current_builds',lambda *a: [build])
    monkeypatch.setattr(smoke.builds.development,'last_design',lambda *a,**kw:
                        dict(status='completed', result=json.dumps(dict(cases=[dict(id='TC-001')]))))
    monkeypatch.setattr(designs, '_source', lambda *a: ('u',dict(requirement_ref=event)))
    monkeypatch.setattr(smoke.tc, '_matches_export', lambda *a: True)
    submit = Mock(return_value=dict(status='submitted',batches=[dict(ui_batch_id='uib_'+'1'*32)]))
    monkeypatch.setattr(smoke.builds,'submit_build',submit)
    preview = request()
    submit.assert_not_called()
    build['environment'] = 'prod'
    assert smoke.check(cfg, STORY, preview, ACTOR, jobs._story)['status'] == 'auto_smoke_blocked'
    submit.assert_not_called()
    build['environment'] = 'qa'
    assert smoke.check(cfg, STORY, preview, ACTOR, jobs._story)['status'] == 'auto_smoke_submitted'
    submit.assert_called_once()
    assert submit.call_args.kwargs['hold_remaining'] is True
    assert submit.call_args.args[0]['generated_targets'] == {'ios':{'runner_id':'mac','device_id':'phone'}}


def test_ignore_other_versions_and_owners_and_design_only(workflow):
    _, request = workflow
    with intake._db() as db:
        jobs._schema(db)
        for idx, owner, version, batch in [
                ('1', 'another','7185490258','foreign'),('2','u','1','previous'),
                ('3','u',VERSION,None)]:
            receipt = dict(status='completed',selection=dict(planning_version_id=version),
                           smoke=[dict(batches=[dict(ui_batch_id=batch)])])
            db.execute('insert into requirement_commands values(?,?,?,?,?,?,?)', (
                idx,owner,json.dumps(['p',smoke.PHONE]),STORY,'run_tests',
                json.dumps(receipt),jobs.TERMINAL_DUE))
    assert request()['status'] == 'confirm_smoke_replay'


def test_active_then_completed_cannot_run_without_new_confirmation(workflow):
    item, request = workflow
    node = item['workflow_infos']['workflow_nodes'][0]
    active = item['current_nodes']
    node.pop('actual_finish_time')
    item['current_nodes'] = [node]
    job = request()
    assert job['status'] == 'queued'
    node['actual_finish_time'] = 101
    item['current_nodes'] = active
    with designs._db() as db:
        db.execute('update requirement_commands set due=610')
        row, = db.execute('select * from requirement_commands').fetchall()
    jobs._tick_claimed(row, 10, [CONFIG], {})
    assert jobs.read('u',job['id'])['status'] == 'stage_changed'
    assert request()['status'] == 'confirm_smoke_replay'


def test_only_settled_owned_history_allows_new_confirmed_run(workflow, monkeypatch):
    from task_server.services import ui_execution_service
    _, request = workflow
    ids = ['uib_' + '1'*32]
    monkeypatch.setattr(smoke, 'previous_batches', lambda *a: ids)
    batch = dict(owner_user_id='u', app_id=smoke.PHONE, execution_settled=False)
    monkeypatch.setattr(ui_execution_service,'get_ui_batch',lambda *a: batch)
    assert request()['status'] == 'auto_smoke_exists'
    batch.update(execution_settled=True, stop_pending=True)
    assert request()['status'] == 'auto_smoke_exists'
    batch.update(stop_pending=False, owner_user_id='someone')
    assert request()['status'] == 'auto_smoke_exists'
    batch.update(owner_user_id='u')
    preview = request()
    assert preview['status'] == 'confirm_smoke_replay'
    ticket = preview['smoke_confirmation']
    job = request(confirm_smoke=ticket)
    assert job['selection']['replay_after'] == preview['replay_after']
    assert request(confirm_smoke=ticket)['id'] == job['id']
    ids.append('uib_' + '2'*32)
    assert request(confirm_smoke=ticket)['status'] == 'stage_changed'
    assert request(confirm_smoke=request()['smoke_confirmation'])['id'] != job['id']


def test_pause_is_owned_fenced_and_resumable(workflow):
    _, request = workflow
    ticket = request()['smoke_confirmation']
    key = request(confirm_smoke=ticket)['id']
    control = lambda: jobs.read('u', key, include_story=True).get('pause_control')
    revision = control()['revision']
    with pytest.raises(designs.Missing):
        jobs.set_paused('other', key, True, revision)
    jobs.set_paused('u', key, True, revision)
    assert request(confirm_smoke=ticket)['status'] == 'command_paused'
    with designs._db() as db:
        assert db.execute('select due from requirement_commands').fetchone()[0] == jobs.TERMINAL_DUE
    assert control()['action'] == 'resume'
    jobs.set_paused('u', key, False, control()['revision'])
    assert jobs.read('u', key)['status'] == 'queued'
    with pytest.raises(ValueError):
        jobs.set_paused('u', key, True, revision)
    latest = control()['revision']
    with designs._db() as db:
        db.execute("update requirement_commands set due=json_extract(result,'$.updated_at')+600")
    assert not control()
    with pytest.raises(ValueError):
        jobs.set_paused('u', key, True, latest)


def test_waiting_review_can_be_paused_without_reopening_delivery():
    value = dict(status='case_review_blocked', agiletc_url='saved', updated_at=1000)
    row = dict(id='task', intent='design_cases', due=1300, result=json.dumps(value))
    assert jobs._pause_control(row)['action'] == 'pause'
    row['result'] = json.dumps(dict(value, delivery_checkpoint={'phase':'submitted'}))
    assert not jobs._pause_control(row)


def test_readback_shows_only_current_owned_settled_batches(monkeypatch):
    from task_server.services import ui_execution_service
    ids = ['uib_' + k*32 for k in 'abcd']
    receipt = dict(auto_targets=[dict(batches=ids[:3])],smoke_history=[ids[3]])
    data = dict(owner_user_id='u',app_id=smoke.PHONE,status='passed',execution_settled=True)
    batches = {ids[0]:data,ids[1]:dict(data,execution_settled=False),ids[2]:dict(data,owner_user_id='other')}
    monkeypatch.setattr(ui_execution_service,'get_ui_batch',lambda actor, key:batches[key])
    assert smoke.current_results(ACTOR, receipt)['smoke_results'] == {
        ids[0]:'passed',ids[1]:'settling',ids[2]:'unknown'}
    assert 'smoke_results' not in receipt


def test_live_claim_does_not_imply_smoke_cancellation(monkeypatch):
    from task_server.services import ui_execution_service
    batch = dict(owner_user_id='u', app_id=smoke.HD, execution_settled=False, stop_pending=True)
    key = 'uib_' + 'a'*32
    receipt = dict(auto_targets=[dict(app_id=smoke.HD, batches=[key])])
    monkeypatch.setattr(ui_execution_service, 'get_ui_batch', lambda actor, claim: batch)
    for status, settled, expected in (
            ('running', False, 'running'), ('cancelling', False, 'cancelling'),
            ('interrupted', False, 'settling'), ('passed', True, 'settling')):
        batch.update(status=status, execution_settled=settled)
        assert smoke.current_results(ACTOR, receipt)['smoke_results'][key] == expected
    batch.update(stop_pending=False)
    assert smoke.current_results(ACTOR, receipt)['smoke_results'][key] == 'passed'


def test_operator_notes_survive_http_preview_confirmation_and_worker(workflow,monkeypatch):
    from task_server.services import requirement_test_notes as notes
    item,request=workflow
    planner=Mock(return_value=dict(items=[dict(kind='临时规则',quote='取消次数限制',check='再次进入仍展示弹窗')]))
    monkeypatch.setattr(notes,'_model',planner)
    notes._interpret.cache_clear()
    note='取消次数限制，重新进入仍弹出'
    original=request(test_note=note)
    assert original['test_plan']['story']==STORY
    assert original['test_plan']['version']==VERSION
    token=original['smoke_confirmation']
    assert request(test_note=note+'，仅限本轮',confirm_smoke=token)['status']=='stage_changed'
    item['fields'].reverse()
    job=request(test_note=note,confirm_smoke=token)
    assert job['status']=='queued' and job['test_plan']==original['test_plan']
    assert planner.call_count==2
    with designs._db() as db:
        db.execute('update requirement_commands set due=610')
        row,=db.execute('select * from requirement_commands').fetchall()
    jobs._tick_claimed(row,10,[CONFIG],{})
    with designs._db() as db:
        data=json.loads(db.execute('select result from requirement_commands').fetchone()[0])
        assert data['test_plan']==original['test_plan']
    notes._interpret.cache_clear()


def test_qa_target_survives_preview_and_replay_but_production_cannot_reuse_confirmation(workflow, monkeypatch):
    from task_server.services import requirement_test_notes as notes
    item, request = workflow
    first = request()
    assert first['test_environment'] == 'qa'
    ticket = first['smoke_confirmation']
    monkeypatch.setattr(notes, '_model', lambda *a: pytest.fail('environment conflict before note interpretation'))
    for note, problem in [('本次使用线上环境测试', 'test_environment_mismatch'),
                          ('使用线上环境测试。只测 QA', 'test_environment_unconfirmed')]:
        blocked = request(test_note=note, confirm_smoke=ticket)
        assert blocked['status'] == problem and 'id' not in blocked and 'smoke_confirmation' not in blocked
    with designs._db() as db:
        assert db.execute('select count(*) from requirement_commands').fetchone()[0] == 0
    job = request(confirm_smoke=ticket)
    assert job['test_environment'] == 'qa'


def test_qa_replay_ignores_model_inferred_production_and_blocks_direct_conflict(workflow, monkeypatch):
    from task_server.services import requirement_test_notes as notes
    _, request = workflow
    monkeypatch.setattr(notes, '_model', lambda *a: dict(items=[
        dict(kind='检查项', quote='核对标题', check='使用线上环境测试')]))
    notes._interpret.cache_clear()
    data = request(test_note='核对标题')
    assert data['test_environment'] == 'qa' and data['status'] == 'confirm_smoke_replay'
    notes._interpret.cache_clear()
    prior = dict(selection=dict(test_environment='production'))
    result = smoke.check(CONFIG, STORY, prior, ACTOR, lambda *a:pytest.fail('blocked before lookup'))
    assert result['status'] == 'test_environment_mismatch'


def test_require_exact_quoted_unit_for_repetitions(monkeypatch):
    from task_server.services import requirement_test_notes as notes
    first, second = '白名单可重复触发11份问卷', '取消7天和60天限制'
    rows = [dict(kind='检查项', quote=first, check='连续触发11次'),
            dict(kind='临时规则', quote=second, check='验证不受7天和60天约束')]
    monkeypatch.setattr(notes, '_model', lambda *a: dict(items=rows))
    result = notes._interpret.__wrapped__('qa','project','app','1','1','run_tests','问卷', first+'。'+second)
    assert result[0][:2] == ('待确认', first) and '11次' not in result[0][2]
    assert result[1] == ('临时规则', second, rows[1]['check'])
