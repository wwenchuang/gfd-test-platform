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
