"""The workbench repair path must preserve the same read evidence as generation."""
import json
from copy import deepcopy

import pytest

from task_server.services import requirement_design_revision as revision


def _review(monkeypatch, scenario, *, timeout=False, drop_api=None):
    text = '进入订单页，查询当前用户的订单列表并展示当前账号的订单'
    source = dict(title='订单记录', app='example', version='2', id='a'*64, prototypes=[],
                  clauses=[dict(id='P1', text=text)], requirement_ref=dict(requirement_id='12'),
                  material_scope='refreshed')
    case = dict(id='C1', title='核对订单', point_ids=['T1'], precondition='两账号都有订单',
                steps=['登录第一个账号，打开订单记录'], expected='只显示当前账号的订单')
    if scenario:
        case['api_scenarios'] = [dict(kind='normal', source_ref='P1', title='查询订单',
                                      precondition='两账号都有订单', steps=['按当前用户查询订单列表'],
                                      expected='订单列表仅包含当前用户的订单，与原始订单逐项一致')]
    proposal = dict(parent='a'*32, parent_digest='0'*64, references=[],
                    source_review=dict(links={'P1.1':['P1-1']}, added=[], decisions={}),
                    rules=[dict(id='P1-1', source='P1', text=text)],
                    draft=dict(cases=[case], questions=[], points=[
                        dict(id='T1', title='核对订单', refs=['P1'], expected=case['expected'])]))
    manifest = {'P1':dict(kind='clause', sha256='b'*64)}
    if drop_api is not None:
        second = '选择退款分组，展示当前用户已退款的订单'
        source['clauses'].append(dict(id='P2', text=second))
        proposal['rules'].append(dict(id='P2-1', source='P2', text=second))
        proposal['source_review']['links']['P2.1'] = ['P2-1']
        manifest['P2'] = dict(kind='clause', sha256='a'*64)
        def repair(draft, *args, **kwargs):
            patched = deepcopy(draft)
            if drop_api:
                patched['cases'][0].pop('api_scenarios')
            patched['points'].append(dict(id='T2', title='退款分组', refs=['P2'], expected=second))
            patched['cases'].append(dict(id='C2', title='退款分组', point_ids=['T2'],
                                         precondition='有退款记录', steps=['选择退款分组'], expected=second))
            return patched
        monkeypatch.setattr(revision.model, '_repair_embedded_prd', repair)
    original = deepcopy(proposal)
    audits = []
    def audit(*args, **kwargs):
        if timeout:
            raise TimeoutError()
        links = {'P1-1':['C1']}
        if drop_api is not None:
            links['P2-1'] = ['C2'] if audits else []
        audits.append(links)
        return dict(coverage=links, unsupported={}), {}, 'offline'
    monkeypatch.setattr(revision.model, '_call', audit)
    result = revision.compile_review(source, proposal, [dict(type='text', text=json.dumps(source))],
                                     manifest, 'd'*64)
    assert proposal == original
    return result


@pytest.mark.parametrize('scenario,timeout', [(False,False), (True,False), (False,True), (True,True)])
def test_mobile_revision_checks_read_scenarios_and_distinguishes_unverified_bindings(
        monkeypatch, scenario, timeout):
    result = _review(monkeypatch, scenario, timeout=timeout)
    audit = result['evidence']['embedded_prd_audit']
    assert audit['completed'] is not timeout
    assert any('只读接口场景' in q for q in result['questions']) is not scenario
    assert result['checks']['partial'] is (timeout or not scenario)
    assert audit.get('pending_api_rules', []) == (['P1-1'] if timeout and scenario else [])
    assert revision.coverage.audit_fingerprint(result) == result['evidence']['audit_sha256']


@pytest.mark.parametrize('drop_api', [True, False])
def test_ui_gain_cannot_trade_away_an_existing_api_scenario(monkeypatch, drop_api):
    result = _review(monkeypatch, True, drop_api=drop_api)
    receipt, = result['evidence']['repairs']
    assert receipt['accepted'] is not drop_api
    assert len(result['cases']) == (1 if drop_api else 2)
    assert result['cases'][0]['api_scenarios'][0]['source_ref'] == 'P1'
