import json
from types import SimpleNamespace

import pytest

from task_server.services import completed_design_repair as repair, requirement_command_jobs as jobs
from task_server.services import requirement_report_correction as reports

ID = 'a' * 64
CASE = 'https://qa-agiletc.gongfudou.com/caseManager/2/99/undefined/0'


@pytest.fixture
def context(tmp_path, monkeypatch):
    monkeypatch.setattr(repair.designs, '_root', lambda: tmp_path)
    cfg = dict(work_item_type_key='story',app_id='com.kfb.model', project_key='p')
    monkeypatch.setattr(repair, '_config', lambda *args: (cfg, dict(case_link_fields=['tests'])))
    monkeypatch.setattr(repair.project, 'project_headers', lambda: {'X-USER-KEY':'owner'})
    monkeypatch.setattr(repair.flow.materials, 'document_field', lambda *a:'prd')
    monkeypatch.setattr(repair.flow.materials, 'design_field', lambda *a:'figma')
    monkeypatch.setattr(repair.source, 'check_source', lambda *a:None)
    monkeypatch.setattr(repair.coverage, 'audit_complete', lambda v:True)
    monkeypatch.setattr(repair.coverage, 'review_gaps', lambda v:[])
    prior = dict(status='design_inputs_changed', design_only_recovery=True,
                 title='活动', design_pin=['110','123','test',['123','456']],
                 selection=dict(planning_version_id='123',version_case_design=True))
    item = dict(id='110', name='活动', simple_name='qa', current_nodes=[],
                fields=[dict(field_key='planning_version',field_value=['456','123']),
                        dict(field_key='tests',field_value=CASE)],
                workflow_infos=dict(workflow_nodes=[dict(name='测试用例设计', id='test',
                                    actual_finish_time=123456, owners=['owner'])]))
    monkeypatch.setattr(jobs, '_story', lambda *a:item)
    meta = dict(requirement_ref=dict(requirement_id='110',app_id=cfg['app_id'], source='feishu-project:p',revision='x'))
    with repair.designs._db() as db:
        jobs._schema(db)
        db.execute('INSERT INTO requirement_commands VALUES(?,?,?,?,?,?,?)',
                   (ID,'u',json.dumps(['p',cfg['app_id']]),'110','design_cases',json.dumps(prior),jobs.TERMINAL_DUE))
        db.execute('INSERT INTO sources VALUES(?,?,?,1)', ('u','s',json.dumps(meta)))
        db.execute("INSERT INTO designs VALUES('r','u','s','a','completed',1,2,'{}',NULL)")
    result = dict(cases=[dict(id='a')], evidence=dict(embedded_prd_audit=dict(skill_revision=repair.coverage.AUDIT_REVISION)))
    monkeypatch.setattr(repair.designs, 'completed_design', lambda *a:(meta,dict(result=result)))
    delivered=[]
    def deliver(cfg,story,policy,headers,cases,verify,expected_digest):
        verify()
        delivered.append(story)
        return dict(agiletc_url=CASE, case_count=len(cases))
    monkeypatch.setattr(repair.delivery,'deliver',deliver)
    return SimpleNamespace(run=lambda **kw:repair.handle('u','actor',ID,**kw),item=item,result=result,
                           prior=prior,delivered=delivered)


def test_preserve_first_receipt_and_never_redeliver(context):
    c=context
    check=c.run()
    assert check['status']=='ready' and not c.delivered, check
    assert c.run(confirmation=check['confirmation'])['status']=='delivered'
    assert c.run(confirmation=check['confirmation'])['status']=='blocked'
    assert c.delivered==['110']
    with repair.designs._db() as db:
        assert json.loads(db.execute('SELECT previous FROM completed_design_history').fetchone()[0])==c.prior
        assert db.execute('SELECT due FROM requirement_commands').fetchone()[0]==jobs.TERMINAL_DUE
    saved=jobs.read('u',ID)
    assert saved['completed_design_delivery'] and saved['design']['design_id']=='r'
    assert 'delivery_unverified' not in saved


@pytest.mark.parametrize('kind',['owners','node','review','versions','link','title','cases','source','coverage','audit','new_run','queue','config'])
def test_no_update_after_drift(context,monkeypatch,kind):
    c=context
    token=c.run()['confirmation']
    node=c.item['workflow_infos']['workflow_nodes'][0]
    if kind=='owners': node['owners']=['other']
    if kind=='node': node['actual_finish_time']=None
    if kind=='review': c.item['workflow_infos']['workflow_nodes'].append(dict(name='评审'))
    if kind=='versions': c.item['fields'][0]['field_value']=['123']
    if kind=='link': c.item['fields'][1]['field_value']='changed'
    if kind=='title': c.item['name']='other'
    if kind=='cases': c.result['cases'].append(dict(id='b'))
    if kind=='source': monkeypatch.setattr(repair.source,'check_source',lambda *a:(_ for _ in ()).throw(ValueError('design_inputs_changed')))
    if kind=='coverage': monkeypatch.setattr(repair.coverage,'review_gaps',lambda *a:[dict(code='source_unused')])
    if kind=='audit': monkeypatch.setattr(repair.coverage,'audit_complete',lambda *a:False)
    if kind=='config': monkeypatch.setattr(repair,'_config',lambda *a:({},{}))
    with repair.designs._db() as db:
        if kind=='new_run': db.execute("INSERT INTO designs VALUES('r2','u','s','a2','failed',3,4,NULL,'bad')")
        if kind=='queue': db.execute('UPDATE requirement_commands SET due=0')
    assert c.run(confirmation=token)['status']=='blocked'
    assert not c.delivered


def test_separate_read_and_confirm_report(context,monkeypatch):
    c=context
    monkeypatch.setattr(repair,'_archive',lambda s:('a'*64,'/detail/123 活动'))
    monkeypatch.setattr(repair,'evidence_report',lambda key:dict(html='/detail/123 活动'))
    monkeypatch.setattr(reports,'inspect_report',lambda *a:dict(status='ready',field_key='qa',fields_digest='b'*64))
    def correct(*args):
        args[-1]()
        assert args[-2]==repair.REPORT_BASE+'a'*64
        return dict(status='corrected')
    monkeypatch.setattr(reports,'correct_report',correct)
    plan=c.run(report=True)
    assert c.run(report=True,confirmation='b'*64)['status']=='blocked'
    assert c.run(report=True,confirmation=plan['confirmation'])['status']=='corrected'
    assert not c.delivered and jobs.read('u',ID)['status']=='design_inputs_changed'


def test_node_is_not_a_synced_design():
    receipt=dict(selection=dict(version_case_design=True),status='completed',design_node='completed')
    assert jobs.design_delivery_view(receipt)['delivery_unverified']
    assert 'delivery_unverified' not in receipt


def test_refresh_of_completed_recovery_is_queued_once_and_preserves_old_draft(context):
    prior = dict(context.prior, material_refresh=dict(id='old', status='draft_ready', design=dict(source_id='s')),
                 generation_attempt=3)
    with repair.designs._db() as db:
        db.execute('UPDATE requirement_commands SET result=?', (json.dumps(prior),))
    first = jobs.queue_material_refresh('u', ID, '核实设计')
    assert first == jobs.queue_material_refresh('u', ID)
    assert first['material_refresh']['repair_draft'] and first['material_refresh']['status'] == 'queued'
    assert first['generation_attempt'] == 3 and first['design_pin'] == prior['design_pin']
    with repair.designs._db() as db:
        assert json.loads(db.execute('SELECT previous FROM requirement_material_refresh_history').fetchone()[0]) == prior
        assert db.execute('SELECT due FROM requirement_commands').fetchone()[0] == 0
    assert context.run()['status'] == 'blocked'
    assert not context.delivered


@pytest.mark.parametrize('refresh', [dict(status='blocked'), dict(status='draft_ready', design=dict(source_id='s', design_id='other'))])
def test_refresh_does_not_fall_back_to_old_candidate(context, refresh):
    prior = dict(context.prior, material_refresh=dict(refresh, repair_draft=True))
    with repair.designs._db() as db:
        db.execute('UPDATE requirement_commands SET result=?', (json.dumps(prior),))
    assert context.run()['status'] == 'blocked'
    assert not context.delivered


def test_design_link_mirrored_in_workflow_is_not_an_input_change(context, monkeypatch):
    c = context
    node, = c.item['workflow_infos']['workflow_nodes']
    node['fields'] = [dict(c.item['fields'][1]), dict(field_key='notes', field_value='frozen')]
    before = c.run()['confirmation']
    new = CASE.replace('/99/', '/101/')

    def deliver(cfg, story, policy, headers, cases, verify, expected_digest):
        verify()
        c.item['fields'][1]['field_value'] = new
        node['fields'][0]['field_value'] = new
        assert repair.delivery.inspect_links(cfg, story, policy, verify())['existing_links'] == [new]
        node['fields'][1]['field_value'] = 'drift'
        with pytest.raises(ValueError, match='design_inputs_changed'):
            verify()
        node['fields'][1]['field_value'] = 'frozen'
        return dict(agiletc_url=new, case_count=len(cases))
    monkeypatch.setattr(repair.delivery, 'deliver', deliver)
    assert c.run(confirmation=before)['status'] == 'delivered'


@pytest.mark.parametrize('kind', ['mismatch','duplicate','missing','invalid','different_node'])
def test_refuse_uncertain_workflow_link(context, kind):
    node, = context.item['workflow_infos']['workflow_nodes']
    field = dict(context.item['fields'][1])
    node['fields'] = [field]
    if kind == 'mismatch':
        field['field_value'] = CASE.replace('/99/', '/100/')
    if kind == 'duplicate':
        node['fields'].append(dict(field))
    if kind == 'missing':
        node['fields'].clear()
    if kind == 'invalid':
        node['fields'] = {}
    if kind == 'different_node':
        context.item['workflow_infos']['workflow_nodes'].append(dict(name='测试用例评审', fields=[field]))
    assert context.run()['status'] == 'blocked'


def test_design_title_matches_archived_display_when_feishu_retains_outer_spaces(context):
    context.item['name'] += ' '
    assert context.run()['status'] == 'ready'
    context.item['name'] = '活 动'
    assert context.run()['status'] == 'blocked'


def test_qa_environment_reuses_the_design_field(context):
    c = context
    old = c.item['fields'][1]
    node, = c.item['workflow_infos']['workflow_nodes']
    node['fields'] = [dict(old)]
    qa = dict(name='qa测试环境验证', fields=[dict(old), dict(field_key='report', field_value='untouched')])
    c.item['workflow_infos']['workflow_nodes'].append(qa)
    assert c.run()['status'] == 'ready'
    qa['fields'][0]['field_value'] = CASE.replace('/99/', '/3/')
    assert c.run()['status'] == 'blocked'


def test_refresh_worker_uses_version_policy_and_never_enters_sync(context, monkeypatch):
    queued = jobs.queue_material_refresh('u', ID)
    with repair.designs._db() as db:
        db.execute('UPDATE requirement_commands SET due=700')
        row = dict(db.execute('SELECT * FROM requirement_commands').fetchone(), worker_lease=700)
    cfg = dict(user_id='u', username='actor', mode='development_design', project_key='p', app_id='com.kfb.model')
    plans = {'p': {'_version_case_sync': {'123': dict(app_id=cfg['app_id'], agiletc=dict(version_label='V2.0.8'))}}}
    monkeypatch.setattr(jobs, 'actor_from_trusted_username', lambda name: dict(kind='user', user_id='u', username=name))
    monkeypatch.setattr(jobs.designs, 'authorized', lambda *a: True)
    calls = []
    monkeypatch.setattr(jobs, 'require_ui_actor', lambda actor, **kw: calls.append(kw))
    monkeypatch.setattr(jobs, 'advance', lambda *a: pytest.fail('normal command may write back'))

    def refresh(job, config, policy, ticket):
        assert job == row and config == cfg and ticket == queued['material_refresh']['id']
        assert policy['agiletc'] == dict(create_for_version='123', version_label='V2.0.8')
        return dict(status='draft_ready', design=dict(source_id='s', design_id='r'))

    monkeypatch.setattr(repair.flow, 'refresh_materials', refresh)
    jobs._tick_claimed(row, 100, [cfg], plans)
    saved = jobs.read('u', ID)
    assert calls == [dict(permission='ui.execute', app_id=cfg['app_id'])]
    assert saved['status'] == 'design_inputs_changed'
    assert saved['material_refresh']['status'] == 'draft_ready'
    assert context.run()['status'] == 'ready' and not context.delivered
