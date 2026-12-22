"""Design and execution of the same approved API scenarios, without network access."""
import copy
import json

import pytest

from task_server.services import requirement_design_model as model, requirement_joint as joint

SOURCE = 'a' * 64
JOB = 'f' * 64
SCENARIO = dict(source_ref='P1', kind='boundary', title='积分恰好达到门槛', precondition='测试账号的可用积分为100',
                steps=['查询兑换资格'], expected='该奖励可兑换')
MATERIAL = dict(id=SOURCE, title='奖励兑换', version='rev', app='app', clauses=[
    dict(id='P1', text='满100积分才可兑换'), dict(id='P2', text='不重复扣减')], prototypes=[])
RULE = dict(planning_version_id='206', project_id='api', source_revision_id='src', environment_revision_id='env',
            base_url='https://qa.invalid', material_source_id=SOURCE, baseline_ids=['base'])


def design_item(**kw):
    return dict(SCENARIO, **kw)


def proposed(*items):
    return dict(points=[dict(id='T1', title='积分', expected='显示资格', refs=['P1'])],
                cases=[dict(id='C1', title='展示兑换资格', precondition='积分100', point_ids=['T1'],
                            steps=['打开兑换页'], expected='显示可兑换', api_scenarios=list(items))], questions=[])


def test_skill_produces_linked_api_scenarios_alongside_existing_mobile_cases(monkeypatch, tmp_path):
    prompts = []
    draft = proposed(SCENARIO, design_item(title='积分不足', precondition='可用99积分', expected='不可兑换'))
    def call(*args, **kwargs):
        prompts.append(kwargs['system_prompt'])
        return draft, {}, 'run1'
    monkeypatch.setattr(model, '_call', call)
    result = model.generate(dict(MATERIAL, clauses=MATERIAL['clauses'][:1]), tmp_path)
    assert len(result['cases']) == 1
    assert len(result['cases'][0]['api_scenarios']) == 2
    assert 'api_scenarios' in prompts[0] and '幂等' in prompts[0]
    assert result['evidence']['prompt_version'] == 'requirement-design.zh.v22'


@pytest.mark.parametrize('item', [dict(SCENARIO, source_ref='P2'), dict(SCENARIO, source_ref='V1'),
    dict(SCENARIO, expected='符合预期'), dict(SCENARIO, expected='token=private'),
    dict(SCENARIO, path='/made-up'), dict(SCENARIO, steps=[]), dict(SCENARIO, status='PASSED')])
def test_model_cannot_invent_binding_or_use_an_unrelated_source(item):
    with pytest.raises(ValueError):
        model._validated_draft(proposed(item), {'P1':{}, 'P2':{}, 'V1':{}})


def test_legacy_plans_are_visible_but_cannot_start_an_unmapped_new_run():
    from task_server.services import requirement_api_design as api
    assert api.review(MATERIAL, proposed(SCENARIO), RULE)['reason'] == 'api_scenarios_required'
    assert api.review(MATERIAL, proposed(SCENARIO), {**RULE,'applicable':False})['reason']
    assert api.review(MATERIAL, proposed(), {'applicable':False,'reason':'仅调整图标'})['reason'] == ''


def test_a_single_passed_case_must_not_mask_another_unbound_boundary():
    from task_server.services import requirement_api_design as api
    draft = proposed(SCENARIO, design_item(title='积分不足', precondition='可用99积分', expected='不可兑换'))
    items = api.review(MATERIAL, draft, RULE)['items']
    assert len(items) == 2 and all(i['status']=='unmapped' for i in items)
    bound = [dict({k:v for k,v in i.items() if k!='status'}, baseline_id='base', assertion_path=f'$.data.rule{n}')
             for n,i in enumerate(items)]
    one = api.review(MATERIAL, draft, dict(RULE,scenarios=bound[:1]))
    assert [i['status'] for i in one['items']] == ['mapped','unmapped']
    assert one['gaps'] and one['reason']=='api_scenarios_mismatch'
    complete = api.review(MATERIAL, draft, dict(RULE,scenarios=bound))
    assert not complete['gaps'] and not complete['reason']
    assert all(i['status']=='mapped' for i in complete['items'])
    for change in [dict(material_source_id='b'*64),dict(scenarios=[dict(bound[0],source_ref='P5'),bound[1]]),
                   dict(scenarios=[dict(bound[0],expected='无条件成功'),bound[1]])]:
        assert api.review(MATERIAL,draft,{**RULE,'scenarios':bound,**change})['reason']=='api_scenarios_mismatch'


def test_case_declared_api_without_explicit_scenarios_still_requires_binding():
    from task_server.services import requirement_api_design as api
    case = proposed()
    case['cases'][0].update(plan={'kind':'api'},source_refs=['P1'])
    result = api.review(MATERIAL,case,RULE)
    assert len(result['items']) == 1 and result['items'][0]['expected']=='显示可兑换'


def test_old_unmapped_policy_cannot_dispatch_a_new_requirement_api_job(monkeypatch):
    from task_server.services import requirement_api_command as command
    monkeypatch.setattr(command,'advance_joint',lambda *a,**k: pytest.fail('unverified dispatch'))
    result = joint.dispatch({}, {}, {'joint_api':RULE}, '206', [], None, MATERIAL, proposed(SCENARIO))
    assert result['reason']=='api_scenarios_required' and not result['api_evidence_verified']


def test_scope_readback_respects_visibility():
    item = dict(api_scenario_coverage={'total':1},api_cases=[dict(scenarios=[SCENARIO])],api_target=dict(job_id=JOB))
    visible = joint.public_result(item, details=True)
    assert visible['api_job_id']==JOB and visible['api_scenario_coverage']=={'total':1}
    assert joint.public_result(item)=={}
    assert 'api_design' not in joint.display(dict(api_design=dict(items=[SCENARIO])),details=False)


def test_signed_api_coverage_cannot_be_replaced_by_passing_status_alone():
    policy=dict(joint_api=dict(RULE,scenarios=[dict(SCENARIO, id='check',baseline_id='base',assertion_path='$.data.balance')]))
    result=dict(status='api_passed',api_evidence_verified=True)
    assert joint.gate(result,policy,'206')=='joint_api_blocked'
    result['api_scenario_coverage']=dict(total=1, passed=1, failed=0, unverified=0)
    assert joint.gate(result,policy,'206')=='joint_api_blocked'
    result['api_cases']=[dict(status='PASSED',scenarios=[dict(policy['joint_api']['scenarios'][0],status='PASSED')])]
    assert joint.gate(result,policy,'206') is None
    wrong_count = dict(result['api_scenario_coverage'], total=True)
    assert joint.gate(dict(result,api_scenario_coverage=wrong_count),policy,'206')=='joint_api_blocked'
    for extra in (None, dict(status='FAILED'), dict(status='PASSED',scenarios=[{}])):
        assert joint.gate(dict(result,api_cases=result['api_cases']+[extra]),policy,'206')=='joint_api_blocked'
    result['api_cases'][0]['scenarios'][0]['status']='UNVERIFIED'
    assert joint.gate(result,policy,'206')=='joint_api_blocked'


def test_scope_check_for_new_preview_requires_mapped_design():
    assert joint.preview_scope(dict(joint_api=RULE), '206')=='unknown'
    selected=dict(RULE,scenarios=[dict(SCENARIO,id='check',baseline_id='base',assertion_path='$.data.balance')])
    assert joint.preview_scope(dict(joint_api=selected),'206')=='required'


def test_missing_skill_cannot_silently_drop_the_api_design(monkeypatch,tmp_path):
    from task_server.services import ai_skill_service
    monkeypatch.setattr(ai_skill_service,'load_ai_skill_prompt',lambda key: '' if key=='workbench_api_design' else 'ok')
    monkeypatch.setattr(model,'_call',lambda *a,**k:(proposed(SCENARIO),{},'x'))
    with pytest.raises(ValueError, match='api_design_skill_unavailable'):
        model.generate(MATERIAL,tmp_path)
