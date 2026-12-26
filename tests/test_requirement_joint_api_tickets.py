"""From the real workbench endpoints and executor to a synthetic Feishu Project."""
import json
from types import SimpleNamespace

import pytest

from task_server import requirement_design_http as http
from task_server.services import requirement_command_jobs as jobs
from test_requirement_api_defects import CASE, RUN, creates, flow
from test_requirement_api_joint import BUILD, ROW, work
import test_requirement_api_scenarios as execution


@pytest.fixture
def story(flow, work, tmp_path, monkeypatch):
    flow.profile.update(permissions=['platform.configure','ui.view','api.view','platform.notify'],
                        scope={'ui_apps':'*'})
    monkeypatch.setattr(jobs.designs,'_root',lambda:tmp_path)
    job = 'f'*64
    sid = jobs.designs._store('u', dict(title='积分测试', app='app', version='rev',
        requirement_ref=dict(requirement_id='42',app_id='app',source='feishu-project:group',revision='rev'),
        clauses=[dict(id='P1',text='可用积分为19'),dict(id='P2',text='本次新增5分')],prototypes=[]), {})
    monkeypatch.setitem(ROW,'id',job)
    monkeypatch.setitem(BUILD,'source_id',sid)
    work.run.id=RUN
    work.case['execution_case_id']=CASE
    prior_rule=execution.rule
    monkeypatch.setattr(execution,'rule',lambda *items:dict(prior_rule(*items), material_source_id=sid))
    rule,pending = execution._prepare(work,balance=17)
    receipt=work.call(pending,rule=rule)
    assert receipt['status']=='api_failed' and receipt['api_cases'][0]['defect_eligible']
    command=dict(status='joint_api_failed', updated_at=10, planning_version_ids=['206'], joint_required=True,
                 material_revision='rev', design=dict(source_id=sid,design_id='run1'),builds=[BUILD], joint_api=receipt)
    def persist(identifier=job,owner='u',intent='run_tests',result=command):
        with jobs.designs._db() as db:
            jobs._schema(db)
            db.execute("INSERT OR REPLACE INTO requirement_commands VALUES(?,?,?,?,?,?,?)", (
                identifier,owner,ROW['config_key'],'42',intent,json.dumps(result),jobs.TERMINAL_DUE))
    persist()
    with jobs.designs._db() as db:
        db.execute("INSERT INTO designs VALUES(?,?,?,?,?,?,?,?,?)",(
            'run1','u',sid,'req','completed',1,2,json.dumps(dict(cases=[],points=[])),None))
    config = tmp_path/'config.json'
    config.write_text(json.dumps(dict(project_key='group',app_id='app',user_id='u',username='qa',
      work_item_type_key='story',acceptance_field='description',search_group={'search_params':[{}]})))
    policy = tmp_path/'policy.json'
    policy.write_text(json.dumps({'group':{'42':{'joint_api':rule}}}))
    monkeypatch.setenv('MIDSCENE_FEISHU_REQUIREMENT_CONFIG',str(config))
    monkeypatch.setenv('MIDSCENE_REQUIREMENT_COMMAND_POLICY',str(policy))
    routes={}
    def register(method):
        def assign(path):
            def bind(fn):
                routes[(method,path)] = fn
                return fn
            return bind
        return assign
    http.register_routes(register('GET'),register('POST'))
    ids=dict(id=job, api_execution_id=RUN,execution_case_id=CASE)
    def request(action='preview', **overrides):
        body={**ids,**overrides}
        responses=[]
        handler=SimpleNamespace(_body=lambda: body,_json=lambda data,code=200:responses.append((code,data)))
        path=http.BASE+'/command'
        method='GET' if action=='read' else 'POST'
        if method=='POST':
            path += '/api-defect-'+action
        assert (method,path) in routes
        routes[method,path](handler,{'id':job} if method=='GET' else {})
        return responses[0]
    return SimpleNamespace(call=request, ids=ids, work=work, flow=flow, command=command, save=persist, policy=policy)


def test_ticket_end_to_end_real_executor_to_project_receipt(story):
    code,data=story.call('read')
    assert code==200 and data['joint_api']['api_job_id']==story.ids['id']
    assert len(data['api_design']['items'])==2 and not data['api_design']['gaps']
    assert 'api_scope' not in data['joint_api'] and 'api_plan' not in data['joint_api']
    code,preview=story.call()
    assert code==200 and preview['status']=='ready'
    assert '19' in preview['description'] and '17' in preview['description']
    assert CASE in preview['description'] and 'hidden-raw-response' not in str(preview)
    assert not story.flow.remote.calls
    for _ in range(2):
        code,confirmed=story.call('submit',fingerprint=preview['fingerprint'])
        assert code==200 and confirmed['status']=='submitted' and str(confirmed['issue_id'])=='871'
    assert len(creates(story.flow))==1 and story.call()[1]['status']=='submitted'
    assert len(story.work.dispatch)==1


@pytest.mark.parametrize('edit', ['newer','same_time','permission','other_owner','changed','execution','case',
                                  'malformed','binding','proposed_title','other_requirement','design_change','fingerprint'])
def test_ticket_refuses_stale_or_forged_inputs(story,edit):
    code,preview=story.call()
    assert code==200
    body=dict(fingerprint=preview['fingerprint'])
    if edit in ('same_time','newer'):
        story.save('e'*64,result=dict(story.command,updated_at=10 if edit=='same_time' else 20))
    if edit=='permission': story.flow.profile['permissions'].remove('platform.notify')
    if edit=='other_owner': story.save(owner='another')
    if edit=='changed': story.work.evidence['assertions'][-1]['passed']=False
    if edit=='execution':body['api_execution_id']='different'
    if edit=='case':body['execution_case_id']='another'
    if edit=='malformed':body['id']=['other']
    if edit=='binding':story.policy.write_text('{}')
    if edit=='proposed_title':body['title']='forged title'
    if edit=='other_requirement':story.save(result=dict(story.command,planning_version_ids=['205']))
    if edit=='design_change':story.save(result=dict(story.command,material_revision='rev2'))
    if edit=='fingerprint':body['fingerprint']='b'*64
    code,response=story.call('submit',**body)
    assert code in (400,403,404) and not response['ok']
    assert not story.flow.remote.calls


def test_lifecycle_uses_its_original_job_and_hides_design_without_api_access(story):
    story.save(intent='design_cases',result=dict(story.command, full_lifecycle=True,
                status='lifecycle_blocked',lifecycle_execution=story.command))
    assert story.call()[1]['status']=='ready'
    story.flow.profile['permissions'].remove('api.view')
    code,result=story.call('read')
    assert code==200 and 'api_design' not in result and 'api_cases' not in str(result)
    assert story.call()[0]==403


def test_recheck_requires_an_existing_attempt_and_original_preview(story):
    draft = story.call()[1]
    assert story.call('recheck')[0] == 400
    assert story.call('recheck', fingerprint='a'*64)[0] == 400
    body = dict(fingerprint=draft['fingerprint'])
    assert story.call('recheck', **body)[1]['status'] == 'receipt_unknown'
    assert not story.flow.db.exists() and not story.flow.remote.calls
    story.flow.remote.dev = []
    assert story.call('submit', **body)[1]['status'] == 'owner_unresolved'
    story.flow.remote.dev = ['user1']
    story.flow.remote.calls.clear()
    assert story.call('recheck', **body)[1]['status'] == 'receipt_unknown'
    assert not story.flow.remote.calls


@pytest.mark.parametrize('lost_id', [True, False])
def test_recheck_verifies_exact_remote_evidence_and_recovers_local_receipt(story, lost_id):
    from task_server.services import requirement_api_defects as tickets
    from task_server.services.operation_attribution import current_actor

    remote = story.flow.remote
    remote.lose_id = lost_id
    remote.alter = dict(fields=[])
    draft = story.call()[1]
    body = dict(fingerprint=draft['fingerprint'])
    assert story.call('submit', **body)[1]['status'] == 'receipt_unknown'
    if lost_id:
        original, remote.issue = remote.issue, None
        assert story.call('recheck', **body)[1]['status'] == 'receipt_unknown'
        remote.issue, remote.ambiguous = original, True
        assert story.call('recheck', **body)[1]['status'] == 'receipt_unknown'
        remote.ambiguous = False
    for mismatch in (dict(name='相似的其他失败'), dict(project_key='different'),
                     dict(fields=[dict(field_key='story', field_value=42),
                                  dict(field_key='evidence', field_value='other reason')])):
        remote.alter = mismatch
        assert story.call('recheck', **body)[1]['status'] == 'receipt_unknown'
        assert story.call()[1]['status'] == 'receipt_unknown'
    remote.alter = {}
    for _ in range(2):
        code, result = story.call('recheck', **body)
        assert code == 200 and result['status'] == 'submitted' and result['issue_id'] == 871
        assert story.call()[1] == result
    assert tickets.read_origin(current_actor(), story.command['joint_api'], CASE, 871)['status'] == 'verified'
    remote.alter = dict(fields=[])
    assert story.call('recheck', **body)[1]['status'] == 'receipt_unknown'
    assert len(creates(story.flow)) == len(story.work.dispatch) == 1


@pytest.mark.parametrize('with_report', [True, False])
def test_revoke_execution_access_strips_every_command_copy(story,monkeypatch,with_report):
    from task_server.services import requirement_api_joint as joint, requirement_joint as controller
    from task_server.api_testing.access import AccessDeniedError
    raw = story.command['joint_api']
    command = dict(story.command, full_lifecycle=True, lifecycle_execution=story.command, status='qa_completed')
    command.pop('design')
    if with_report:
        command['qa_report'] = dict(requirement_id='42',planning_version_id='206',
                                    joint_api=controller.public_result(raw,details=True))
    story.save(intent='design_cases',result=command)
    monkeypatch.setattr(joint,'_check_record',lambda *_: (_ for _ in ()).throw(AccessDeniedError()))
    code,data=story.call('read')
    assert code==200
    assert 'api.view' in story.flow.profile['permissions']
    for obj in [data,data['lifecycle_execution']] + ([data['qa_report']] if with_report else []):
        assert obj['joint_api']==dict(status='api_failed')
    assert CASE not in str(data) and RUN not in str(data) and 'api_cases' not in str(data)


@pytest.mark.parametrize('revoked', ['api_projects','api_environments',None])
def test_compact_receipt_rechecks_live_execution_project_and_environment(monkeypatch,revoked):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from task_server.api_testing import db
    from task_server.api_testing.models.execution import ApiExecution
    from task_server.api_testing.repositories.execution_repository import ExecutionRepository
    scope=dict(api_projects=['project'],api_environments=['qa'])
    if revoked:
        scope[revoked]=[]
    profile=dict(user_id='u',permissions=['api.view'],status='active',scope=scope)
    monkeypatch.setattr(http.design.identity,'get_access_profile',lambda _:profile)
    engine=create_engine('sqlite://')
    with engine.begin() as connection:
        for sql in ('CREATE TABLE api_executions(id TEXT,project_id TEXT,environment_revision_id TEXT)',
                    'CREATE TABLE api_environment_revisions(id TEXT,environment_id TEXT)',
                    'CREATE TABLE api_environments(id TEXT,project_id TEXT)',
                    "INSERT INTO api_executions VALUES ('run','project','rev')",
                    "INSERT INTO api_environment_revisions VALUES ('rev','qa')",
                    "INSERT INTO api_environments VALUES ('qa','project')"):
            connection.exec_driver_sql(sql)
    monkeypatch.setattr(db,'_session_factory',lambda:sessionmaker(bind=engine))
    monkeypatch.setattr(ExecutionRepository,'get_execution',lambda self,identifier:ApiExecution(id=identifier))
    joint=dict(status='api_failed',api_execution_id='run',api_cases=[dict(name='private')])
    data=dict(joint_api=joint,lifecycle_execution=dict(joint_api=joint),
              qa_report=dict(joint_api=joint,scenario_matrix=dict(rows=[dict(title='private')])))
    output=[]
    http._serve(SimpleNamespace(_json=lambda payload,code:output.append(payload)),lambda *_:data,
                authorize=lambda _:('u','qa'))
    assert ('private' in str(output)) == (revoked is None)
    assert ('api_execution_id' in str(output)) == (revoked is None)
    assert 'private' in str(data)
