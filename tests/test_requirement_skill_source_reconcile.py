"""Only replay synthetic replies. No model, credentials or live project are involved."""
from copy import deepcopy
import json

import pytest
import test_requirement_skill_stability as sample
from task_server.services import requirement_coverage as coverage, requirement_design_model as model


# Short excerpts from previously reviewed requirements, not a complete PRD or a model run.
CLAUSE = '只限定有赞商城使用优惠券。笔记需要保留一个月以上；耗材需要去指定店铺核销，不免运费。'
FIRST = '只限定有赞商城使用优惠券'
INITIAL = dict(sources=[dict(id='P1', kind='text', operations_rules=[FIRST])])


def reviewed(tmp_path, text=CLAUSE):
    return dict(sample.source(tmp_path, text=text), material_scope='refreshed')


def complete():
    return dict(links={'P1.2': 'operations', 'P1.3': 'operations'})


def last_audit(*ids):
    return dict(coverage={rid: ['C1'] for rid in ids}, unsupported={})


def test_reconcile_missing_conditions_before_design_without_case_count_quota(monkeypatch, tmp_path):
    generated = sample.draft(expected='优惠券仅用于有赞商城；笔记保留一个月以上，耗材到指定店铺核销且不免运费')
    calls = sample.reply(monkeypatch, INITIAL, complete(), generated, last_audit('P1-1','P1-2','P1-3'))
    result = model.generate(reviewed(tmp_path), tmp_path)
    check = json.loads(calls[1][0]['text'])
    assert check['excerpts'] == {'P1.2': '笔记需要保留一个月以上', 'P1.3': '耗材需要去指定店铺核销，不免运费'}
    brief = json.loads(calls[2][-1]['text'])
    rules = brief['acceptance_inventory']
    assert [r['text'] for r in rules] == [FIRST, *check['excerpts'].values()]
    assert all(r['domain'] == 'operations' for r in rules)
    audit = result['evidence']['embedded_prd_audit']
    assert audit['rule_count'] == 3 and audit['source_review']['added'] == ['P1-2','P1-3']
    assert coverage.audit_complete(result) and not sample.blockers(result)
    assert len(result['cases']) == 1
    for field, value in [('source_review', None), ('source_review', {'completed':True})]:
        bad = deepcopy(result)
        bad['evidence']['embedded_prd_audit'][field] = value
        assert not coverage.audit_complete(bad)


def test_same_source_paraphrases_reuse_existing_rule(monkeypatch, tmp_path):
    inventory = dict(sources=[dict(id='P1',kind='text',rules=['取消发放后不扣积分','发放成功后扣积分'])])
    calls = sample.reply(monkeypatch, inventory, dict(links={'P1.1':['P1-2'],'P1.2':['P1-1']}),
                        sample.draft(expected='成功发放扣分，取消不扣分'),last_audit('P1-1','P1-2'))
    result = model.generate(reviewed(tmp_path,'发放成功扣分；取消发放不扣分'), tmp_path)
    assert len(calls)==4 and coverage.audit_complete(result)
    assert result['evidence']['embedded_prd_audit']['source_review']['added'] == []
    assert not sample.blockers(result)


@pytest.mark.parametrize('reply', [
    TimeoutError('do not expose private diagnostics'), {}, dict(links={'P1.2':'app'}),
    dict(links={'P1.2':['P2-1'],'P1.3':'operations'}),
    dict(links={'P1.2':['P1-9'],'P1.3':'operations'}),
    dict(links={'P1.2':[],'P1.3':'operations'}),
    dict(links={'P1.2':'operations','P1.3':'invented rule'}),
    dict(links={'P1.2':'operations','P1.3':'operations','P1.9':'app'}),
    dict(links={'P1.2':'uncertain','P1.3':'uncertain'}),
])
def test_incomplete_source_review_preserves_draft_and_blocks_full_credit(monkeypatch, tmp_path, reply):
    record = dict(sources=[dict(id='P1',kind='text',rules=[FIRST])])
    sample.reply(monkeypatch,record,reply,sample.draft(),last_audit('P1-1'))
    result = model.generate(reviewed(tmp_path),tmp_path)
    assert result['cases'] and sample.blockers(result) and result['checks']['partial']
    audit = result['evidence']['embedded_prd_audit']
    assert not coverage.audit_complete(result) and not audit['completed']
    assert audit['source_review']['pending'] and 'private diagnostics' not in str(result)
    assert any('原文' in r['subject'] and not r['case_ids'] for r in result['coverage']['requirements'])


def test_unsupported_cases_are_not_counted_as_covered(monkeypatch):
    rules = [dict(id='P1-1',source='P1',text='发放失败不扣分',kind='text')]
    result = dict(checks={}, coverage=dict(requirements=[]),
                  cases=[dict(id='C1',source_refs=['P1'],expected='失败自动退款')])
    sample.reply(monkeypatch,dict(coverage={'P1-1':['C1']},unsupported={'C1':'并未规定自动退款'}))
    audit = model._audit_embedded_prd(result,rules,'offline',[])
    assert audit['uncovered_rule_ids'] == ['P1-1']
    assert result['coverage']['requirements'][0]['case_ids'] == []


def test_large_inventory_no_arbitrary_24_rule_limit(monkeypatch):
    initial = dict(sources=[dict(id='P1',kind='text',rules=['条件'+str(i) for i in range(28)])])
    sample.reply(monkeypatch,initial)
    rules, refs = model._inventory_embedded_prd('offline', [], {'P1':{'kind':'clause'}})
    assert len(rules) == 28 and rules[-1]['id'] == 'P1-28' and not refs


def test_once_only_retry_malformed_inventory_cannot_invent_sources(monkeypatch):
    broken = dict(sources=[dict(id='P1',kind='text',rules='发放失败不扣除积分')])
    for second, expected in [(sample.inventory(),'ok'),(broken,'invalid_rules'),
                             (dict(sources=[dict(id='P2',kind='text',rules=['错误来源'])]),'invalid_prd_inventory_source')]:
        calls = sample.reply(monkeypatch,broken,second)
        if expected=='ok':
            assert model._inventory_embedded_prd('offline',[],{'P1':{'kind':'clause'}})[0][0]['id']=='P1-1'
        else:
            with pytest.raises(ValueError,match=expected):
                model._inventory_embedded_prd('offline',[],{'P1':{'kind':'clause'}})
        assert len(calls)==2


def test_no_retry_when_model_unavailable_or_material_unreadable(monkeypatch):
    for first, error in [(TimeoutError('provider'),TimeoutError),
                         (dict(sources=[dict(id='P1',kind='text',rules=[])]),ValueError)]:
        calls = sample.reply(monkeypatch,first)
        with pytest.raises(error):
            model._inventory_embedded_prd('offline',[],{'P1':{'kind':'clause'}})
        assert len(calls)==1


def test_auxiliary_column_is_verified_with_its_row_and_not_a_new_subject(monkeypatch, tmp_path):
    row = sample.wiki._table_clauses([['条件','预期','备注'],
            ['有赞优惠券',FIRST,'耗材需到指定店铺核销且不免运费']], '内嵌电子表格 · 兑换')[0]
    calls = sample.reply(monkeypatch, INITIAL, dict(links={'P1.1':'operations'}),
                        sample.draft(expected=FIRST),last_audit('P1-1'))
    result = model.generate(sample.source(tmp_path,text=row),tmp_path)
    assert sample.blockers(result)
    text = json.loads(calls[1][0]['text'])['excerpts']['P1.1']
    assert text.startswith('有赞优惠券') and text.endswith('不免运费')
    assert json.loads(calls[2][-1]['text'])['acceptance_inventory'][1]['text'] == text


@pytest.mark.parametrize('bad', ['context', ['P1-1']])
def test_independent_obligations_cannot_disappear_as_context_or_repeated_rule(monkeypatch,tmp_path,bad):
    sample.reply(monkeypatch, INITIAL, dict(links={'P1.2':bad,'P1.3':bad}),
                 sample.draft(expected=FIRST),last_audit('P1-1'))
    result = model.generate(reviewed(tmp_path),tmp_path)
    assert sample.blockers(result) and not coverage.audit_complete(result)


def test_title_is_not_forced_into_a_case(monkeypatch,tmp_path):
    sample.reply(monkeypatch, INITIAL, dict(links={'P1.1':'context'}),
                 sample.draft(expected=FIRST),last_audit('P1-1'))
    result = model.generate(reviewed(tmp_path,'使用说明：\n'+FIRST),tmp_path)
    assert not sample.blockers(result)
    assert result['evidence']['embedded_prd_audit']['rule_count'] == 1


def test_same_rule_can_cover_related_clauses_in_one_case(monkeypatch,tmp_path):
    text = '取消发放不扣分；成功后扣除积分'
    first = dict(sources=[dict(id='P1',kind='text',rules=[text.replace('；','，')])])
    sample.reply(monkeypatch,first,dict(links={'P1.1':['P1-1'],'P1.2':['P1-1']}),
                 sample.draft(expected=text),last_audit('P1-1'))
    result = model.generate(reviewed(tmp_path,text),tmp_path)
    assert not sample.blockers(result)


def test_one_unresolved_excerpt_keeps_other_explicit_additions(monkeypatch, tmp_path):
    calls = sample.reply(monkeypatch, INITIAL, dict(links={'P1.2':'uncertain','P1.3':'operations'}),
                        sample.draft(expected=FIRST+'，耗材到指定店铺核销且不免运费'),
                        last_audit('P1-1','P1-2'))
    result = model.generate(reviewed(tmp_path),tmp_path)
    assert sample.blockers(result)
    check = result['evidence']['embedded_prd_audit']['source_review']
    assert check['pending'] == ['P1.2'] and check['added'] == ['P1-2']
    assert '不免运费' in json.loads(calls[2][-1]['text'])['acceptance_inventory'][1]['text']


@pytest.mark.parametrize('fault', ['none','retention_missing','shipping_unsupported','wrong_visual','partial_extraction'])
def test_sources_end_to_end(fault, monkeypatch, tmp_path):
    doc=sample.source(tmp_path, text=CLAUSE, photo=True)
    row=sample.wiki._table_clauses([['条件','预期','备注'],
        ['本周已达标','提示领取','每人只展示一次']], '内嵌电子表格 · 活动')[0]
    doc['clauses'].append(dict(id='P2', text=row))
    listing=dict(sources=[INITIAL['sources'][0],dict(id='P2',kind='text',rules=['本周已达标提示领取']),
                          dict(id='V1',kind='ui',rules=['提示含领取入口'])])
    links={'P1.2':'operations','P1.3':'operations','P2.1':'app'}
    app=sample.draft(['P2','V1'],'本周已达标出现领取入口，每人仅显示一次')
    ops=dict(checks=[dict(rule_ids=['P1-1','P1-2','P1-3'], title='核对资格与费用',
              precondition='有合成提交物、券和核销记录',steps=['分别比对使用渠道、发布与核销日期和费用凭证'],
              expected=FIRST+'，笔记保留一个月以上，指定店铺核销不免运费', evidence='渠道、日期和运费凭证')], questions=[])
    evidence={rid:['OpsC1'] for rid in ('P1-1','P1-2','P1-3')}
    evidence.update({'P2-1':['C1'],'P2-2':['C1'],'V1-1':['C1']})
    audit=dict(coverage=evidence, unsupported={})
    if fault=='retention_missing':
        evidence['P1-2']=[]
    if fault=='shipping_unsupported':
        ops['checks'][0]['expected'] += '，系统自动退款'
        audit['unsupported']={'OpsC1':'未规定自动退款'}
    if fault=='wrong_visual':
        evidence['V1-1']=['OpsC1']
    if fault=='partial_extraction':
        links['P1.2']='uncertain'
        ops['checks'][0]['rule_ids'].remove('P1-3')
        del evidence['P1-3']
    calls=sample.reply(monkeypatch,listing,dict(links=links),app,ops,audit,TimeoutError())
    result=model.generate(doc,tmp_path)
    assert len(result['cases']) == 2
    assert (not sample.blockers(result)) == (fault=='none')
    assert all(not r.get('scripts') for r in result['cases'])
    receipt=result['evidence']['embedded_prd_audit']
    assert receipt['source_review']['checked'] == 4
    assert len(calls[1])==1 and 'base64' not in str(calls[1])
    assert 'image_url' in str(calls[2]) and 'image_url' not in str(calls[3])
    if fault=='none':
        assert receipt['rule_count']==6 and coverage.audit_complete(result)
    if fault=='partial_extraction':
        assert receipt['source_review']['pending']==['P1.2']
        assert '不免运费' in json.loads(calls[3][-1]['text'])['acceptance_inventory'][-1]['text']
