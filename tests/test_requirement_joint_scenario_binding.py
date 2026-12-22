"""Offline receipt validation: two cases can legitimately share the same endpoint."""
from copy import deepcopy

import pytest

from task_server.services import requirement_api_joint as api, requirement_joint as joint
from test_requirement_api_joint import BUILD, CFG, ROW, SCOPE, work
from test_requirement_api_scenarios import _prepare
from test_requirement_joint_api_tickets import flow, story
from test_requirement_joint_pilot import register, legacy


@pytest.fixture
def paired(work):
    # The real executor has already checked two fields on GET /balance.
    # Give each check its own reviewed baseline and version of the test case.
    rule, pending = _prepare(work)
    rule = deepcopy(rule)
    rule['baseline_ids'].append('base2')
    rule['scenarios'][1]['baseline_id'] = 'base2'
    template, = pending['api_plan']
    plan = [dict(template, baseline_id=row['baseline_id'], case_version_id='v'+str(i), scenarios=[row])
            for i, row in enumerate(rule['scenarios'], 1)]
    pending.update(api_plan=plan, api_scope=api._scope(rule))
    work.run.task_id = api._binding(pending)
    cases = {f'ec{i}': dict(work.case, execution_case_id=f'ec{i}', case_version_id=f'v{i}') for i in (2, 1)}
    work.run.case_results = list(cases.values())
    work.run.case_statuses = ['PASSED', 'PASSED']
    work.run.summary = dict(total=2, passed=2)
    work.service.get_case_result.side_effect = lambda run, cid: dict(
        cases[cid], sanitized_result=work.evidence, evidence_loaded=True)
    result = work.call(pending, rule=rule)
    assert result['status'] == 'api_passed' and len(result['api_cases']) == 2
    assert joint.gate(result, {'joint_api': rule}, '206') is None
    return deepcopy(result), {'joint_api': deepcopy(rule)}


@pytest.mark.parametrize('fault', [
    'scenario_swap', 'version_swap', 'endpoint', 'path', 'duplicate_case', 'duplicate_version',
    'no_case', 'no_version', 'no_plan', 'no_assertions', 'wrong_count', 'debug', 'missing_scope',
    'same_plan_twice', 'wrong_baseline', 'wrong_path', 'missing_spec', 'missing_operand',
    'failed_check', 'policy_removed', 'version_drift', 'wrong_plan_version', 'target_without_job',
    'no_summary_or_policy', 'no_context', 'empty_builds', 'wrong_run',
])
def test_unchanged_scenario_totals_do_not_authorize_the_wrong_cases(work, paired, fault):
    result, policy = paired
    a, b = result['api_cases']
    plan, other = result['api_plan']
    if fault == 'scenario_swap':
        a['scenarios'], b['scenarios'] = b['scenarios'], a['scenarios']
    if fault == 'version_swap':
        a['case_version_id'], b['case_version_id'] = b['case_version_id'], a['case_version_id']
    if fault == 'endpoint':
        a['endpoint_id'] = 'other'
    if fault == 'path':
        a['path'] = '/other'
    if fault == 'duplicate_case':
        a['execution_case_id'] = b['execution_case_id']
    if fault == 'duplicate_version':
        a['case_version_id'] = b['case_version_id']
    if fault == 'no_case':
        del a['execution_case_id']
    if fault == 'no_version':
        del a['case_version_id']
    if fault == 'no_plan':
        del result['api_plan']
    if fault == 'no_assertions':
        del a['assertions_checked']
    if fault == 'wrong_count':
        a['assertions_checked'] -= 1
    if fault == 'debug':
        result.update(api_execution_type='debug', api_execution_source='online_debug')
    if fault == 'missing_scope':
        del result['api_scope']
    if fault == 'same_plan_twice':
        result['api_plan'][1] = plan
    if fault == 'wrong_baseline':
        plan['baseline_id'] = other['baseline_id']
    if fault == 'wrong_path':
        plan['assertion_specs'][2]['path'] = '$.data.other'
    if fault == 'missing_spec':
        del plan['assertion_specs']
    if fault == 'missing_operand':
        del plan['assertion_specs'][2]['expected_sha256']
    if fault == 'failed_check':
        a['failed_scenario_ids'] = [a['scenarios'][0]['id']]
    if fault == 'policy_removed':
        del policy['joint_api']['scenarios']
    if fault == 'version_drift':
        policy['joint_api']['planning_version_id'] = '208'
    if fault == 'wrong_plan_version':
        plan['case_version_id'] = 'unrelated'
    if fault == 'target_without_job':
        del result['api_target']['job_id']
    if fault == 'no_summary_or_policy':
        del policy['joint_api']['scenarios']
        del result['api_scenario_coverage']
    if fault == 'no_context':
        del result['api_scope']['project_id']
    if fault == 'empty_builds':
        result['api_target']['builds'] = []
    if fault == 'wrong_run':
        result['api_execution_id'] = 'unrelated-run'
        assert result['api_queue_confirmed_id'] != result['api_execution_id']
    if fault == 'no_summary_or_policy':
        assert result['api_scope']['scenarios_sha256']
    else:
        assert result['api_scenario_coverage'] == dict(total=2, passed=2, failed=0, unverified=0)
    assert joint.gate(result, policy, '206') == 'joint_api_blocked'
    assert work.dispatch == ['execution']


@pytest.mark.parametrize('fault', ['scenario_swap', 'no_case', 'float_count', 'boolean_operand'])
def test_terminal_receipt_drift_is_not_replaced_with_a_new_pass(work, paired, fault):
    result, policy = paired
    a, b = result['api_cases']
    if fault == 'scenario_swap':
        a['scenarios'], b['scenarios'] = b['scenarios'], a['scenarios']
    if fault == 'no_case':
        del b['execution_case_id']
    if fault == 'float_count':
        a['assertions_checked'] = float(a['assertions_checked'])
    if fault == 'boolean_operand':
        a['defect_eligible'] = 0
    checked = api.joint_result(result, policy=policy, job_id=ROW['id'], **SCOPE)
    assert checked['status'] == 'api_coverage_blocked' and not checked['api_evidence_verified']
    assert not checked['api_cases'] and 'api_scenario_coverage' not in checked
    assert work.call(checked, rule=policy['joint_api'])['status'] == 'api_coverage_blocked'
    assert not api.joint_verified(result, policy=policy, job_id=ROW['id'], **SCOPE)
    report = joint.evaluate(dict(accepted=True), dict(joint_api=result, builds=[BUILD]), CFG, policy, '42', '206', ROW['id'])
    assert report['accepted'] is False and work.dispatch == ['execution']


def test_correct_formal_results_do_not_depend_on_the_case_return_order(paired, work):
    result, policy = paired
    assert [c['case_version_id'] for c in result['api_cases']] == ['v2', 'v1']
    work.run.case_results.reverse()
    assert api.joint_verified(result, policy=policy, job_id=ROW['id'], **SCOPE)
    assert joint.evaluate(dict(accepted=True), dict(joint_api=result, builds=[BUILD]),
                          CFG, policy, '42', '206', ROW['id'])['accepted']
    assert work.dispatch == ['execution']


def test_exact_pilot_can_only_display_mappings_and_never_unlock_execution(story):
    assert 'pilot_only' not in story.call('read')[1]['api_design']
    policy = register(story)
    legacy(story)
    code, response = story.call('read')
    assert code == 200 and response['api_design']['pilot_only'] is True
    assert len(response['api_design']['items']) == 2 and response['api_design']['gaps']
    assert not response.get('joint_api')
    assert joint.gate(dict(status='api_passed', api_evidence_verified=True), policy, '206') == 'joint_api_blocked'
    assert story.call()[0] in (400,403)
    story.flow.profile['permissions'].remove('api.view')
    assert 'api_design' not in story.call('read')[1]
    assert len(story.work.dispatch) == 1 and not story.flow.remote.calls
