"""Isolated requirement + API acceptance. No network, queue, secrets or persistent DB."""
from copy import deepcopy
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, Mock
import json

import pytest

from task_server.api_testing import db, http, access, tasks
from task_server.api_testing.services import execution_service
from task_server.services import requirement_api_command as api
from task_server.services.operation_attribution import actor_context

RULE = dict(planning_version_id='206', project_id='api-project', source_revision_id='source-1',
            environment_revision_id='env-qa', base_url='https://api.qa.example.test', baseline_ids=['base1'])
CFG = dict(project_key='group', app_id='app', username='qa', qa_packages={'android': 'app.android'})
ROW = dict(id='job1', story='42', owner='u', config_key=json.dumps(['group', 'app']))
BUILD = dict(platform='android', build_id='54', version_name='2.0.6', version_code='61', environment='qa',
             package='app.android', source_id='design')
SCOPE = dict(project='group', story='42', app_id='app', version_id='206', builds=[BUILD])
ACTOR = dict(kind='user', username='qa', user_id='u')
ASSERTS = [
    dict(type='status_code', operator='equals', expected=200),
    dict(type='json_path', operator='equals', expected=0, path='$.code'),
    dict(type='json_path', operator='equals', expected=19, path='$.data.balance'),
]


def test_only_joint_baseline_avoids_duplicate_feishu_send():
    def notify(task):
        return tasks._should_send_execution_notification(
            NS(execution_type='baseline_regression', request_snapshot={'task':task}))
    assert notify({}) is True
    assert not notify(dict(type='scheduled_job',notify_feishu=False))
    assert notify(dict(type='scheduled_job',notify_feishu=True))
    assert not notify(dict(type='requirement_joint',notify_feishu=False))


def test_disabled_rule_requires_version_and_reason_and_does_not_execute(monkeypatch):
    monkeypatch.setattr(db, '_session_factory', lambda: pytest.fail('unchecked task contacted execution store'))
    for rule, state in [(None,'unknown'), ({},'unknown'), (dict(RULE, baseline_ids=[]),'unknown'),
                        (dict(RULE, baseline_ids=['bad','bad']),'unknown'),(dict(RULE, app_id=''),'required'),
                        (dict(RULE, planning_version_id='205'),'unknown'),
                        (dict(planning_version_id='206',applicable=False),'unknown'),
                        (dict(planning_version_id='206',applicable=False,reason='无接口'),'not_applicable')]:
        policy = dict(joint_api=rule, api_test=RULE)
        assert api.joint_applicability(policy, version_id='206') == state
        if state == 'required':
            continue
        with actor_context(ACTOR):
            result = api.advance_joint(ROW, CFG, policy, version_id='206', builds=[BUILD])
        assert result['status'] == ('api_not_applicable' if state == 'not_applicable' else 'api_scope_unconfigured')
        assert not api.joint_verified(result, **SCOPE)


@pytest.fixture
def work(monkeypatch):
    from task_server.services import requirement_api_joint as joint, business_line_service
    monkeypatch.setattr(business_line_service, 'configured_test_application', lambda app: {})
    profile = dict(status='active',is_superuser=True,user_id='u',username='qa',permissions=['api.execute','api.view'])
    monkeypatch.setattr(access,'get_access_profile',lambda actor:profile)
    service = Mock()
    service.submit.side_effect = AssertionError('must use active baselines')
    execution = NS(id='execution',project_id='api-project',source_revision_id='source-1',
                   environment_revision_id='env-qa',execution_type='baseline_regression', task_id=None,
                   execution_source='baseline_regression',task_type='requirement_joint',state='QUEUED',finished_at=None,
                   started_at=None,case_results=[],case_statuses=[],summary={},cancellation_requested=False)
    evidence = dict(status='PASSED',failure_category='',error_message='',trace=[],
                    request=dict(method='GET',url='https://api.qa.example.test/balance'),
                    response=dict(status_code=200,url='https://api.qa.example.test/balance',body='hidden'),
                    assertions=[dict(type=a['type'],operator=a['operator'],passed=True,expected=a['expected'],
                                     actual=a['expected']) for a in ASSERTS])
    case = dict(execution_case_id='ec1',case_version_id='v1',endpoint_id='e1',method='GET',path='/balance',
                execution_role='requested',case_name='积分',status='PASSED',failure_category='')
    def submit(payload, actor, key, *, task, expected_version_ids, on_created):
        assert actor=='qa' and payload['baseline_ids']==['base1'] and list(expected_version_ids)==['v1']
        assert task['notify_feishu'] is False
        execution.task_id=task['id']
        on_created(execution.id)
        return execution
    service.submit_active_baselines.side_effect=submit
    service.get.return_value=execution
    service.get_case_result.side_effect=lambda run, cid:dict(case,sanitized_result=evidence,evidence_loaded=True)
    dispatched=[]
    monkeypatch.setattr(http,'_enqueue_execution',dispatched.append)
    monkeypatch.setattr(db,'_session_factory',lambda:None)
    monkeypatch.setattr(execution_service,'ExecutionService',lambda factory:service)
    plan=[dict(baseline_id='base1',case_version_id='v1', endpoint_id='e1',path='/balance',
               assertions=[a['type'] for a in ASSERTS])]
    monkeypatch.setattr(joint,'_approved_plan',lambda *_:plan)
    monkeypatch.setattr(joint,'_check_record', lambda *_:None)
    def call(prior=None, cfg=CFG,row=ROW,builds=None,rule=RULE):
        return api.advance_joint(row,cfg,dict(joint_api=rule),version_id='206',
                                 builds=[BUILD] if builds is None else builds,prior=prior)
    def done():
        execution.state='DONE'
        execution.started_at=1
        execution.finished_at=2
        execution.case_results=[case]
        execution.case_statuses=[case['status']]
        execution.summary={'total':1,case['status'].lower():1}
    with actor_context(ACTOR):
        yield NS(call=call,run=execution,evidence=evidence,case=case,profile=profile,done=done,
                 dispatch=dispatched,service=service,plan=plan)


def test_roundtrip_exact_originals_and_changed_target_never_resubmits(work):
    pending=work.call()
    assert pending['status']=='api_executing'
    pending=work.call(pending)
    work.done()
    result=work.call(pending)
    assert result['status']=='api_passed'
    assert api.joint_verified(result,**SCOPE)
    assert result['api_cases'][0]['execution_case_id']=='ec1'
    assert 'hidden' not in json.dumps(result)
    for key, value in [('project','other'),('story','12'),('version_id','123'),('app_id','other'),
                       ('builds',[dict(BUILD,build_id='another')])]:
        assert not api.joint_verified(result, **{**SCOPE,key:value})
    assert work.call(result, builds=[dict(BUILD,version_code='42')])['status']!='api_passed'
    work.evidence['assertions']=[]
    assert not api.joint_verified(result, **SCOPE)
    assert work.dispatch==['execution'] and work.service.submit_active_baselines.call_count==1


@pytest.mark.parametrize('builds', [[],[BUILD,BUILD],[dict(BUILD,package='other')],[dict(BUILD,environment='prod')],
                                    [dict(BUILD,version_code='')],[dict(BUILD,source_id='')]])
def test_bad_build_never_submitted(work,builds):
    assert work.call(builds=builds)['status']!='api_passed'
    assert not work.dispatch and not work.service.submit_active_baselines.called


@pytest.mark.parametrize('field,value', [
    ('assertions',[]), ('assertions',[dict(type='status_code',passed=True)]),
    ('failure_category','cleanup'), ('status','FAILED'), ('error_message','cleanup failed'),
    ('trace',[{'phase':'cleanup','status':'FAILED'}]), ('response',{'status_code':503}),
])
def test_weak_or_inconsistent_evidence_cannot_pass(work,field,value):
    pending=work.call()
    work.done()
    work.evidence[field]=value
    result=work.call(pending)
    assert not result['api_evidence_verified'] and result['status']!='api_passed'
    assert not api.joint_verified(result, **SCOPE)


@pytest.mark.parametrize('field,value', [('task_id','unrelated'), ('execution_type','debug'),
                                         ('execution_source','online_debug'),('id','other'),('cancellation_requested',True),
                                         ('state','CANCELLED'),('environment_revision_id','prod'),
                                         ('project_id','another'),('summary',{'total':0}),('source_revision_id','other')])
def test_wrong_execution_is_not_accepted(work,field,value):
    pending=work.call()
    work.done()
    setattr(work.run,field,value)
    result=work.call(pending)
    assert result['status']!='api_passed' and not result['api_evidence_verified']


@pytest.mark.parametrize('change', ['duplicate','wrong_version','wrong_path','wrong_endpoint','bad_role','cleanup','false_assertion'])
def test_wrong_details_are_rejected(work,change):
    pending=work.call()
    work.done()
    if change=='duplicate':
        work.run.case_results*=2
    elif change=='false_assertion':
        work.evidence['assertions'][-1]['passed']=False
    else:
        work.case.update({'wrong_version':{'case_version_id':'other'},'wrong_path':{'path':'/other'},
                          'wrong_endpoint':{'endpoint_id':'other'},'bad_role':{'execution_role':'dependency'},
                          'cleanup':{'failure_category':'cleanup'}}[change])
    assert work.call(pending)['status']!='api_passed'


def test_known_business_failure_stays_failed_without_second_dispatch(work):
    pending=work.call()
    work.case.update(status='FAILED',failure_category='product_assertion')
    work.evidence.update(status='FAILED',failure_category='product_assertion')
    work.evidence['assertions'][-1]['passed']=False
    work.done()
    result=work.call(pending)
    assert result['status']=='api_failed' and result['api_evidence_verified']
    assert work.call(result)['status']=='api_failed'
    assert not api.joint_verified(result,**SCOPE)
    assert work.dispatch==['execution'] and work.service.submit_active_baselines.call_count==1


def test_rule_and_command_drift_do_not_adopt_another_record(work):
    pending=work.call()
    work.done()
    verified=work.call(pending)
    assert api.joint_verified(verified,job_id='job1',policy={'joint_api':RULE},**SCOPE)
    assert not api.joint_verified(verified,job_id='job2',**SCOPE)
    for rule in [dict(RULE,baseline_ids=['new']),dict(RULE,base_url='https://other.example.test'),{}]:
        assert not api.joint_verified(verified,policy=dict(joint_api=rule),**SCOPE)


def test_recheck_after_read_failure_does_not_dispatch(work):
    pending=work.call()
    work.service.get.side_effect=OSError('offline')
    waiting=work.call(pending)
    assert waiting['status']=='api_executing' and waiting['reason']=='api_read_unavailable'
    work.service.get.side_effect=None
    work.done()
    assert work.call(waiting)['status']=='api_passed'
    assert work.dispatch==['execution']


def test_rejected_identity_and_malformed_or_failed_prior_never_dispatch(work):
    for row in (dict(ROW,owner='other'),dict(ROW,config_key='["wrong","app"]')):
        assert work.call(row=row)['status']=='api_coverage_blocked'
    for previous in (dict(status='api_failed'),dict(status='api_executing')):
        assert work.call(previous)['status']=='api_coverage_blocked'
    work.profile.update(status='disabled')
    assert work.call()['status']=='api_coverage_blocked'
    assert not work.dispatch


def test_baseline_reselection_rejects_replacement_before_submit(monkeypatch):
    factory=MagicMock()
    session=factory.return_value.__enter__.return_value
    session.scalars.return_value=['base1']
    monkeypatch.setattr(access,'get_access_profile',lambda actor:dict(status='active',is_superuser=True))
    repo=Mock()
    repo.active_baseline_selection.return_value=NS(version_ids=('v2',),excluded_one_time_count=0)
    monkeypatch.setattr(execution_service,'ExecutionRepository',lambda _:repo)
    service=execution_service.ExecutionService(factory,executor=Mock(),event_stream=Mock())
    service.submit=Mock()
    with pytest.raises(execution_service.ExecutionScopeConflictError):
        service.submit_active_baselines({k:RULE[k] for k in
            ('project_id','source_revision_id','environment_revision_id','baseline_ids')},
            'qa','same-key',expected_version_ids=['v1'],on_created=lambda _:pytest.fail('dispatched'))
    service.submit.assert_not_called()


def test_existing_execution_does_not_send_again(monkeypatch):
    factory=MagicMock()
    service=execution_service.ExecutionService(factory,executor=Mock(),event_stream=Mock())
    request={k:RULE[k] for k in ('project_id','source_revision_id','environment_revision_id')}
    request.update(execution_type='baseline_regression',case_version_ids=['v1'],overrides={})
    old=NS(id='saved',request_snapshot={'fingerprint':execution_service._fingerprint(request)},created_by='qa')
    repo=Mock()
    repo.get_by_idempotency.return_value=old
    monkeypatch.setattr(access,'require_resource',lambda *a:None)
    monkeypatch.setattr(access,'require_execution_environment',lambda *a:None)
    monkeypatch.setattr(access,'get_access_profile',lambda actor:dict(status='active',is_superuser=True))
    monkeypatch.setattr(execution_service,'ExecutionRepository',lambda _:repo)
    service._repository_view=Mock(return_value=old)
    assert service.submit(request,'qa','same-key',on_created=lambda _:pytest.fail('repeat')) is old
    repo.create_execution.assert_not_called()


def _case(path='/balance'):
    return NS(id='v1',app_package='app', request=dict(method='GET', path=path,query={},headers={},body=None),
              processing={},data_rows=[],extractions=[],dependencies=[],
              assertions=[NS(**a,enabled=True) for a in ASSERTS])


@pytest.mark.parametrize('field,value', [
    ('method','POST'), ('path','/orders/cancel'), ('path','/users/delete'), ('path','/submit/../balance'),
    ('path','/users/Delete'), ('service','unapproved'), ('headers',{'X-HTTP-Method-Override':'PUT'}),
    ('query',{'_method':'DELETE'}), ('body',{'who':'other'}),
])
def test_joint_request_must_be_read_only(field,value):
    from task_server.services.requirement_api_joint import readonly_assertions
    case=_case()
    case.request[field]=value
    endpoint=NS(method=case.request['method'],path=case.request['path'],summary='查询')
    with pytest.raises(ValueError):
        readonly_assertions(case,endpoint)


@pytest.mark.parametrize('weak', ['http_only','generic_ok','disabled','empty_schema','setup','cleanup','dependencies'])
def test_joint_baseline_must_have_a_business_assertion_without_side_effects(weak):
    from task_server.services.requirement_api_joint import readonly_assertions
    case=_case()
    if weak in ('http_only','generic_ok'):
        case.assertions=case.assertions[:1 if weak=='http_only' else 2]
    elif weak=='disabled':
        case.assertions[-1].enabled=False
    elif weak=='empty_schema':
        case.assertions[-1]=NS(type='schema',enabled=True,operator='equals',expected={})
    elif weak=='dependencies':
        case.dependencies=['writable']
    else:
        case.processing[weak+'_steps']=[{'method':'POST'}]
    with pytest.raises(ValueError):
        readonly_assertions(case,NS(method='GET',path='/balance',summary='查询'))


@pytest.mark.parametrize('wrong', ['no','code','missing_data','override','write','cleanup'])
def test_executor_checks_the_actual_rendered_get_before_transport(work, wrong):
    from task_server.api_testing.executor import HttpExecutor, HttpResponseData
    from task_server.services.requirement_api_joint import readonly_assertions
    case=_case()
    definitions=readonly_assertions(case,NS(method='GET',path='/balance',summary='查询'))
    assert definitions
    if wrong=='write':
        case.request['method']='POST'
    if wrong=='cleanup':
        case.processing['cleanup_steps']=[{'method':'POST'}]
    runtime=NS(secrets={},headers={'X-Method-Override':'PATCH'} if wrong=='override' else {},
               base_url_for=lambda _:RULE['base_url'],render=lambda value:value)
    executor=HttpExecutor(NS(get_version=lambda _:case),NS(resolve_runtime=lambda *a,**kw:runtime))
    body={'code':400 if wrong=='code' else 0,'data':{} if wrong=='missing_data' else {'balance':19}}
    executor._request=Mock(return_value=HttpResponseData(200,{}, {},json.dumps(body), body,1,
                                                       RULE['base_url']+'/balance'))
    result=executor.execute_case('v1','env-qa',{},joint_read_only=True)
    if wrong in ('write','cleanup','override'):
        executor._request.assert_not_called()
        assert result.status!='PASSED'
        return
    assert executor._request.call_args.kwargs['follow_redirects'] is False
    work.evidence.clear()
    work.evidence.update(result.to_dict())
    work.case.update(status=result.status,failure_category=result.failure_category)
    work.plan[0]['assertions']=definitions
    pending=work.call()
    work.done()
    readback=work.call(pending)
    assert readback['status']==('api_passed' if wrong=='no' else 'api_failed')
    assert readback['api_evidence_verified']


def test_unsubmitted_config_or_permission_error_can_resume_only_for_same_scope(work,monkeypatch):
    missing=work.call(rule={})
    assert missing['status']=='api_scope_unconfigured'
    assert work.call(missing,builds=[dict(BUILD,build_id='different')])['status']=='api_coverage_blocked'
    work.profile.update(status='disabled')
    denied=work.call(missing)
    assert denied['status']=='api_coverage_blocked' and not work.dispatch
    work.profile.update(status='active')
    with monkeypatch.context() as m:
        m.setattr(db,'_session_factory',Mock(side_effect=RuntimeError('offline')))
        unavailable=work.call(denied)
        assert unavailable['reason']=='api_service_unavailable'
    pending=work.call(unavailable)
    assert pending['status']=='api_executing'
    assert work.dispatch==['execution']


def test_previous_missing_config_receipt_without_an_execution_resumes(work):
    pending=work.call({'status':'api_scope_unconfigured'})
    assert pending['status']=='api_executing'
    assert work.dispatch==['execution']


@pytest.fixture
def queued_record(work, monkeypatch):
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker
    from task_server.services import requirement_api_joint as joint

    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(text("""CREATE TABLE api_executions(
            id text primary key, project_id text, created_by text, idempotency_key text,
            execution_type text, state text, started_at datetime, finished_at datetime,
            cancellation_requested_at datetime, updated_at datetime, row_version integer)"""))
        conn.execute(text("""INSERT INTO api_executions VALUES
            ('execution','api-project','qa',:key,'baseline_regression','QUEUED',NULL,NULL,NULL,
             '2000-01-01 00:00:00',1)"""), dict(key=joint._key({'job_id':ROW['id']})))
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(db, '_session_factory', lambda: factory)

    def update(**values):
        from task_server.api_testing.models.execution import ApiExecution
        from datetime import datetime
        values.setdefault('updated_at', datetime(2000, 1, 1))
        with engine.begin() as conn:
            conn.execute(ApiExecution.__table__.update().values(**values))
    yield update
    engine.dispose()


def _missing_callback(work):
    # Crash after INSERT committed, before the callback or command receipt was persisted.
    def existing(request, username, key, *, task, expected_version_ids, on_created):
        work.run.task_id = task["id"]
        return work.run
    work.service.submit_active_baselines.side_effect = existing
    return work.call()


def test_lost_enqueue_recovers_same_execution_once_and_only_from_worker(work, queued_record):
    from datetime import datetime
    pending = _missing_callback(work)
    assert api.joint_result(pending, **SCOPE)["status"] == "api_executing"
    assert work.dispatch == []
    recovered = work.call(pending)
    assert recovered["status"] == "api_executing"
    assert work.dispatch == ["execution"]
    # Even a second worker reading the old receipt cannot immediately republish.
    work.call(pending)
    queued_record(updated_at=datetime(2000, 1, 1))
    work.call(recovered)
    assert work.dispatch == ["execution"]
    assert work.service.submit_active_baselines.call_count == 1


def test_normal_accepted_queue_is_not_redispatched_while_waiting(work, queued_record):
    pending = work.call()
    for _ in range(4):
        pending = work.call(pending)
    assert work.dispatch == ["execution"]
    assert work.service.submit_active_baselines.call_count == 1


def test_retry_throttled_across_workers_after_transport_error(work, queued_record, monkeypatch):
    from datetime import datetime
    pending = _missing_callback(work)
    publish = Mock(side_effect=OSError("lost reply"))
    monkeypatch.setattr(http, "_enqueue_execution", publish)
    delayed = work.call(pending)
    work.call(delayed)
    work.call(pending)
    publish.assert_called_once_with("execution")
    queued_record(updated_at=datetime(2000, 1, 1))
    work.call(delayed)
    assert publish.call_count == 2
    assert work.service.submit_active_baselines.call_count == 1


@pytest.mark.parametrize("change", [
    dict(state="RUNNING"), dict(state="DONE"), dict(created_by="other"), dict(project_id="other"),
    dict(idempotency_key="other"), dict(execution_type="debug"), dict(id="other"),
    dict(started_at=True), dict(finished_at=True), dict(cancellation_requested_at=True), dict(updated_at=True)
])
def test_queue_retry_rechecks_exact_row_and_grace_before_publish(work, queued_record, change):
    from datetime import datetime, timezone
    pending = _missing_callback(work)
    queued_record(**{k:datetime.now(timezone.utc) if v is True else v for k,v in change.items()})
    work.call(pending)
    assert work.dispatch == []


def test_enqueue_error_recovers_only_original_queued_id(work, monkeypatch, queued_record):
    with monkeypatch.context() as m:
        m.setattr(http,'_enqueue_execution',Mock(side_effect=OSError('offline')))
        pending=work.call()
        assert pending['api_execution_id']=='execution' and pending['reason']=='api_queue_retry'
    next_read=work.call(pending)
    assert next_read['status']=='api_executing' and work.dispatch==['execution']
    work.call(next_read)
    work.run.state='RUNNING'
    work.call(pending)
    assert work.dispatch==['execution'] and work.service.submit_active_baselines.call_count==1


def test_malformed_or_failed_prior_remains_blocked_across_ticks(work):
    previous={'status':'api_failed'}
    for _ in range(3):
        previous=work.call(previous)
        assert previous['status']=='api_coverage_blocked'
    assert not work.dispatch


def test_authorization_failure_is_not_a_transient_read(work):
    pending=work.call()
    work.service.get.side_effect=PermissionError('disabled')
    assert work.call(pending)['status']=='api_coverage_blocked'
    assert work.dispatch==['execution']


def test_no_signoff_from_unknown_verification_identity(work):
    pending=work.call()
    work.done()
    result=work.call(pending)
    with actor_context({'kind':'anonymous'}):
        assert not api.joint_verified(result,**SCOPE)


@pytest.mark.parametrize('fault', ['ok','project','scope','environment','production','app','base_url','inactive',
                                  'wrong_endpoint','source','wrong_version','changed_path','non_default','method','missing_assertions'])
def test_real_scope_resolution_on_isolated_baseline_records(monkeypatch,fault):
    from task_server.api_testing.repositories import execution_repository, case_repository
    from task_server.api_testing.services import case_service, environment_service
    from task_server.services.requirement_api_joint import _approved_plan
    factory=MagicMock()
    repo=Mock()
    cases=Mock()
    src=NS(id='src',project_id='api-project',active_revision_id='source-1',status='active')
    env=NS(id='env',name='QA',project_id='api-project',source_id=None,active_revision_id='env-qa',status='active')
    repo.get_source_revision.return_value=NS(source_id=src.id)
    repo.get_source.return_value=src
    repo.get_environment_revision.return_value=NS(environment_id=env.id,name='测试环境')
    repo.get_environment.return_value=env
    baseline=NS(id='base1',status='active',case_id='c1',project_id='api-project',case_version_id='v1',
                environment_revision_id='env-qa')
    cases.get_baseline.return_value=baseline
    endpoint=NS(id='e1',path='/balance',method='GET',summary='积分明细',revision_id='source-1')
    version=NS(id='v1',endpoint_id='e1',case_id='c1',status='draft',version_number=4,priority='P0',
               purpose='积分',request_template={'app_package':'app','request':_case().request},
               dependency_spec={},processing_spec={},validation_summary={},group_name='',created_at=None,updated_at=None)
    parent=NS(id='c1',project_id='api-project',name='积分',origin='manual',endpoint_id='e1',
              status='active',active_version_id='v1')
    rows=[NS(definition=a,assertion_type=a['type'],enabled=True,sequence=i) for i,a in enumerate(ASSERTS)]
    cases.get_data_rows.return_value=[]
    cases.get_extractions.return_value=[]
    cases.get_assertions.return_value=rows
    repo.get_case_versions.return_value={'v1':version}
    repo.get_cases.return_value={'c1':parent}
    repo.get_endpoints.return_value={'e1':endpoint}
    monkeypatch.setattr(execution_repository,'ExecutionRepository',lambda _:repo)
    monkeypatch.setattr(case_repository,'CaseRepository',lambda _:cases)
    monkeypatch.setattr(case_service,'resolve_test_application',lambda *a,**kw:{})
    monkeypatch.setattr(access,'require_execution_environment',lambda *a:None)
    monkeypatch.setattr(access,'require_resource',lambda *a:None)
    monkeypatch.setattr(access,'environment_is_production',lambda *a:fault=='production')
    runtime=NS(base_url_for=lambda name:'https://other.example.test' if fault=='base_url' else RULE['base_url'])
    monkeypatch.setattr(environment_service.EnvironmentService,'resolve_runtime',lambda *a,**kw:runtime)
    if fault=='project': src.project_id='other'
    if fault=='scope': baseline.project_id='other'
    if fault=='environment': baseline.environment_revision_id='other'
    if fault=='app': version.request_template['app_package']='wrong'
    if fault=='inactive': baseline.status='archived'
    if fault=='wrong_endpoint': parent.endpoint_id='other'
    if fault=='source': endpoint.revision_id='other'
    if fault=='wrong_version': parent.active_version_id='v2'
    if fault=='changed_path': endpoint.path='/other'
    if fault=='non_default': version.request_template['request']['service']='external'
    if fault=='method': endpoint.method='POST'
    if fault=='missing_assertions': rows.clear()
    if fault=='ok':
        result=_approved_plan(factory,RULE,'qa',{'app'})
        assert result[0]['case_version_id']=='v1'
        scenario = dict(id='income', title='积分明细', kind='normal', source_ref='P1',
                        precondition='测试账号存在余额', steps=['获取积分明细'], expected='账户余额为 19',
                        baseline_id='base1', assertion_path='$.data.balance')
        bound, = _approved_plan(factory, dict(RULE, scenarios=[scenario]), 'qa', {'app'})
        assert bound['scenarios'] == [scenario] and bound['case_version_id'] == 'v1'
        spec = bound['assertion_specs'][-1]
        assert spec['path'] == scenario['assertion_path'] and spec['operator'] == 'equals'
        assert len(spec['expected_sha256']) == 64 and 'expected' not in spec
        with pytest.raises(ValueError):
            _approved_plan(factory, dict(RULE, scenarios=[dict(scenario, assertion_path='$.data.other')]), 'qa', {'app'})
    else:
        with pytest.raises(ValueError):
            _approved_plan(factory,RULE,'qa',{'app'})


@pytest.mark.parametrize('section,url', [
    ('request','https://other.example.test/balance'),
    ('response','https://api.qa.example.test/other'),
    ('response','https://api.qa.example.test/extra/balance'),
    ('request',''),
])
def test_actual_http_origin_and_route_must_match_catalog(work,section,url):
    pending=work.call()
    work.done()
    work.evidence[section]['url']=url
    assert work.call(pending)['status']!='api_passed'


def test_signed_digest_rechecks_output_rows_and_not_only_verified_flag(work):
    pending=work.call()
    work.done()
    result=work.call(pending)
    assert api.joint_verified(result,**SCOPE)
    result['api_cases'][0]['execution_case_id']='another'
    assert not api.joint_verified(result,**SCOPE)


def test_plan_rejects_empty_or_business_code_only_response_schemas():
    from task_server.services.requirement_api_joint import readonly_assertions
    case=_case()
    for schema in ({'required':['code']},{'properties':{'success':{'const':True}}}):
        case.assertions[-1]=NS(type='schema',enabled=True,operator='equals',expected=schema)
        with pytest.raises(ValueError):
            readonly_assertions(case,NS(method='GET',path='/balance',summary='查询'))


@pytest.mark.parametrize('path', ['$.message', '$.msg', '$.status', '$.status_code'])
def test_metadata_alone_is_not_a_requirement_assertion(path):
    from task_server.services.requirement_api_joint import readonly_assertions
    case = _case()
    case.assertions[-1].path = path
    with pytest.raises(ValueError):
        readonly_assertions(case, NS(method='GET', path='/balance', summary='查询'))


@pytest.fixture
def reward():
    from task_server.services.requirement_api_design import _key
    from task_server.services.requirement_qa_report import _phase
    scenario = dict(title='种草激励同一订单仅入账一次', source_ref='P1', kind='consistency',
                    precondition='已完成种草订单', steps=['查看奖励'], expected='奖励记录为一条')
    item = dict(scenario, id=_key(scenario), assertion_path='$.data.rewardCount', baseline_id='base1',
                status='FAILED', assertion_actual=0, assertion_expected=1, assertion_operator='equals')
    sid, revision = 'a'*64, 'b'*64
    draft = dict(cases=[dict(id='C1', api_scenarios=[scenario], scripts={'android':dict(ready=True, revision=revision)})])
    case = dict(execution_case_id='ec1', status='FAILED', scenarios=[item], assertions_checked=3)
    api_result = dict(status='api_failed', api_evidence_verified=True, api_execution_id='execution',
                      api_job_id='job1', api_cases=[case])
    build = dict(BUILD, source_id=sid)
    batch_id = 'uib_'+'1'*32
    cid = 'req-'+sid[:24]+'-C1-android'
    attempt = dict(case_id=cid, case_revision=revision, platform='android', attempt_id='a1',
                   status='passed', job_id='job', result={})
    snapshot = dict(case_id=cid, case_revision=revision, source_hash=revision,
                    metadata=dict(source_id=sid, design_case='C1', generated_plan='plan'))
    batch = dict(ui_batch_id=batch_id, status='passed', execution_settled=True, owner_user_id='u', app_id='app',
                 selection=dict(expected_build=build), case_attempts=[attempt], snapshots=[snapshot],
                 finished_ns=5000000, report_revision='c'*64, report_status='ready')
    phase = _phase('u','app','android',dict(id='54', package='app.android', version='2.0.6', code='61'),batch,batch_id)
    platform = dict(platform='android', build_id='54', version='2.0.6', version_code='61', package='app.android',
                    smoke=phase, regression=dict(status='not_run'))
    report = dict(platforms=[platform], joint_api=api_result, accepted=False, requirement_id='42',
                  planning_version_id='206', scope=dict(status='confirmed',required_platforms=['android','api'],api='required'))
    run = dict(builds=[build], planning_version_ids=['206'], smoke=[dict(batches=[dict(platform='android',ui_batch_id=batch_id)])])
    def compare():
        from task_server.services.requirement_scenario_matrix import compare
        return compare(report, run, draft, 'u', 'app', lambda identifier: batch)['rows'][0]
    return NS(**locals())


def test_same_material_design_and_attempt_required_before_comparing(reward):
    row = reward.compare()
    assert row['android'] == dict(status='passed',batch_id=reward.batch_id,attempt_id='a1')
    assert row['ios']['status'] == 'not_applicable'
    assert row['api'] == dict(status='failed',execution_id='execution',execution_case_id='ec1',actual=0,expected=1)
    assert row['status'] == 'unverified' and '同一' in row['reason']
    assert not reward.report['accepted']
    reward.report['scope']['required_platforms'].append('ios')
    assert reward.compare()['ios']['status'] == 'not_run'


@pytest.mark.parametrize('change', ['source','revision','duplicate','batch','debug','title','stale','conflict'])
def test_never_join_on_title_or_latest_run(reward,change):
    if change == 'source':
        reward.snapshot['metadata']['source_id']='e'*64
    elif change == 'revision':
        reward.snapshot['case_revision']='d'*64
    elif change == 'duplicate':
        reward.batch['case_attempts'].append(dict(reward.attempt,attempt_id='a2'))
    elif change == 'batch':
        reward.batch['ui_batch_id']='other'
    elif change == 'debug':
        reward.run['api_execution_type']='debug'
    elif change == 'title':
        reward.scenario['source_ref']='P2'
    elif change == 'stale':
        reward.batch['report_revision']='e'*64
    else:
        reward.platform['source_conflict']=True
    row=reward.compare()
    assert row['android']['status']=='unverified' and 'attempt_id' not in row['android']


def test_preflight_is_not_business_failure(reward):
    reward.attempt.update(status='failed', result={'business_executed':False})
    reward.batch.update(status='failed')
    reward.phase.update(status='preflight_blocked')
    assert reward.compare()['android']['status']=='blocked'


@pytest.mark.parametrize('actual,observed,deadline,status', [
    (0, 20, None,'unverified'), (0, 19, 20,'unverified'), (0, 20, 20,'failed'),
    (2, 15, 20,'failed'), (1, 19, 20,'passed'), (True, 20, 20,'unverified')])
def test_reward_settlement_requires_fresh_observation(actual,observed,deadline,status):
    from task_server.services.requirement_scenario_matrix import settlement
    assert settlement(actual,observed,deadline)[0]==status


@pytest.mark.parametrize('actual,observed,match', [
    (0, 19, True), (0, 20, True), (1, 19, True), (2, 19, True), (2, 19, False)])
def test_workbench_replays_same_order_without_submission(reward, work, monkeypatch, actual, observed, match):
    from task_server.api_testing.executor import HttpExecutor, HttpResponseData
    from task_server.services import requirement_api_workbench as wb, requirement_joint, ui_execution_service
    case = _case()
    case.assertions[-1].path = '$.data.rewardCount'
    case.assertions[-1].expected = 1
    fields = dict(accountScopeSha256='4'*64, orderScopeSha256='5'*64, observedAtMs=observed, settlementDeadlineMs=20)
    case.assertions.extend(NS(type='json_path',path='$.data.'+k,operator='greater_than' if k.endswith('Ms') else 'equals',
                              expected=0 if k.endswith('Ms') else v, enabled=True)
                           for k,v in fields.items())
    item = {k:v for k,v in reward.item.items() if k!='status' and (k=='assertion_path' or not k.startswith('assertion_'))}
    rule = dict(RULE, scenarios=[item],material_source_id=reward.sid)
    work.plan[:] = [wb.joint._plan_case('base1',case,NS(id='e1',method='GET',path='/balance'),[item])]
    runtime = NS(secrets={},headers={},base_url_for=lambda _:RULE['base_url'],render=lambda value:value)
    executor = HttpExecutor(NS(get_version=lambda _:case),NS(resolve_runtime=lambda *a,**kw:runtime))
    body = dict(code=0,data=dict(fields,rewardCount=actual))
    executor._request = Mock(return_value=HttpResponseData(200, {}, {},json.dumps(body),body,1,RULE['base_url']+'/balance'))
    execution = executor.execute_case('v1','env-qa',{},joint_read_only=True)
    work.evidence.clear()
    work.evidence.update(execution.to_dict())
    work.case.update(status=execution.status,failure_category=execution.failure_category)
    pending=work.call(rule=rule,builds=reward.run['builds'])
    work.done()
    verified=work.call(pending,rule=rule,builds=reward.run['builds'])
    assert verified['api_evidence_verified']
    reward.run.update(joint_api=verified,joint_required=True)
    reward.report.update(joint_api=requirement_joint.public_result(verified,details=True))
    reward.attempt['result'].update(account_scope_sha256='4'*64,order_scope_sha256=('5' if match else '6')*64)
    monkeypatch.setattr(wb.jobs,'read',lambda *_,include_story=False:dict(qa_report=deepcopy(reward.report)))
    monkeypatch.setattr(wb.jobs.designs.identity,'get_access_profile',lambda _:work.profile)
    monkeypatch.setattr(wb,'_exact_command',lambda *_:(dict(ROW,intent='run_tests'),reward.run))
    monkeypatch.setattr(wb,'_policy',lambda *_:dict(joint_api=rule))
    monkeypatch.setattr(wb,'_design',lambda *_:(dict(id=reward.sid,clauses=[dict(id='P1')]),reward.draft))
    monkeypatch.setattr(ui_execution_service,'get_ui_batch',lambda *_:reward.batch)
    value = wb.command_view('u','qa','report')['qa_report']
    row,=value['scenario_matrix']['rows']
    assert row['status']=='unverified', row  # Self-reported UI digests cannot prove an order.
    assert row['api']['status']==('passed' if actual==1 else 'failed')
    assert not value['joint_api']['api_cases'][0]['defect_eligible']
    assert row['android']['attempt_id']=='a1'
    assert '4'*64 not in json.dumps(value) and '5'*64 not in json.dumps(value)
    assert not value['accepted'] and work.dispatch==['execution']
    monkeypatch.setattr(wb.joint,'_check_record',Mock(side_effect=PermissionError()))
    denied = wb.command_view('u','qa','report')['qa_report']
    assert 'ec1' not in str(denied) and '种草' not in str(denied)
    work.profile.update(is_superuser=False,permissions=[])
    hidden=wb.command_view('u','qa','report')['qa_report']
    assert 'scenario_matrix' not in hidden and work.dispatch==['execution']


def test_empty_platform_slot_is_not_run_and_blocked_scope_is_not_a_test(reward):
    from task_server.services.requirement_scenario_matrix import unavailable
    reward.report['scope']['required_platforms'].append('ios')
    reward.report['platforms'].append(dict(platform='ios', build_id=None, smoke=dict(status='not_run'),
                                          regression=dict(status='not_run')))
    assert reward.compare()['ios']==dict(status='not_run')
    assert unavailable(dict(joint_api=dict(status='api_scope_unconfigured')))['counts']['blocked']==1


def test_missing_permission_does_not_expose_saved_api_cases(reward,monkeypatch):
    from task_server.services import requirement_api_workbench as wb
    monkeypatch.setattr(wb.jobs,'read',lambda *_,include_story=False:dict(qa_report=reward.report))
    monkeypatch.setattr(wb.jobs.designs.identity,'get_access_profile',lambda _:dict(user_id='u',permissions=[]))
    assert 'ec1' not in str(wb.command_view('u','qa','report'))


def test_explicit_production_selection_never_launches_qa_joint(work):
    result = work.call(row=dict(ROW, result=json.dumps({"selection": {"test_environment": "production"}})))
    assert result['status'] == 'api_scope_unconfigured'
    assert result['reason'] == 'test_environment_mismatch'
    assert not work.dispatch
