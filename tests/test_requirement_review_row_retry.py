"""Offline, deterministic single-page PRD audit recovery and budget boundaries."""
import json
from types import SimpleNamespace

import pytest

from task_server.services import requirement_design_model as m


def audit(monkeypatch, responses, *, inherited=None, limit=None, clock=None, count=3):
    source = [dict(type='text', text=json.dumps(dict(clauses=[dict(id='P1', text='查看对应页签')])))]
    rules = [dict(id=f'P1-{i}', source='P1', text=f'第{i}项记录展示') for i in range(1, count+1)]
    cases = [dict(id=f'Batch{i}C1', source_refs=['P1'], steps=['查看页签'], title='标题',
                  expected='展示本次调整前和调整后的记录') for i in range(1, 4)]
    result = dict(cases=cases, checks={}, coverage=dict(requirements=[]), evidence={})
    requests = []

    def call(_, content, *, system_prompt):
        body = json.loads(content[-1]['text'])
        requests.append(body)
        if clock is not None:
            clock[0] += 421
        reply = responses[len(requests)-1]
        if isinstance(reply, Exception):
            raise reply
        return reply, {}, 'audit-' + str(len(requests))

    def pipeline(*args):
        result['receipt'] = m._audit_embedded_prd(result, rules, 'offline', source, unresolved=inherited or {})
        return result

    monkeypatch.setattr(m, '_call', call)
    monkeypatch.setattr(m, '_generate_design', pipeline)
    m.generate({}, None, max_model_calls=limit)
    return result, requests


def answer(first='Batch1C1', **issues):
    return dict(coverage={'P1-1': [first], 'P1-2': ['Batch2C1'], 'P1-3': []}, unsupported=issues)


def retry(cid='Batch1C1'):
    return dict(coverage={'P1-1': [cid]}, unsupported={})


def test_recover_only_bad_row_never_silently_drop_objection(monkeypatch):
    first = answer('Batch8C99', Batch2C1=['原文未约定'])
    result, calls = audit(monkeypatch, [first, retry()], limit=2)
    assert [list(c['review_template']['coverage']) for c in calls] == [['P1-1','P1-2','P1-3'], ['P1-1']]
    assert calls[0]['allowed_case_ids'] == calls[1]['allowed_case_ids']
    receipt = result['receipt']
    assert receipt['completed'] and receipt['unsupported_cases'] == {'Batch2C1': ['原文未约定']}
    assert receipt['uncovered_rule_ids'] == ['P1-2', 'P1-3']
    assert receipt['request_ids'] == ['audit-1','audit-2']
    assert receipt['review_recovery'][0]['invalid_refs'] == {'P1-1':['Batch8C99']}
    assert receipt['review_recovery'][-1]['retained'] == 3
    assert result['evidence']['model_calls'] == dict(limit=2, used=2, remaining=0)


def test_one_absent_row_and_one_malformed_repair_preserve_good_rows(monkeypatch):
    first = answer()
    del first['coverage']['P1-1']
    second = retry()
    second['coverage']['P1-1'] = [None, 'Batch1C1']
    result, calls = audit(monkeypatch, [first, second, retry()], inherited={'Batch1C1':['必须修订']})
    assert [len(c['rules']) for c in calls] == [3, 1, 1]
    assert result['receipt']['completed']
    assert result['receipt']['uncovered_rule_ids'] == ['P1-1','P1-3']


@pytest.mark.parametrize('invalid', [None, ['Batch2C1','Batch2C1'], 'Batch1C1', ['保密文本'], [{}], ['Batch1C1', 'C99']])
def test_remaining_bad_row_is_never_credited_or_counted_as_repair(monkeypatch, invalid):
    bad = answer()
    bad['coverage']['P1-1'] = invalid
    result, calls = audit(monkeypatch, [bad, retry('C99'), retry('C99')])
    receipt = result['receipt']
    assert not receipt['completed'] and receipt['reason'] == 'invalid_prd_review_case'
    assert len(calls) == 3 and receipt['missing_rule_count'] == 1
    assert '保密文本' not in json.dumps(receipt, ensure_ascii=False)
    assert not any(row['case_ids'] for row in result['coverage']['requirements'])
    verdict = m._repair_verdict(receipt, {'original'}, {'new'})
    assert not verdict['accepted'] and verdict['introduced'] is None and verdict['resolved'] is None
    assert verdict['review_recovery'][-1]['retained'] == 2


@pytest.mark.parametrize('second', [dict(coverage={'P1-2':[]}, unsupported={}),
                                    dict(coverage={'P1-1':[]}, unsupported={'C100':['问题']}),
                                    dict(coverage={'P1-1':[]}, unsupported={'Batch2C1':[None]}),
                                    TimeoutError('private')])
def test_foreign_row_unbound_objection_and_outage_block_candidate(monkeypatch, second):
    result, calls = audit(monkeypatch, [answer('C99'), second])
    assert len(calls) == 2
    assert not result['receipt']['completed'] and 'private' not in str(result['receipt'])
    assert result['receipt']['missing_rule_count'] == 1


def test_budget_exhausted_stops_before_transport_and_resets(monkeypatch):
    for _ in range(2):
        result, calls = audit(monkeypatch, [answer('C99')], limit=1)
        assert len(calls) == 1 and result['receipt']['reason'] == 'model_call_budget'
        assert m._RUN_BUDGET.get() is None
    result, calls = audit(monkeypatch, [], limit=0)
    assert not calls and result['receipt']['reason'] == 'model_call_budget'


def test_deadline_cannot_be_extended_by_recovery(monkeypatch):
    clock = [0]
    monkeypatch.setattr(m, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    result, calls = audit(monkeypatch, [answer('C99')], clock=clock)
    assert len(calls) == 1 and result['receipt']['reason'] == 'model_timeout'


@pytest.mark.parametrize('bad', [True, -1, 1.0, '40'])
def test_call_limits_are_integers(bad):
    with pytest.raises(ValueError, match='invalid_model_call_budget'):
        m.generate({}, None, max_model_calls=bad)


def test_61_row_audit_rechecks_only_the_bad_citation(monkeypatch):
    response = dict(coverage={f'P1-{i}':['Batch2C1'] for i in range(1,62)}, unsupported={})
    response['coverage']['P1-28'] = ['Batch99C1']
    fixed = dict(coverage={'P1-28':[]}, unsupported={})
    result, calls = audit(monkeypatch, [response, fixed], count=61)
    assert [len(c['rules']) for c in calls] == [61,1]
    assert result['receipt']['uncovered_rule_ids'] == ['P1-28']
    assert result['receipt']['review_recovery'][0]['retained'] == 60


def test_other_clause_case_cannot_supply_a_passing_link(monkeypatch):
    cases = [dict(id='C1', source_refs=['P2'], steps=['检查'], expected='账单显示成功')]
    result = dict(cases=cases, coverage=dict(requirements=[]), checks={})
    rules = [dict(id='P1-1', source='P1', text='账单通过')]
    bodies = []
    def call(_, content, **kw):
        bodies.append(json.loads(content[-1]['text']))
        return retry('C1'), {}, 'check'
    monkeypatch.setattr(m, '_call', call)
    receipt = m._audit_embedded_prd(result, rules, 'offline', [dict(type='text',text='{}')], unresolved={})
    assert bodies[1]['same_source_case_ids'] == {'P1-1': []}
    assert receipt['completed'] and receipt['uncovered_rule_ids']==['P1-1']
    assert receipt['review_recovery'][-1]['reason']=='source_mismatch'


def test_shared_proof_requires_identical_statement_and_every_origin():
    body = '确认调整成功后显示本次调整前后的数值'
    rules = [dict(id=f'{ref}-1', source=ref, text=body, domain='app') for ref in ['P1','P2','V1']]
    assert m._repeated_statements(rules)==[['P1-1','P2-1','V1-1']]
    proof = {'P1-1':['C1'], 'P2-1':['C1'], 'V1-1':[]}
    assert m._repeated_statements(rules,proof)==[['P1-1','P2-1']]
    proof['P2-1'] = ['C2']
    assert not m._repeated_statements(rules,proof)
    rules[1]['text'] = body.replace('成功','失败')
    rules[2]['domain'] = 'operations'
    assert not m._repeated_statements(rules)


def recover_sources(monkeypatch, limit, followup):
    calls = []
    def ask(_, content, **kwargs):
        calls.append(json.loads(content[0]['text']))
        original = {'P1.1':'context','P1.2':['P2-1'],'P1.3':'uncertain'}
        reply = followup if len(calls)==3 else original
        if isinstance(reply, Exception):
            raise reply
        return dict(links=reply), {}, 'source-'+str(len(calls))
    def run(*args):
        docs = [dict(id='P1',text='进入设置页；点击后提示成功；上限待确认？；打开记录清单')]
        rules = [dict(id='P1-1',source='P1',text='在首页进入设置页面'),
                 dict(id='P1-2',source='P1',text='点击确认后显示成功'),
                 dict(id='P1-3',source='P1',text='打开记录清单')]
        rows, receipt = m._reconcile_prd_sources_chunked('offline', docs, rules, verify_sources=True)
        return dict(evidence={}, receipt=receipt, rows=rows)
    monkeypatch.setattr(m, '_generate_design',run)
    monkeypatch.setattr(m, '_call', ask)
    result = m.generate({},None,max_model_calls=limit)
    return result['receipt'], calls


def test_source_retry_reasks_only_invalid_decisions_and_keeps_real_uncertainty(monkeypatch):
    a, calls = recover_sources(monkeypatch, 40, {'P1.1':['P1-1'],'P1.2':['P1-2']})
    assert len(calls)==3 and set(calls[2]['excerpts'])=={'P1.1','P1.2'}
    assert not a['completed'] and a['pending']==['P1.3']
    assert a['links']['P1.4']==['P1-3']
    assert a['recheck_attempts'][-1]['recovered']==2
    assert calls[2]['decision_scope']['P1']['context_allowed']==[]


@pytest.mark.parametrize('limit,reply', [(4,{}),(None,{}),(40,{'P1.4':'app'}),(40,TimeoutError('secret')),
                                        (40, {'P1.1':'context','P1.2':['P2-1']})])
def test_invalid_recovery_cannot_erase_previous_links_or_run_without_budget(monkeypatch,limit,reply):
    a, calls = recover_sources(monkeypatch,limit,reply)
    assert len(calls) == (3 if limit==40 else 2)
    assert not a['completed'] and len(a['pending'])==3
    assert a['links']=={'P1.4':['P1-3']} and 'secret' not in str(a)


def repeated_design():
    from test_design_sync_threshold import sample
    draft = sample(20,19)
    draft['cases'][0]['source_refs'].append('V1')
    rows = draft['coverage']['requirements']
    rows[1].update(text='保存后刷新页面显示本次成功调整的数值')
    rows[2].update(text=rows[1]['text'], source='V1', audit_rule='V1-1')
    draft['evidence']['embedded_prd_audit']['shared_proof_groups'] = [['P1-1','V1-1']]
    return draft


def test_repeated_confirmed_proof_cannot_inflate_delivery_threshold():
    from test_design_sync_threshold import seal, summary
    draft = repeated_design()
    result = summary(seal(draft))
    assert (result['covered'],result['total'])==(18,19)
    assert not result['eligible'] and not result['met'] and result['missing']==['P1-20']
    assert draft['evidence']['embedded_prd_audit']['rule_count']==20


@pytest.mark.parametrize('invalid', ['different','overlap','unknown','gap','empty','same_source'])
def test_bad_shared_proof_groups_never_shrink_missing_count(invalid):
    from test_design_sync_threshold import seal, summary
    draft = repeated_design()
    groups = draft['evidence']['embedded_prd_audit']['shared_proof_groups']
    rows = draft['coverage']['requirements']
    if invalid=='different':
        rows[2]['text'] += '，显示最新状态'
    if invalid=='overlap':
        groups.append(groups[0])
    if invalid=='unknown':
        groups[0].append('P9-999')
    if invalid=='gap':
        groups[0].append('P1-20')
    if invalid=='empty':
        groups[0]=[]
    if invalid=='same_source':
        rows[2]['source']='P1'
    assert not summary(seal(draft))


def test_rule_allowlist_is_in_first_prompt_and_recheck_drops_unrelated_cases(monkeypatch):
    cases = [dict(id=f'C{i}', source_refs=[f'P{i}'], steps=['查看结果'], expected='保存后显示确认状态')
             for i in (1,2)]
    rules = [dict(id=f'P{i}-1',source=f'P{i}', text='保存后可见') for i in (1,2)]
    bodies = []
    def ask(_, content, **kwargs):
        bodies.append(json.loads(content[-1]['text']))
        if len(bodies)==1:
            return dict(coverage={'P1-1':['C1','C2'],'P2-1':['C2']},unsupported={'C2':['未明确说明']}), {}, 'first'
        return retry('C1'), {}, 'second'
    monkeypatch.setattr(m, '_call', ask)
    result = dict(cases=cases, coverage=dict(requirements=[]), checks={})
    receipt = m._audit_embedded_prd(result, rules, 'offline', [dict(type='text',text='{}')], recover_rows=True)
    assert bodies[0]['same_source_case_ids']=={'P1-1':['C1'],'P2-1':['C2']}
    assert bodies[1]['allowed_case_ids']==['C1'] and [c['id'] for c in bodies[1]['cases']]==['C1']
    assert receipt['completed'] and receipt['uncovered_rule_ids']==['P2-1']
    assert receipt['unsupported_cases']=={'C2':['未明确说明']}


def followup_design(monkeypatch, tmp_path, *, final='valid', limit=40):
    """The first revision adds real links but also one unsupported assertion."""
    from task_server.services import ui_case_draft_service
    source = dict(title='调整记录', app='AA', version='v1', clauses=[dict(id='P1',
                  text='【补充确认】查看当前值，调整成功后展示记录，单位为毫米。')], prototypes=[],
                  material_scope='refreshed', requirement_ref={'requirement_id':'example'},
                  confirmed_source_ids=['P1'])
    rules = [dict(id=f'P1-{i}', source='P1', text=text) for i, text in enumerate(
        ['查看当前值','调整成功后展示记录','数值单位为毫米'], 1)]

    def check(i, title, expected, replaces=()):
        return dict(title=title, expected=expected, precondition='已登录并存在一条调整记录',
                    steps=['以测试账号进入记录页', '对照已知记录核对对应字段'],
                    rule_ids=[f'P1-{i}'], evidence='保存页面截图', replaces=list(replaces))
    first = m._manual_supplement(dict(checks=[check(1,'查看当前值','显示调整后的数值')], questions=[]), rules)
    second = dict(checks=[check(2,'新增记录','成功调整后增加一条历史记录'),
                          check(3,'单位显示','单位可以省略')], questions=[])
    third = dict(checks=[check(3,'核对显示单位','记录值旁显示毫米单位',
                               ['RepairC2'] if final!='forgot' else [])], questions=[])
    def review(current, history, unit, **issues):
        return dict(coverage={'P1-1':current, 'P1-2':history, 'P1-3':unit}, unsupported=issues)
    last = review(['C1'], [] if final=='regression' else ['RepairC1'], ['RecheckC1'])
    if final=='disputed':
        last['unsupported']={'RecheckC1':['仍存在错误断言']}
    if final=='outage':
        last=TimeoutError('never print this')
    replies = iter([review(['C1'],[],[]), second,
                    review(['C1'],['RepairC1'],['RepairC2'], RepairC2=['不允许省略单位']), third, last])
    bodies = []
    def answer(_, content, **kwargs):
        bodies.append(json.loads(content[-1]['text']))
        reply=next(replies)
        if isinstance(reply, Exception):
            raise reply
        return reply, {}, f'local{len(bodies)}'
    monkeypatch.setattr(m, '_inventory_embedded_prd', lambda *a: (rules, []))
    monkeypatch.setattr(m, '_reconcile_prd_sources_chunked', lambda *a,**kw: (rules,dict(completed=True)))
    def generate_first(*args, api_review, **kwargs):
        api_review.update(reads=set(), targets={}, unbound=set(), claims={})
        return first, {}, 'initial'
    monkeypatch.setattr(m, '_generate_embedded_prd', generate_first)
    monkeypatch.setattr(ui_case_draft_service, '_top3_examples', lambda *a: [])
    monkeypatch.setattr(m, '_call', answer)
    return m.generate(source, tmp_path, max_model_calls=limit), bodies


def test_bounded_second_repair_retains_first_gains_and_reaudits_all_rules(monkeypatch,tmp_path):
    design, calls=followup_design(monkeypatch,tmp_path)
    assert len(calls)==5
    assert [c['id'] for c in calls[3]['rejected_cases']]==['RepairC2']
    assert [r['id'] for r in calls[3]['required_rules']]==['P1-3']
    assert len(calls[4]['rules'])==3
    assert [c['id'] for c in design['cases']]==['C1','RepairC1','RecheckC1']
    assert [r['accepted'] for r in design['evidence']['repairs']]==[False,True]
    assert design['evidence']['model_calls']['used']==5


@pytest.mark.parametrize('final', ['outage','forgot','disputed','regression'])
def test_second_repair_cannot_drop_a_gain_or_clear_an_unresolved_objection(monkeypatch,tmp_path,final):
    design, calls=followup_design(monkeypatch,tmp_path,final=final)
    assert len(calls)==5
    assert [c['id'] for c in design['cases']]==['C1']
    assert all(not r['accepted'] for r in design['evidence']['repairs'])
    assert design['evidence']['repairs'][0]['candidate']['uncovered_rule_ids']==['P1-3']
    assert 'never print this' not in str(design)


@pytest.mark.parametrize('limit',[None,3,6])
def test_no_extra_design_attempt_without_explicit_room_for_reaudit(monkeypatch,tmp_path,limit):
    design, calls=followup_design(monkeypatch,tmp_path,limit=limit)
    assert len(calls)==3 and [c['id'] for c in design['cases']]==['C1']


def bulk_claim():
    return dict(coverage={'P1-1':['Batch1C1','Batch2C1'], 'P1-2':['Batch2C1','Batch1C1'],
                          'P1-3':['Batch1C1','Batch2C1'], 'P1-4':['Batch3C1']}, unsupported={})


def test_bulk_links_are_rechecked_without_losing_an_independent_rule(monkeypatch):
    revised = answer()
    result, calls = audit(monkeypatch, [bulk_claim(), revised], count=4, limit=2)
    assert [len(c['rules']) for c in calls]==[4,3]
    assert result['receipt']['completed'] and result['receipt']['uncovered_rule_ids']==['P1-3']
    assert result['receipt']['review_recovery'][0]['reason']=='repeated_case_set'
    assert result['coverage']['requirements'][-1]['case_ids']==['Batch3C1']


@pytest.mark.parametrize('mode', ['absent','irrelevant','identical','verified','wrong_case','missing'])
def test_shared_checks_need_distinct_locatable_evidence_only_when_repeated(monkeypatch,mode):
    repeated = bulk_claim()
    del repeated['coverage']['P1-4']
    if mode!='absent':
        quotes = ['本次调整前','调整后的记录','展示本次调整前和调整后的记录']
        if mode=='identical':
            quotes = ['展示本次调整前和调整后的记录']*3
        repeated['proof']={k:dict.fromkeys(ids,q) for (k,ids),q in zip(repeated['coverage'].items(),quotes)}
        if mode=='irrelevant':
            repeated['proof']['P1-2']['Batch1C1']='不在原有用例的预期中'
        if mode=='wrong_case':
            repeated['proof']['P1-2']['Batch3C1']='调整后'
        if mode=='missing':
            del repeated['proof']['P1-2']['Batch1C1']
    result, calls = audit(monkeypatch, [bulk_claim(), repeated], count=4, limit=2)
    assert len(calls)==2
    held = result['receipt']['uncovered_rule_ids']
    assert result['receipt']['completed']
    if mode=='verified':
        assert not held
    elif mode in ('identical','absent'):
        assert held==['P1-1','P1-2','P1-3']
    else:
        assert held==['P1-2']


def test_unchanged_bulk_claim_at_budget_exhaustion_keeps_only_valid_independent_rows(monkeypatch):
    result, calls = audit(monkeypatch, [bulk_claim()], count=4, limit=1)
    assert len(calls)==1
    assert result['receipt']['uncovered_rule_ids']==['P1-1','P1-2','P1-3']
    assert result['receipt']['review_recovery'][-1]['reason']=='unverified_case_set'
    assert result['coverage']['requirements'][-1]['case_ids']==['Batch3C1']


def test_revision_ids_preserve_numbered_page_without_storing_untrusted_text():
    for cid in ('Repair12_C1', 'Recheck7_C2', 'Batch2C5'):
        assert m._review_id(cid)==cid
    assert m._review_id('Repair5_任意原文')=='<invalid>'
    assert m._review_id('arbitrary_user_text123')=='<invalid>'


def test_detached_revision_is_available_only_for_comparison(monkeypatch,tmp_path):
    result, calls=followup_design(monkeypatch,tmp_path,final='outage')
    snapshot=result['evidence']['pending_revision']
    assert len(snapshot['cases'])==3 and len(result['cases'])==1
    assert snapshot['links']['P1-2']==['RepairC1']
    assert snapshot['links']['P1-3']==[]
    assert snapshot['objections']=={'RepairC2':['不允许省略单位']}
    assert all({'scripts','plan','navigation','api_scenarios'}.isdisjoint(c) for c in snapshot['cases'])


def _long_mobile_review(monkeypatch, count, modify, *, limit=20, verified=True, desktop=False):
    chunks = (count + 47) // 48
    rules = [dict(id=f'P{i//48+1}-{i%48+1}', source=f'P{i//48+1}', text=f'核对第{i+1}个状态')
             for i in range(count)]
    cases = [dict(id=f'C{i}', source_refs=[f'P{i}'], title='检查状态', steps=['逐个检查'],
                  expected='状态与触发动作对应') for i in range(1, chunks+1)]
    cases += [dict(id='Shared', source_refs=[f'P{i}' for i in range(1, chunks+1)], title='通用状态',
                   steps=['读取状态'], expected='状态和提示同时刷新')]
    doc = {'design_target':'desktop_client'} if desktop else {}
    source = [dict(type='text', text=json.dumps(doc))]
    for i in range(7):
        source.extend([dict(type='text', text=json.dumps(dict(id=f'V{i+1}'))), dict(type='image_url')])
    calls = []
    result = dict(cases=cases, checks={}, coverage=dict(requirements=[]), evidence={})

    def request(_, content, **kwargs):
        body = json.loads(content[-1]['text'])
        calls.append(body)
        links = {r['id']: ['C'+r['source'][1:]] for r in body['rules']}
        issues = {}
        modify(len(calls), links, issues)
        return dict(coverage=links, unsupported=issues), {}, f'R{len(calls)}'

    def generate(*args):
        result['receipt'] = m._audit_embedded_prd(result, rules, 'offline', source,
                                                   recover_rows=verified, unresolved={})
        return result

    monkeypatch.setattr(m, '_call', request)
    monkeypatch.setattr(m, '_generate_design', generate)
    m.generate({}, None, max_model_calls=limit)
    return result, calls


@pytest.mark.parametrize('count', [148, 312])
def test_mobile_audit_rechecks_two_scattered_rows_across_groups(monkeypatch, count):
    def change(n, links, issues):
        if n==1:
            links['P1-6']=['Unknown']
            links['P1-8']=['Shared']
        if n==3:
            links['P2-9']=['C1']
            issues['Shared']=['跨组用例仍有异议']

    result, calls = _long_mobile_review(monkeypatch, count, change)
    a = result['receipt']
    assert a['completed'] and a['uncovered_rule_ids']==['P1-8']
    assert a['unsupported_cases']=={'Shared':['跨组用例仍有异议']}
    assert [r['retained'] for r in a['review_recovery']]==[47,48,95,96]
    assert [list(calls[k]['same_source_case_ids']) for k in (1,3)]==[['P1-6'],['P2-9']]
    assert len(calls)==(count+47)//48+2


@pytest.mark.parametrize('kind', ['foreign_rule','foreign_objection','budget','late_timeout','retry_limit'])
def test_mobile_group_failure_is_diagnostic_only(monkeypatch, kind):
    def change(n, links, issues):
        if n==1:
            links['P1-6']=['Unknown']
        if n==3 and kind=='foreign_rule':
            links['P1-4']=['C1']
        if n==3 and kind=='foreign_objection':
            issues['C1']=['不在本批']
        if n==4 and kind=='late_timeout':
            raise TimeoutError('secret')
        if n==3 and kind in ('budget','retry_limit'):
            links['P2-2']=['Unknown']
        if n==5 and kind=='retry_limit':
            links['P3-1']=['Unknown']

    result, calls = _long_mobile_review(monkeypatch, 148, change, limit=3 if kind=='budget' else 20)
    a = result['receipt']
    assert not a['completed'] and not any(r['case_ids'] for r in result['coverage']['requirements'])
    assert a['missing_rule_count']==148-{'budget':95,'late_timeout':96,'retry_limit':143}.get(kind,48)
    assert len(calls)=={'retry_limit':5,'late_timeout':4}.get(kind,3)
    assert 'secret' not in str(a)


@pytest.mark.parametrize('limit', [4,5])
def test_bulk_claims_reserve_remaining_mobile_batches(monkeypatch,limit):
    def change(n, links, issues):
        if n==2:
            for k in ('P2-2','P2-3','P2-4'):
                links[k]=['C2','Shared']

    result, calls = _long_mobile_review(monkeypatch, 148, change, limit=limit)
    a=result['receipt']
    assert a['completed'] and len(calls)==limit
    assert a['uncovered_rule_ids']==(['P2-2','P2-3','P2-4'] if limit==4 else [])
    if limit==5:
        assert calls[2]['recheck_case_sets']==['P2-2','P2-3','P2-4']
        assert a['review_recovery'][0]['retained']==93


@pytest.mark.parametrize('options', [dict(limit=None),dict(verified=False),dict(desktop=True)])
def test_unverified_or_unbudgeted_or_desktop_groups_keep_original_protocol(monkeypatch,options):
    result, calls = _long_mobile_review(monkeypatch, 148, lambda *args:None, **options)
    assert result['receipt']['completed']
    assert all('same_source_case_ids' not in body for body in calls)


def test_mobile_batch_reread_does_not_restart_page_clock(monkeypatch):
    clock = [0]
    monkeypatch.setattr(m, 'time', SimpleNamespace(monotonic=lambda: clock[0]))

    def change(n, links, issues):
        clock[0] += 211
        if n==2:
            links['P2-1']=['Unknown']

    result, calls = _long_mobile_review(monkeypatch, 148, change)
    a = result['receipt']
    assert len(calls)==2 and a['reason']=='model_timeout' and not a['completed']
    assert a['missing_rule_count']==53 and a['review_recovery'][-1]['retained']==95
    assert not any(r['case_ids'] for r in result['coverage']['requirements'])
