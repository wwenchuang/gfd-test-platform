"""Replay generated partitions. No live API, Feishu, device or external model."""
from copy import deepcopy
import json
import pytest

from task_server.services import requirement_coverage as coverage, requirement_design_model as model
from test_requirement_skill_embedded_api_design import answer, scene, compact, QUERY, GUI, generated
from test_requirement_skill_stability import reply, blockers


def combined(monkeypatch, tmp_path, manual):
    clauses = [dict(id=k, text=v) for k, v in [('P1', '核对凭证状态'), ('P2', '核对凭证列名'), ('P3', GUI)]]
    source = dict(title='凭证核对', app='example', version='1', prototypes=[],
                  material_scope='refreshed', clauses=clauses)
    inventory = dict(sources=[dict(id=c['id'], kind='text',
                                   **{('rules' if c['id']=='P3' else 'operations_rules'): [c['text']]})
                              for c in clauses])
    ui = answer('P3')
    ui['questions'] = ['核对卡片样式']
    valid_ids = ['Batch2C2'] if len(manual['checks']) > 1 else []
    audit = dict(coverage={'P1-1': valid_ids, 'P2-1': valid_ids, 'P3-1': ['C1']}, unsupported={})
    calls = reply(monkeypatch, inventory, ui, manual, audit)
    result = model.generate(source, tmp_path)
    assert len(calls) == 4
    assert 'hidden' not in json.dumps(result)
    assert [c['id'] for c in result['cases']] == ['C1', *valid_ids]
    assert all(q in result['questions'] for q in ['核对卡片样式', '核对凭证口径'])
    assert result['checks']['partial'] and not result['checks']['draft_complete']
    assert blockers(result)
    assert any('人工核对' in q for q in result['questions'])
    return result


@pytest.mark.parametrize('keep_sibling',[True,False])
@pytest.mark.parametrize('malformed',[
    {'steps':[None]}, {'steps':[]}, {'steps':'hidden'}, {'rule_ids':[]},
    {'rule_ids':['hidden']}, {'evidence':' '}, {'precondition':[]}, {'expected':None},
    {'title':{'hidden':True}}, None,
])
def test_manual_partition_failure_never_discards_good_app_batch_or_exposes_bad_row(
        monkeypatch, tmp_path, malformed, keep_sibling):
    good = compact()['checks'][0]
    bad = dict(good, title='hidden') if malformed is not None else None
    if bad is not None:
        bad.update(malformed)
    checks = [bad, good] if keep_sibling else [bad]
    combined(monkeypatch, tmp_path, dict(checks=checks, questions=['核对凭证口径']))


@pytest.mark.parametrize('bad', [[], None, {'title':'hidden'}])
def test_without_any_usable_draft_no_fake_success(monkeypatch, tmp_path, bad):
    source = dict(title='凭证', app='example', version='1', prototypes=[], material_scope='refreshed',
                  clauses=[dict(id='P1',text='核对凭证'),dict(id='P2',text='核对列名')])
    inventory = dict(sources=[dict(id=c['id'],kind='text',operations_rules=[c['text']]) for c in source['clauses']])
    calls = reply(monkeypatch, inventory, dict(checks=[bad],questions=[]))
    with pytest.raises(ValueError):
        model.generate(source,tmp_path)
    assert len(calls) == 2


@pytest.mark.parametrize('bad', [dict(steps=[None]), dict(kind=['hidden']), dict(title='token=hidden'),
                                 dict(expected='符合预期'),dict(url='https://hidden.invalid')])
def test_invalid_optional_api_does_not_take_good_siblings_with_it(monkeypatch, tmp_path, bad):
    draft = answer()
    draft['cases'][0]['api_scenarios'] = [dict(scene(), **bad), scene()]
    result = generated(monkeypatch,tmp_path,QUERY,draft)
    assert result['cases'][0]['api_scenarios'] == [scene()]
    assert 'hidden' not in str(result)
    assert blockers(result) and any('接口' in q and '第 1 项' in q for q in result['questions'])


def test_native_api_invalid_content_is_still_rejected(monkeypatch, tmp_path):
    draft = answer()
    draft['cases'][0]['plan'].update(kind='api',platforms=['service'])
    draft['cases'][0]['api_scenarios'] = [dict(scene(),kind='hidden')]
    with pytest.raises(ValueError,match='api_scenarios_unverified'):
        generated(monkeypatch,tmp_path,QUERY,draft)


def test_status_only_is_a_business_gap_not_a_format_error(monkeypatch, tmp_path):
    draft = answer()
    draft['cases'][0]['api_scenarios'] = [dict(scene(),expected='HTTP 200')]
    result = generated(monkeypatch,tmp_path,QUERY,draft)
    assert result['cases'][0]['api_outcome_gaps']
    assert blockers(result)


def test_multiple_business_reads_in_same_clause_need_the_right_scenarios(monkeypatch,tmp_path):
    rules = [QUERY, '查询本账号积分余额']
    text = '。'.join(rules)
    src = dict(title='账户列表',app='example',version='1',prototypes=[],material_scope='refreshed',
               clauses=[dict(id='P1',text=text)])
    draft = answer()
    first = draft['cases'][0]
    first['api_scenarios'] = [scene()]
    second = dict(deepcopy(first),id='C2',title='积分余额',expected='本账号余额显示 18 分')
    second.pop('api_scenarios')
    draft['cases'].append(second)
    calls = reply(monkeypatch,dict(sources=[dict(id='P1',kind='text',rules=rules)]),draft,
                  dict(coverage={'P1-1':['C1'], 'P1-2':['C2']},unsupported={}))
    result = model.generate(src,tmp_path)
    assert len(calls)==3 and blockers(result)
    assert any('P1-2' in q and '接口' in q for q in result['questions'])
    assert not any('P1-1' in q for q in result['questions'])
    assert coverage.audit_complete(result)


def test_one_changed_shape_cannot_hide_business_read_in_original(monkeypatch,tmp_path):
    # A paraphrase removed the verb in the generated inventory.
    src = dict(title='列表',app='example',version='1',prototypes=[],material_scope='refreshed',
               clauses=[dict(id='P1',text=QUERY)])
    calls = reply(monkeypatch,dict(sources=[dict(id='P1',kind='text',rules=['本周账户明细'])]),
                  dict(links={'P1.1':['P1-1']}),answer(),dict(coverage={'P1-1':['C1']},unsupported={}))
    result = model.generate(src,tmp_path)
    assert len(calls)==4 and blockers(result)
    assert any('P1' in q and '接口' in q for q in result['questions'])


@pytest.mark.parametrize('field,value',[('questions',None),('questions','hidden'),('questions',[{}])])
def test_corrupt_questions_in_manual_batch_preserve_valid_steps(monkeypatch,tmp_path,field,value):
    src = dict(title='凭证',app='example',version='1',prototypes=[],material_scope='refreshed',
               clauses=[dict(id='P1',text='核对凭证'),dict(id='P2',text='核对列名')])
    inv = dict(sources=[dict(id=c['id'],kind='text',operations_rules=[c['text']]) for c in src['clauses']])
    batch = compact()
    batch[field] = value
    reply(monkeypatch,inv,batch,dict(coverage={'P1-1':['C1'],'P2-1':['C1']},unsupported={}))
    result = model.generate(src,tmp_path)
    assert len(result['cases'])==1 and blockers(result)
    assert 'hidden' not in str(result) and '待确认问题' in str(result['questions'])


def test_invalid_optional_api_container_keeps_parent_and_holds_sync(monkeypatch,tmp_path):
    draft = answer()
    draft['cases'][0]['api_scenarios'] = {'steps':'hidden'}
    result = generated(monkeypatch,tmp_path,GUI,draft)
    assert len(result['cases'])==1 and blockers(result) and 'hidden' not in str(result)
    assert not result['cases'][0].get('api_scenarios')


def test_first_pass_app_questions_have_no_empty_placeholders(monkeypatch,tmp_path):
    draft = answer()
    draft['questions'] = ['有其他材料吗', None, '']
    result = generated(monkeypatch,tmp_path,GUI,draft)
    assert len(result['cases'])==1 and blockers(result)
    assert '有其他材料吗' in result['questions'] and '人工核对' not in str(result['questions'])


def test_partition_failure_explains_the_field_and_cannot_be_cleared_by_flags(monkeypatch,tmp_path):
    batch = dict(checks=[dict(compact()['checks'][0], steps=[{'hidden':'no'}])], questions=['核对凭证口径'])
    result = combined(monkeypatch,tmp_path,batch)
    issue = blockers(result)[0]
    assert issue['code']=='design_incomplete'
    assert '操作步骤' in issue['subject'] and 'P1' in issue['subject']
    result['checks'].update(partial=False, draft_complete=True)
    assert any(item['code']=='design_incomplete' for item in blockers(result))


def test_malformed_model_second_reply_fails_cleanly(monkeypatch,tmp_path):
    src = dict(title='数据列表',app='example',version='1',prototypes=[],material_scope='refreshed',
               clauses=[dict(id='P1',text=GUI)])
    calls = reply(monkeypatch,dict(sources=[dict(id='P1',kind='text',rules=[GUI])]),[],None)
    with pytest.raises(ValueError,match='invalid_prd_batch'):
        model.generate(src,tmp_path)
    assert len(calls)==3


def test_many_valid_open_questions_are_kept_after_batch_merge(monkeypatch,tmp_path):
    clauses = [dict(id=k,text=v) for k,v in [('P1','核对凭证状态'), ('P2','核对凭证列名'), ('P3',GUI)]]
    src = dict(title='凭证',app='example',version='1',prototypes=[],material_scope='refreshed',clauses=clauses)
    inv = dict(sources=[dict(id=c['id'],kind='text',
                             **{('rules' if c['id']=='P3' else 'operations_rules'): [c['text']]})
                        for c in clauses])
    questions = [f'核对凭证范围 {i}' for i in range(45)]
    ui, batch = answer('P3'), compact()
    ui['questions'], batch['questions'] = questions[:25], questions[25:]
    reply(monkeypatch,inv,ui,batch,
          dict(coverage={'P1-1':['Batch2C1'],'P2-1':['Batch2C1'],'P3-1':['C1']},unsupported={}))
    result = model.generate(src,tmp_path)
    assert result['questions'] == questions and len(result['cases'])==2
    assert any(gap['code']=='expectations_unresolved' for gap in coverage.review_gaps(result))


@pytest.mark.parametrize('answer_value', ['P1-1', ' P1-1 ', ['P1-1','P1-1']])
def test_source_review_allows_unambiguous_reference_shapes(monkeypatch, answer_value):
    clauses = [dict(id='P1',text='订单完成后，更新本月订单数')]
    rules = [dict(id='P1-1', source='P1',kind='text',domain='app',text='订单完成后更新当月订单数')]
    calls = reply(monkeypatch,dict(links={'P1.1': answer_value}))
    updated,receipt = model._reconcile_prd_sources('offline', clauses, rules)
    assert updated==rules and len(calls)==1
    assert receipt['completed'] and receipt['links']=={'P1.1':['P1-1']}


@pytest.mark.parametrize('bad',['P1-1, P1-2','P2-1','P1', ['P1-1','P2-1'], {'rule_id':'P1-1'}])
def test_source_review_never_guesses_a_reference_or_changes_scope(monkeypatch,bad):
    clauses = [dict(id='P1',text='订单完成后，更新本月订单数')]
    rules = [dict(id='P1-1',source='P1',kind='text',domain='app',text='订单完成后更新当月订单数')]
    reply(monkeypatch,dict(links={'P1.1':bad}))
    updated,receipt = model._reconcile_prd_sources('offline',clauses,rules)
    assert updated==rules and not receipt['completed'] and receipt['pending']==['P1.1']


def test_deferred_source_and_ambiguous_source_are_distinct_actionable_gaps(monkeypatch,tmp_path):
    source=dict(title='积分',app='example',version='1',prototypes=[],material_scope='refreshed',
                clauses=[dict(id='P1',text='订单提交后扣分。取消则保留积分。余额不足不可提交。退款规则待确认')])
    inventory=dict(sources=[dict(id='P1',kind='text',rules=['订单提交后扣分'])])
    audit=dict(coverage={'P1-1':['C1']},unsupported={})
    calls=reply(monkeypatch,inventory,dict(links={'P1.2':'app','P1.3':{'hidden':True},'P1.4':'uncertain'}),
                answer(),audit)
    result=model.generate(source,tmp_path)
    gaps=blockers(result)
    assert len(calls)==4 and not coverage.audit_complete(result)
    for i,word in ((2,'待补入'),(3,'格式'),(4,'待确认')):
        assert any(f'第 {i} 段' in g.get('subject','') and word in g['subject'] for g in gaps)
    assert 'hidden' not in str(result)


@pytest.mark.parametrize('kind', ['ui','manual'])
@pytest.mark.parametrize('malformed', [
    dict(steps=['打开列表', None, '检查余额']),dict(steps=[]),dict(title=None),
    dict(precondition={}),dict(expected=' '),
])
def test_standard_case_is_retained_or_isolated_as_a_whole(monkeypatch,tmp_path,kind,malformed):
    draft=answer()
    bad=dict(deepcopy(draft['cases'][0]),id='C2')
    bad['plan']['kind']=kind
    bad.update(malformed)
    draft['cases'].append(bad)
    result=generated(monkeypatch,tmp_path,GUI,draft)
    assert [c['id'] for c in result['cases']]==['C1']
    assert '第 2 条' in blockers(result)[0]['subject']
    assert not result['checks']['draft_complete']


def test_invalid_standalone_check_is_not_downgraded_to_a_ui_case(monkeypatch,tmp_path):
    draft=answer()
    bad=dict(deepcopy(draft['cases'][0]),id='C2',steps=[])
    bad['plan'].update(kind='api',platforms=['service'])
    draft['cases'].append(bad)
    with pytest.raises(ValueError,match='invalid_steps'):
        generated(monkeypatch,tmp_path,GUI,draft)


def test_app_partition_failure_leaves_distinct_manual_check_for_review(monkeypatch,tmp_path):
    src=dict(title='测试凭证',app='example',version='1',prototypes=[],material_scope='refreshed',
             clauses=[dict(id='P1',text=GUI),dict(id='P2',text='检查凭证')])
    inv=dict(sources=[dict(id='P1',kind='text',rules=[GUI]),
                      dict(id='P2',kind='text',operations_rules=['检查凭证'])])
    failed=answer()
    failed['cases'][0].pop('steps')
    manual=answer('P2')
    manual['cases'][0]['plan'].update(kind='manual',platforms=['unknown'])
    calls=reply(monkeypatch,inv,failed,manual,dict(coverage={'P1-1':[],'P2-1':['Batch2C1']},unsupported={}))
    result=model.generate(src,tmp_path)
    assert len(calls)==4 and [c['id'] for c in result['cases']]==['Batch2C1']
    assert '操作步骤' in blockers(result)[0]['subject']
    assert result['checks']['uncovered_point_ids']==['T1']
