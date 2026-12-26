"""Offline checks for a receipt bound to one workbench debug execution."""
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID
import json

import pytest

from task_server.api_testing import db, http
from task_server.api_testing.services import execution_service
from task_server.services import requirement_api_command as command, my_test_versions


def uid(index):
    return str(UUID(int=index))


PATHS = {'/balance': 'balance', '/ledger': 'ledger'}
ENDPOINTS = {p: uid(i+10) for i, p in enumerate(PATHS)}
VERSIONS = {p: uid(i+20) for i, p in enumerate(PATHS)}


@pytest.fixture
def receipt(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail('No generation, service/database calls or submission during receipt validation')

    service = Mock()
    service.submit.side_effect = unexpected
    monkeypatch.setattr(db, '_session_factory', lambda: unexpected)
    monkeypatch.setattr(http, '_enqueue_execution', unexpected)
    monkeypatch.setattr(execution_service, 'ExecutionService', lambda _: service)
    prior = dict(api_execution_id=uid(1), api_case_count=2, api_scope=[uid(2), uid(3), uid(4), ENDPOINTS.copy()],
                 api_case_versions=VERSIONS.copy())
    rows = [dict(path=p, method='GET', execution_role='requested', endpoint_id=ENDPOINTS[p], status='PASSED',
                 execution_case_id=uid(i+30), case_version_id=VERSIONS[p], case_name=p, sanitized_result={'private':1})
            for i,p in enumerate(PATHS)]
    run = SimpleNamespace(id=uid(1), project_id=uid(2), source_revision_id=uid(3), environment_revision_id=uid(4),
                          execution_type='debug', execution_source='online_debug', task_id=None, state='DONE',
                          cancellation_requested=False, finished_at=1, case_results=rows,
                          case_statuses=('PASSED','PASSED'), summary={'total':2, 'passed':2})
    service.get.return_value = run

    def read():
        result = command.advance({'story':'42','result':json.dumps(prior)}, {'username':'fixture'},
                                 {'api_test':{'paths':PATHS}}, story_reader=unexpected)
        service.get.assert_called_once_with(uid(1), include_evidence=False)
        return result
    return prior, run, read


@pytest.mark.parametrize('attr,value', [
    ('method','POST'), ('execution_role','dependency'), ('case_version_id',uid(82)),
    ('execution_case_id',uid(31)), ('case_version_id',uid(21)), ('endpoint_id',uid(11)), ('path','/ledger'),
])
def test_case_must_be_unique_and_match_frozen_plan(receipt,attr,value):
    _, run, read = receipt
    run.case_results[0][attr] = value
    result = read()
    assert result['status'] != 'api_passed' and not result['api_evidence_verified']
    assert not result['api_cases']


@pytest.mark.parametrize('attr,value', [
    ('execution_source','scheduled_job'), ('execution_type','regression'), ('cancellation_requested',True),
    ('state','CANCELLED'), ('state','RUNNING'), ('summary',{'total':2,'passed':1,'failed':1}),
    ('project_id',uid(88)), ('case_statuses',('FAILED','PASSED')),
    ('case_results',None), ('case_statuses',None), ('case_statuses',([],[])),
    ('summary',{'total':2,'passed':2.0}),
])
def test_mismatched_execution_is_not_evidence(receipt,attr,value):
    _, run, read = receipt
    setattr(run,attr,value)
    result = read()
    assert result['status'] != 'api_passed' and not result['api_evidence_verified']
    assert not result['api_cases']


@pytest.mark.parametrize('attr,value', [('api_scope',None), ('api_scope',[]), ('api_case_count',1),
                                        ('api_case_versions',{}),('api_case_versions',None)])
def test_incomplete_scope_cannot_sign_off(receipt,attr,value):
    prior, _, read = receipt
    prior[attr] = value
    assert read()['status'] != 'api_passed'


def test_debug_result_keeps_origin_and_specific_evidence_but_no_raw_response(receipt):
    prior,run,read = receipt
    run.case_results.reverse()
    result = read()
    assert result['status']=='api_passed' and result['api_evidence_verified'] is True
    data = {**prior, **result}
    public = my_test_versions.summarize_command(data,include_api=True)
    assert public['api_execution_type']=='debug' and public['api_execution_source']=='online_debug'
    assert public['api_evidence_verified'] is True
    assert {c['execution_case_id'] for c in public['api_cases']} == {uid(30),uid(31)}
    assert 'private' not in json.dumps(public)
    assert not any(k.startswith('api_') for k in my_test_versions.summarize_command(data))


def test_checked_failure_is_distinct_from_wrong_scope(receipt):
    _,run,read = receipt
    run.case_results[0]['status']='FAILED'
    run.case_statuses=('FAILED','PASSED')
    run.summary={'total':2,'passed':1,'failed':1}
    result=read()
    assert result['status']=='api_failed' and result['api_evidence_verified'] is True
    assert result['api_cases'][0]['execution_case_id']==uid(30)


def test_scenario_details_are_not_in_unprivileged_workbench_payload():
    from task_server.services.requirement_joint import display
    report = dict(joint_api=dict(status='api_failed'), scenario_matrix={'rows':[{'title':'private'}]})
    assert 'private' not in str(display(dict(qa_report=report)))
    assert 'private' in str(display(dict(qa_report=report), details=True))


@pytest.mark.parametrize('declaration',[{'requires_same_order': True}, {'title':'同一订单只能入账一次'},
                                        {'expected':'同单奖励仅发一次'}])
def test_same_order_is_not_authorized_by_api_alone(declaration):
    from task_server.services import requirement_joint as controller, requirement_qa_report as qa
    scenario = dict(id='reward',status='PASSED',**declaration)
    case = dict(execution_case_id='c1',status='PASSED',assertions_checked=3,scenarios=[scenario])
    result = dict(status='api_passed',api_execution_id='run',api_job_id='job',api_evidence_verified=True,
                  api_cases=[case],api_scenario_coverage=dict(total=1,passed=1,failed=0,unverified=0))
    scope=dict(status='confirmed',api='required')
    assert not qa._api_ready(scope,result)
    assert controller.gate(result,{},'v')=='joint_api_blocked'
    scenario.update(status='FAILED')
    case.update(status='FAILED',defect_eligible=True,failed_scenario_ids=['reward'])
    result.update(status='api_failed')
    visible=controller.public_result(result,details=True)
    assert visible['same_order_unverified'] is True
    assert not visible['api_cases'][0]['defect_eligible']
    assert visible['api_cases'][0]['scenarios'][0]['status']=='FAILED'
    assert case['defect_eligible'] is True
