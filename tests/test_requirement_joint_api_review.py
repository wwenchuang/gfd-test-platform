"""Offline joint audit and repair checks. Suggested evidence never awards coverage."""
from copy import deepcopy
import json

import pytest

from task_server.services import requirement_design_model as model


RULE = dict(id='P2-6', source='P2', kind='text', domain='app',
            text='服务端按 2.0.4.x 分流，低于门槛下发旧指令，达到或超过门槛下发新指令')


def sample():
    def branch(guard, command):
        return dict(source_ref='P2', kind='normal', title='查看下发指令',
                    precondition=f'固件版本 {guard} 2.0.4.x', steps=['点击测试', '读取 App 到设备的指令日志'],
                    expected=f'下发{command}指令')
    return dict(id='Batch2C5', source_refs=['P2'], title='正常发起测试', precondition='设备空闲',
                steps=['点击测试'], expected='按钮变为测试中', plan=dict(kind='ui'),
                api_scenarios=[branch('<', '旧'), branch('>=', '新')])


def audit(monkeypatch, case, *, linked=False, disputed=False, rule=RULE):
    sent = []
    def call(_, content, *, system_prompt):
        sent.append((system_prompt, json.loads(content[-1]['text'])))
        links = [case['id']] if linked else []
        issues = {case['id']: ['包含无依据的断言']} if disputed else {}
        return dict(coverage={rule['id']: links}, unsupported=issues), {}, 'audit'
    monkeypatch.setattr(model, '_call', call)
    result = dict(checks={}, coverage=dict(requirements=[]), cases=[case], questions=[])
    original = deepcopy(case)
    receipt = model._audit_embedded_prd(result, [rule], 'offline', [])
    assert result['cases'] == [original]
    assert receipt['completed'] and len(sent) == 1
    return result, receipt, sent[0]


def test_audit_indexes_both_api_branches_without_awarding_a_ui_link(monkeypatch):
    result, receipt, (prompt, body) = audit(monkeypatch, sample())
    reviewed = body['cases'][0]
    assert reviewed['api_scenarios'] == sample()['api_scenarios']
    assert reviewed['api_review_groups'][0]['scenario_numbers'] == [1, 2]
    assert '父用例' in prompt and '服务端' in prompt
    assert receipt['uncovered_rule_ids'] == ['P2-6']
    row = result['coverage']['requirements'][0]
    assert row['case_ids'] == [] and row['text'] == RULE['text']
    assert 'Batch2C5' in row['subject'] and '服务端' in row['subject']
    assert receipt['api_evidence_gaps']['P2-6']['candidates'] == {'Batch2C5': [1, 2]}


@pytest.mark.parametrize('problem', ['different_source', 'other_version', 'only_status', 'no_parent_ref'])
def test_do_not_offer_unrelated_or_unusable_scenarios(monkeypatch, problem):
    case = sample()
    if problem == 'no_parent_ref':
        case['source_refs'] = ['P8']
    for item in case['api_scenarios']:
        if problem == 'different_source':
            item['source_ref'] = 'P9'
        elif problem == 'other_version':
            item['precondition'] = '固件版本 2.0.4.x1'
        elif problem == 'only_status':
            item['expected'] = 'HTTP 200'
    _, receipt, _ = audit(monkeypatch, case)
    assert 'api_evidence_gaps' not in receipt
    assert receipt['uncovered_rule_ids'] == ['P2-6']


def test_joint_link_needs_independent_review_and_no_objections(monkeypatch):
    case = sample()
    for item in case['api_scenarios']:
        item['steps'].append('按任务编号核对服务端命中的配置和指令')
    approved, receipt, _ = audit(monkeypatch, case, linked=True)
    assert 'api_evidence_gaps' not in receipt
    assert approved['coverage']['requirements'][0]['case_ids'] == [case['id']]
    blocked, receipt, _ = audit(monkeypatch, case, linked=True, disputed=True)
    assert case['id'] in receipt['unsupported_cases']
    assert blocked['coverage']['requirements'][0]['case_ids'] == []
    assert 'api_evidence_gaps' not in receipt


def test_repair_receives_only_verified_inputs_and_the_missing_decision(monkeypatch):
    case = sample()
    _, receipt, _ = audit(monkeypatch, case)
    case['point_ids'] = ['T1']
    case['api_scenarios'].insert(0, dict(case['api_scenarios'][0], expected='HTTP 200'))
    case['api_scenarios'].append(dict(case['api_scenarios'][1], source_ref='P3'))
    draft = dict(points=[dict(id='T1', refs=['P2', 'P3'])], cases=[case], questions=[])
    sent = []

    def repair(_, content, *, system_prompt):
        sent.append(json.loads(content[-1]['text']))
        return dict(checks=[dict(rule_ids=['P2-6'], replaces=[], title='核对版本规则',
                                 precondition='两种版本样本，含临界值',
                                 steps=['按请求核对服务端指令与客户端指令'],
                                 expected='临界值及以上返回新指令，较低版本返回旧指令',
                                 evidence='同一请求的配置记录和客户端日志')], questions=[]), {}, 'repair'

    monkeypatch.setattr(model, '_call', repair)
    proposal = model._repair_embedded_prd(draft, [RULE], receipt, 'offline')
    assert '服务端' in sent[0]['api_evidence_gaps']['P2-6']
    evidence = sent[0]['existing_api_scenarios']['Batch2C5']
    assert [item['scenario'] for item in evidence] == sample()['api_scenarios']
    assert len(proposal['cases']) == 2
    assert receipt['uncovered_rule_ids'] == ['P2-6']


def test_unapproved_read_remains_a_gap_even_with_scenarios(monkeypatch):
    case = sample()
    case['api_scenarios'] = [dict(case['api_scenarios'][0], title='核对本周订单数量', precondition='本周有已完成订单',
                                  steps=['查看用户本周支付订单记录'], expected='返回两条已支付订单')]
    query = dict(RULE, text='按用户查询本周订单总数')
    result, receipt, _ = audit(monkeypatch, case, rule=query)
    model._record_api_gaps(result, dict(unbound=set(), reads={'P2'}, targets={'P2-6': 'P2'}), audit=receipt)
    assert receipt['uncovered_rule_ids'] == ['P2-6']
    assert '同来源' in result['questions'][0]
    assert result['checks']['partial']


def test_decimal_measurements_are_not_version_branches(monkeypatch):
    case = sample()
    case['api_scenarios'][0]['precondition'] = '样本距离 2.50 mm'
    rule = dict(RULE, text='移动 2.50 mm 后显示位置')
    _, receipt, _ = audit(monkeypatch, case, rule=rule)
    assert not receipt.get('api_evidence_gaps')
