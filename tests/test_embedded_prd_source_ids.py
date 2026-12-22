"""A scoped design may cite only materials actually supplied to that call."""
import json

import pytest

from task_server.services import requirement_design_model as model


CONTENT = [dict(type='text', text=json.dumps(dict(title='兑换', app='app', version='3', clauses=[])))]
RULES = [dict(id='P1-1', source='P1', domain='app', text='扣除积分'),
         dict(id='P1-2', source='P1', domain='app', text='失败退款'),
         dict(id='V1-1', source='V1', domain='app', text='展示余额')]


def draft(refs):
    return dict(points=[dict(id='T1', title='兑换', expected='成功扣除积分', refs=refs)],
                cases=[dict(id='C1', title='兑换成功', point_ids=['T1'], precondition='有余额',
                            steps=['兑换'], expected='成功扣除积分')], questions=[])


def generate(monkeypatch, answers, rules=RULES, refreshed=False):
    replies = iter(answers)
    monkeypatch.setattr(model, '_call', lambda *a, **kw: (next(replies), {}, 'receipt'))
    return model._generate_embedded_prd('offline', CONTENT, '', rules, refreshed=refreshed)[0]


@pytest.mark.parametrize('refreshed', [False, True])
def test_scoped_ids_resolve_to_material_once_without_granting_coverage(monkeypatch, refreshed):
    rows = generate(monkeypatch, [draft(['P1-1', 'V1-1', 'P1-2', 'P1'])], refreshed=refreshed)
    assert rows['points'][0]['refs'] == ['P1', 'V1']
    assert rows['cases'][0]['point_ids'] == ['T1']
    result = dict(coverage=dict(requirements=[]), checks={},
                  cases=[dict(rows['cases'][0], source_refs=['P1', 'V1'])])
    review = dict(coverage={'P1-1':['C1'], 'P1-2':[], 'V1-1':[]}, unsupported={})
    monkeypatch.setattr(model, '_call', lambda *a, **kw: (review, {}, 'audit'))
    audit = model._audit_embedded_prd(result, RULES, 'offline', CONTENT)
    assert audit['uncovered_rule_ids'] == ['P1-2', 'V1-1']
    assert result['checks']['partial']


def test_repeated_materials_do_not_generate_additional_evidence(monkeypatch):
    rows = generate(monkeypatch, [draft(['P1', 'P1'])])
    assert rows['points'][0]['refs'] == ['P1']


@pytest.mark.parametrize('bad', [['P1-888'], ['P1-1', 'P1-3'], ['P1', 'V2'], ['P1/V1'], ['P1-01'], [], 'P1', None])
def test_unknown_or_other_batch_is_never_inferred(monkeypatch, bad):
    rules = RULES + [dict(id='P1-3', source='P1', domain='operations', text='仅人工核销')]
    with pytest.raises(ValueError, match='invalid_refs'):
        generate(monkeypatch, [draft(bad)], rules)


def test_ordinary_source_validation_is_unchanged():
    with pytest.raises(ValueError, match='invalid_refs'):
        model._validated_draft(draft(['P1-1']), {'P1': {}})


def repair(monkeypatch, citations):
    existing = draft(['P1'])
    extra = draft(citations)
    monkeypatch.setattr(model, '_call', lambda *a, **kw: (extra, {}, 'receipt'))
    return model._repair_embedded_prd(existing, RULES, {'uncovered_rule_ids':['P1-2'],
                                      'unsupported_cases':{}}, 'offline')


def test_targeted_repair_uses_its_own_source_list(monkeypatch):
    result = repair(monkeypatch, ['P1-2', 'P1'])
    assert result['points'][-1]['refs'] == ['P1']
    assert result['cases'][0] == draft(['P1'])['cases'][0]


@pytest.mark.parametrize('refs', [['P1-1'], ['V1'], ['V1-1'], ['P1-22']])
def test_repair_cannot_claim_omitted_context(monkeypatch, refs):
    with pytest.raises(ValueError, match='invalid_refs'):
        repair(monkeypatch, refs)


@pytest.mark.parametrize('refreshed',[False, True])
def test_operational_text_keeps_multiple_outcomes_separate_from_ledger(monkeypatch,refreshed):
    rules=[dict(r, domain='operations',kind='text' if r['source']=='P1' else 'operations') for r in RULES]
    calls=[]
    def call(name,content,system_prompt):
        group=json.loads(content[-1]['text'])
        calls.append(group['allowed_source_ids'])
        return draft(group['allowed_source_ids']), {}, 'receipt'
    monkeypatch.setattr(model,'_call',call)
    result=model._generate_embedded_prd('offline',CONTENT,'',rules,refreshed=refreshed)[0]
    assert calls==[['P1'],['V1']]
    assert len(result['cases'])==2
    assert result['cases'][1]['point_ids']==[result['points'][1]['id']]


def test_api_source_ref_requires_exact_rule_and_linked_prose(monkeypatch):
    answer=draft(['P1-1'])
    item=dict(title='积分',kind='normal',source_ref='P1-2',precondition='账号有余额',steps=['查询流水'],expected='退款到账')
    answer['cases'][0]['api_scenarios']=[item]
    out=generate(monkeypatch,[answer])
    assert model._validated_draft(out,{'P1':{}})['cases'][0]['api_scenarios'][0]['source_ref']=='P1'
    for bad in ['P1-9','V1-1']:
        answer['cases'][0]['api_scenarios']=[dict(item,source_ref=bad)]
        with pytest.raises(ValueError):
            model._validated_draft(generate(monkeypatch,[answer]),{'P1':{},'V1':{}})


def compact_check(ids):
    return dict(rule_ids=ids, title='兑换失败退还', precondition='积分余额为 40',
                steps=['模拟兑换失败并刷新流水'], expected='余额仍是 40，流水无新增扣除',
                evidence='失败凭证和余额快照')


def test_gap_checks_are_manual_until_verified_and_reaudited(monkeypatch):
    result=draft(['P1'])
    reply={'checks':[compact_check(['P1-2','V1-1'])],'questions':['请求未明确重试周期']}
    monkeypatch.setattr(model,'_call',lambda *a,**kw:(reply,{},'receipt'))
    repaired=model._repair_embedded_prd(result,RULES,{'uncovered_rule_ids':['P1-2','V1-1'],
                                         'unsupported_cases':{}},'offline')
    assert repaired['questions']==reply['questions']
    assert repaired['points'][-1]['refs']==['P1','V1']
    assert repaired['cases'][-1]['plan']['kind']=='manual'
    assert repaired['cases'][0]==result['cases'][0]
    assert model._validated_draft(repaired,{'P1':{},'V1':{}})['checks']['review_required']


@pytest.mark.parametrize('bad',[['P1-1'],['P1-2','V1-1'],[],['P1'],['P1-2','P1-2']])
def test_bad_gap_checks_rejected_without_changing_initial_draft(monkeypatch,bad):
    existing=draft(['P1'])
    monkeypatch.setattr(model,'_call',lambda *a,**kw:({'checks':[compact_check(bad)],'questions':[]},{},'r'))
    with pytest.raises(ValueError,match='invalid_rule_ids'):
        model._repair_embedded_prd(existing,RULES,{'uncovered_rule_ids':['P1-2'],'unsupported_cases':{}},'offline')
    assert existing==draft(['P1'])


def test_scoped_schema_only_retry_preserves_the_original_material(monkeypatch):
    calls=[]
    def respond(model_name,content,system_prompt):
        calls.append(content)
        return (draft(['P1-2']) if len(calls)>1 else {'api_scenarios':[]}),{},f'call{len(calls)}'
    monkeypatch.setattr(model,'_call',respond)
    out,_,receipt=model._generate_embedded_prd('offline',CONTENT,'',RULES)
    assert receipt=='call2' and out['points'][0]['refs']==['P1']
    assert len(calls)==2 and calls[0]==calls[1]


def test_scoped_schema_retry_is_bounded(monkeypatch):
    with pytest.raises(ValueError,match='invalid_points'):
        generate(monkeypatch,[{'points':{}},{}])


def test_unknown_source_cannot_trigger_schema_retry(monkeypatch):
    with pytest.raises(ValueError,match='invalid_refs'):
        generate(monkeypatch,[draft(['P1-999']),draft(['P1'])])


def test_multiple_operational_rules_are_designed_against_an_explicit_checklist(monkeypatch):
    ops=[dict(r,domain='operations',kind='text') for r in RULES[:2]]
    def respond(model_name,content,system_prompt):
        prompt=json.loads(content[-1]['text'])
        assert prompt['acceptance_inventory']==ops
        assert 'checks' in system_prompt
        return dict(checks=[compact_check(['P1-1','P1-2'])],questions=[]),{},'receipt'
    monkeypatch.setattr(model,'_call',respond)
    out,_,_=model._generate_embedded_prd('offline',CONTENT,'',ops)
    assert out['points'][0]['refs']==['P1']
    assert out['cases'][0]['plan']['kind']=='manual'


def test_manual_gap_repair_cannot_drop_an_interface_check(monkeypatch):
    existing=draft(['P1'])
    existing['cases'][0]['api_scenarios']=[dict(kind='normal',source_ref='P1',title='读回流水',
        precondition='存在一笔流水',steps=['查询'],expected='条数等于一')]
    monkeypatch.setattr(model,'_call',lambda *a,**kw:({'checks':[compact_check(['P1-2'])],'questions':[]},{},'r'))
    updated=model._repair_embedded_prd(existing,RULES,{'uncovered_rule_ids':['P1-2'],
            'unsupported_cases':{'C1':['断言无依据']}},'offline')
    assert updated['cases'][0]==existing['cases'][0]
    assert updated['cases'][1]['plan']['kind']=='manual'
    result={'cases':[dict(updated['cases'][0],source_refs=['P1'])],'coverage':{'requirements':[]},'checks':{}}
    audit=dict(coverage={'P1-1':['C1']},unsupported={})
    monkeypatch.setattr(model,'_call',lambda *a,**kw:(audit,{},'receipt'))
    review=model._audit_embedded_prd(result,RULES[:1],'offline',CONTENT,
                                     unresolved={'C1':['断言无依据'],'removed':['先前已移除的用例']})
    assert review['unsupported_cases']=={'C1':['断言无依据']}
    assert review['uncovered_rule_ids']==['P1-1']
    assert result['checks']['partial']


@pytest.mark.parametrize('outcome,source,flagged',[
    ('检测到删除时应触发资格取消机制，用户不再享有领取权限','内容需保留一个月以上',True),
    ('用户提前撤下，系统自动收回已发放的权益','保留期限一个月',True),
    ('超过截止时间后立即停止提交入口并提示活动结束','开放时间为本月至月底',True),
    ('到期后入口关闭','月底截止。结束后隐藏活动入口',False),
    ('活动结束后停用提交入口','截止后禁止提交',False),
    ('自动收回奖励','违规记录需撤销奖励',False),
    ('不自动收回权益','仅要求保留一个月',False),
    ('不足一个月按不符合留存要求记录','发布后保留一个月以上',False),
    ('活动截止后不再弹出首页提醒','活动时间截至本月底',False),
    ('若过期则账户资格被取消','截止后需人工复核',True),
    ('系统自动收回奖励','不应收回奖励',True),
])
def test_audit_requires_evidence_for_additional_consequences(monkeypatch, outcome, source, flagged):
    case=dict(id='C1',title='到期前后',precondition='已领取',steps=['核对状态'],expected=outcome,source_refs=['P1'])
    result=dict(coverage=dict(requirements=[]),checks={},cases=[case])
    rules=[dict(id='P1-1',source='P1',domain='operations',text=source)]
    text=dict(type='text',text=json.dumps(dict(clauses=[dict(id='P1',text=source),
                 dict(id='P2',text='关闭入口，自动收回奖励并取消资格')])))
    monkeypatch.setattr(model,'_call',lambda *a,**kw:({'coverage':{'P1-1':['C1']},'unsupported':{}},{},'r'))
    audit=model._audit_embedded_prd(result,rules,'offline',[text])
    assert bool(audit['unsupported_cases']) is flagged
    if flagged:
        assert audit['uncovered_rule_ids']==['P1-1']
        assert result['checks']['partial']


def test_repair_keeps_unlinked_points_and_shared_points(monkeypatch):
    existing = draft(['P1'])
    existing['points'].extend([dict(existing['points'][0], id=pid) for pid in ('T2', 'T3')])
    existing['cases'].append(dict(existing['cases'][0], id='C2', point_ids=['T1', 'T3']))
    monkeypatch.setattr(model, '_call', lambda *a, **kw: (
        {'checks':[compact_check(['P1-2'])], 'questions':[]}, {}, 'r'))
    result = model._repair_embedded_prd(existing, RULES, {
        'uncovered_rule_ids':['P1-2'], 'unsupported_cases':{'C2':['要求未定义的状态']}}, 'offline')
    assert [p['id'] for p in result['points']] == ['T1', 'T2', 'RepairT1']
    assert model._validated_draft(result, {'P1':{}})['checks']['uncovered_point_ids'] == ['T2']


def test_review_compares_effective_scope_and_separates_reasons(monkeypatch):
    def reviewed(extra=False, new_reason=False):
        rows = draft(['P1'])
        if extra:
            rows['cases'].append(dict(rows['cases'][0], id='RepairC1', expected='失败退还 40 积分'))
        result = model._validated_draft(rows, {'P1':{}})
        for c in result['cases']:
            c['source_refs'] = ['P1']
        result['coverage'] = dict(requirements=[])
        problems = {'C1':['来源未规定额外条件']}
        response = dict(coverage={'P1-1':['C1'], 'P1-2':['RepairC1'] if extra else []},
                        unsupported={'C1':['另一个未规定条件']} if new_reason else problems)
        monkeypatch.setattr(model, '_call', lambda *a, **kw:(response, {}, 'r'))
        model._audit_embedded_prd(result, RULES[:2], 'offline', CONTENT, unresolved=problems if extra else None)
        unchanged = json.dumps(result)
        gaps = model._design_coverage_gaps(result)
        assert json.dumps(result) == unchanged
        return gaps
    before = reviewed()
    after = reviewed(extra=True)
    assert after and after < before
    assert not reviewed(extra=True, new_reason=True) < before


def test_audit_repair_diagnostic_does_not_leak_text_or_accept_regressions():
    report = model._repair_verdict({'completed':True}, {'lost', 'same'}, {'added','same'})
    assert report == dict(accepted=False, audit_completed=True, resolved=1, introduced=1)
    report = model._repair_verdict({'completed':False,'reason':'invalid_prd_review_case',
                                    'missing_rule_count':3}, {'lost'}, set())
    assert report['accepted'] is False and report['audit_reason']=='invalid_prd_review_case'
    assert report['missing_rule_count']==3 and 'lost' not in repr(report)
    assert model._repair_verdict({'completed':True}, {'lost'}, set())['accepted']


@pytest.mark.parametrize('rule,outcome,invalid', [
    ('内容需保留一个月以上', '发布至今的时间跨度大于30天。', True),
    ('笔记需保留一个月以上', '发布时间距今已超过一个月（30天以上）', True),
    ('一个月以上', '保留需超过一个月方可通过', True),
    ('保留期至少一个月', '必须大于1个月', True),
    ('一个月以上', '保留超过一个月的样本满足要求', False),
    ('保留一个月以上', '满一个月就符合要求，无需超过一个月', False),
    ('超过一个月', '需超过一个月', False),
    ('保留一个月以上', '备注里原样记录“已发布30天”', False),
    ('有效期为1个月', '已超过 30 天时失效', True),
    ('权益保留 2 个月', '保留期不得少于60天', True),
    ('周期为一年', '周期为365天', True),
    ('有效期至少 1 个月', '有效期至少一个月', False),
    ('一个月按30天计算', '有效期为30天', False),
    ('笔记需保留一个月以上', '刚满一个月满足条件，未满时不满足。', False),
    ('有效期为一个月', '会在第 2 天收到通知', False),
    ('有效期为一个月', '不得自动换算为30天', False),
    ('1月31日开放', '有效期为30天', False),
    ('1月底开放', '时长为30天', False),
    ('每月统计一次', '记录需保留30天', False),
    ('内容需保留一个月以上', '视频需超过30秒', False),
])
def test_calendar_units_cannot_be_silently_rewritten(monkeypatch, rule, outcome, invalid):
    case = dict(id='C1', source_refs=['P1'], expected=outcome, steps=['准备一条已发布30天的合成记录'])
    result = dict(coverage=dict(requirements=[]), checks={}, cases=[case])
    rules = [dict(id='P1-1', source='P1', domain='operations', text=rule)]
    monkeypatch.setattr(model, '_call', lambda *a, **kw: (
        dict(coverage={'P1-1':['C1']}, unsupported={}), {}, 'review'))
    audit = model._audit_embedded_prd(result, rules, 'offline', CONTENT)
    assert bool(audit['uncovered_rule_ids']) is invalid
    assert bool(audit['unsupported_cases']) is invalid
