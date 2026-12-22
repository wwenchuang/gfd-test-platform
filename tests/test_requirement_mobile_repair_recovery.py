"""Offline platform generation and re-audit. A draft with diagnostics is never a pass."""
from copy import deepcopy
import json

import pytest

from task_server.services import requirement_coverage as cv, requirement_design_model as m
from test_design_local_source_isolation import MATERIAL, RULE, draft
from test_requirement_skill_embedded_api_design import scene
from test_design_sync_threshold import sample


def correction(rule, replaces=()):
    return dict(rule_ids=rule, replaces=list(replaces), title='返回设备详情',
                precondition='从设备详情进入设置', steps=['点击返回'], expected='恢复设备详情页',
                evidence='记录返回后的页面')


def run_design(monkeypatch, tmp_path, *, api=None, fixes=None, repeat=False, review_error=False):
    from task_server.services import ui_case_draft_service as ui
    monkeypatch.setattr(ui, '_top3_examples', lambda *a, **kw: [])
    monkeypatch.setattr(m, 'dashscope_text_model', lambda: 'offline')
    rules = [RULE, dict(RULE, id='P6-2', text='点击返回后恢复设备详情页')]
    monkeypatch.setattr(m, '_inventory_embedded_prd', lambda *a: (rules, []))
    review = dict(completed=True, checked=2, added=[], pending=[], links={'P6.1':['P6-1'], 'P6.2':['P6-2']})
    monkeypatch.setattr(m, '_reconcile_prd_sources_chunked', lambda *a, **kw: (rules, review))
    source = dict(deepcopy(MATERIAL), prototypes=[], material_scope='refreshed', confirmed_source_ids=['P12'],
                  requirement_ref=dict(requirement_id='123'))
    source['clauses'][0]['text'] += '。' + rules[1]['text']
    initial = draft()
    initial['points'].pop()
    initial['points'][0]['refs'].append('P12')
    initial['cases'].pop()
    if api is not None:
        initial['cases'][0]['api_scenarios'] = api
    sequence = []
    def reply(_, content, *, system_prompt):
        req = json.loads(content[-1]['text'])
        if 'required_rules' in req:
            sequence.append('repair')
            assert [r['id'] for r in req['required_rules']] == ['P6-2']
            result = dict(checks=fixes or [correction(['P6-2'])], questions=[])
        elif 'review_template' in req:
            again = 'audit' in sequence
            sequence.append('audit')
            if again and review_error:
                raise TimeoutError()
            assert [r['id'] for r in req['rules']] == ['P6-1', 'P6-2']
            assert all('不可信' not in c['title'] for c in req['cases'])
            result = dict(coverage={'P6-1':[] if again and repeat else ['C1'],
                                    'P6-2':[req['cases'][-1]['id']] if again else []}, unsupported={})
        else:
            sequence.append('design')
            assert 'acceptance_inventory' in req
            result = initial
        return deepcopy(result), {}, 'offline'
    monkeypatch.setattr(m, '_call', reply)
    return m.generate(source, tmp_path), sequence


@pytest.mark.parametrize('api', [
    [dict(scene('P6'), steps=[])], {'bad':'list'}, [dict(scene('P6'), path='/made-up')],
])
def test_quarantined_api_does_not_cancel_other_repairs_or_waive_sync(monkeypatch, tmp_path, api):
    result, steps = run_design(monkeypatch, tmp_path, api=api)
    assert steps == ['design','audit','repair','audit']
    assert len(result['cases']) == 2
    assert not result['cases'][0].get('api_scenarios')
    assert result['evidence']['embedded_prd_audit']['format_issues']
    assert result['checks']['partial'] and not result['checks']['draft_complete']
    assert not cv.design_sync_coverage(result, {'design_sync_policy':cv.DESIGN_SYNC_POLICY}, cv.review_gaps(result))


@pytest.mark.parametrize('bad', [['P6'], ['P7-1'], ['P6-1','V9-9'], ['P6-2', None], [], 'P6-1,P6-2'])
@pytest.mark.parametrize('valid', [['P6-2'], ['P6-2','P6-2'], 'P6-2'])
def test_unsupported_citation_cannot_taint_valid_sibling(monkeypatch, tmp_path, bad, valid):
    fixes = [dict(correction(bad),title='不可信'),correction(valid)]
    result, steps = run_design(monkeypatch, tmp_path, fixes=fixes)
    assert steps == ['design','audit','repair','audit']
    assert [r['title'] for r in result['cases']] == ['打开入口 1','返回设备详情']
    assert result['evidence']['audit_sha256'] == cv.audit_fingerprint(result)
    summary = cv.design_sync_coverage(result, {'design_sync_policy':cv.DESIGN_SYNC_POLICY},cv.review_gaps(result))
    assert summary['eligible'] and summary['covered'] == 2
    assert any(item.get('rejected_checks') == 1 for item in result['evidence']['repairs'])


@pytest.mark.parametrize('error', ['lost','timeout','none'])
def test_failed_or_regressive_repair_keeps_prior_draft(monkeypatch, tmp_path, error):
    bad = correction(['P9-1'])
    fixes = [bad] if error == 'none' else [bad, correction(['P6-2'])]
    result, steps = run_design(monkeypatch, tmp_path, fixes=fixes, repeat=error=='lost',review_error=error=='timeout')
    assert steps.count('audit') == (1 if error == 'none' else 2)
    assert [r['id'] for r in result['cases']] == ['C1']
    assert result['evidence']['embedded_prd_audit']['uncovered_rule_ids'] == ['P6-2']


def test_distinct_same_text_rule_ids_and_questions_cannot_hide_regressions():
    d = sample(2, 0)
    # Re-evaluation takes place before the final evidence fingerprint is sealed.
    del d['evidence']
    for r in d['coverage']['requirements']:
        if r.get('audit_rule'):
            r['subject'] = '状态出现'
    before = m._design_coverage_gaps(d)
    assert len(before) == 2
    d['coverage']['requirements'][-2]['case_ids'] = ['C1']
    assert m._design_coverage_gaps(d) < before
    d['questions'] = ['时间待确认']
    before = m._design_coverage_gaps(d)
    d['questions'] = ['权限待确认']
    assert m._design_coverage_gaps(d) - before


@pytest.mark.parametrize('bad_kind',['unknown_rule','unknown_case','no_replaces','bad_steps'])
def test_replacement_group_is_atomic_even_when_a_sibling_has_a_bad_link(monkeypatch, bad_kind):
    src = [dict(type='text', text=json.dumps(MATERIAL))]
    original = draft(['P6'])
    rules = [RULE, dict(RULE, id='P6-2', text='返回设备详情页')]
    audit = dict(uncovered_rule_ids=['P6-2'],unsupported_cases={'C1':['无依据的前提']})
    bad = correction(['P6-1'], ['C1'])
    if bad_kind == 'unknown_rule':
        bad['rule_ids'] = ['P6-99']
    elif bad_kind == 'unknown_case':
        bad['replaces'] += ['C9']
    elif bad_kind == 'bad_steps':
        bad['steps'] = []
    else:
        bad.pop('replaces')
        bad['rule_ids'] = []
    proposals = [bad, correction(['P6-1'],['C1']), correction(['P6-2'])]
    def respond(*a, **kw):
        return dict(checks=deepcopy(proposals),questions=['时间待定']), {}, 'offline'
    monkeypatch.setattr(m, '_call', respond)
    log = []
    after = m._repair_embedded_prd(original, rules, audit, 'offline',source_content=src, recovery=log)
    assert after['cases'][:2] == original['cases'] and len(after['cases']) == 3
    assert after['questions'] == ['时间待定']
    assert log[-1]['rejected_checks'] == 2


def test_text_heavy_repair_uses_bounded_pages_and_keeps_good_pages(monkeypatch):
    src = [dict(type='text', text=json.dumps(MATERIAL))]
    rules = [dict(RULE, id=f'P6-{n}') for n in range(1,40)]
    audit = dict(uncovered_rule_ids=[r['id'] for r in rules], unsupported_cases={})
    seen = []
    def respond(_, content, **kw):
        req = json.loads(content[-1]['text'])
        ids = [r['id'] for r in req['required_rules']]
        assert req['allowed_rule_ids'] == ids and len(ids) <= 18
        seen.extend(ids)
        return dict(checks=[correction([rid if len(seen)!=36 else 'P6-1']) for rid in ids],questions=[]), {}, 'offline'
    monkeypatch.setattr(m, '_call', respond)
    log = []
    after = m._repair_embedded_prd(dict(points=[],cases=[],questions=[]),rules,audit,'offline',
                                    source_content=src,recovery=log)
    assert seen == audit['uncovered_rule_ids']
    assert len(after['cases']) == 21 and sum(item['rejected_checks'] for item in log) == 18


def test_platform_reconciliation_visits_proven_layout_including_filtered_context(monkeypatch, tmp_path):
    from test_requirement_picture_context import attribution_rows
    from task_server.services import ui_case_draft_service as ui
    docs = attribution_rows() + [dict(id='P3', text='【PRD 文档表格 · 需求范围 第 1 行】范围 ｜ 说明')]
    source = dict(title='设备状态', app='example',version='1',prototypes=[], material_scope='refreshed',
                  requirement_ref={'requirement_id':'123'},clauses=docs)
    monkeypatch.setattr(ui,'_top3_examples',lambda *a: [])
    monkeypatch.setattr(m, 'dashscope_text_model',lambda: 'offline')
    monkeypatch.setattr(m, '_inventory_embedded_prd', lambda *a: (
        [dict(RULE, id='P1-1',source='P1')], [dict(source='P3',domain='reference',text='表头')]))
    # Source verification enabled on a connected request with confirmed material.
    source['clauses'].append(dict(id='P4', text='【补充确认】以显示文案为准'))
    source['confirmed_source_ids'] = ['P4']
    class Visited(Exception):
        pass
    def verify(_, business, rules, **kw):
        assert [c['id'] for c in business] == ['P1','P2','P4']
        assert set(kw.get('layout',{})) >= {'P1.2','P1.5'}
        raise Visited
    monkeypatch.setattr(m, '_reconcile_prd_sources_chunked',verify)
    with pytest.raises(Visited):
        m.generate(source, tmp_path)


def test_api_identifiers_and_operating_questions_are_unambiguous(monkeypatch):
    from test_requirement_skill_embedded_api_design import scoped, answer, QUERY
    value = answer()
    value['cases'][0]['api_scenarios'] = [scene('P1-1')]
    _, [(body, prompt)] = scoped(monkeypatch,[('P1',QUERY,'app')],[value])
    assert body['api_read_reviews']==['P1-1']
    assert body['api_sources_by_rule']=={'P1-1':'P1'}
    assert '不用其他用例的来源、图片编号或规则编号' not in prompt
    assert '执行准备' in prompt and '研发报文' in prompt


@pytest.mark.parametrize('fault',['whitespace','single_text','kind'])
def test_only_cosmetic_api_drift_recovers_before_independent_review(monkeypatch,tmp_path,fault):
    item = scene('P6')
    if fault == 'whitespace':
        item.update(title=' '+item['title']+' ',steps=[' '+s for s in item['steps']])
    elif fault=='kind':
        item['kind'] = 'Consistency'
    else:
        item['steps'] = '按账号核对本周明细'
    result, steps = run_design(monkeypatch,tmp_path,api=[item])
    assert steps == ['design','audit','repair','audit']
    actual = result['cases'][0]['api_scenarios'][0]
    assert actual == dict(scene('P6'), steps=['按账号核对本周明细'] if fault=='single_text' else scene()['steps'])
    assert not result['evidence']['embedded_prd_audit'].get('format_issues')


def test_business_link_cannot_silently_replace_a_verified_api_query():
    source = sample(2, 1)
    del source['evidence']
    source['cases'][0]['api_scenarios'] = [scene('P1')]
    source['cases'].append(dict(source['cases'][0], id='UI2',api_scenarios=[]))
    audit = dict(reads={'P1'}, targets={'P1-1':'P1'}, unbound=set(), claims={})
    old = deepcopy(source)
    before = m._design_coverage_gaps(source, api_review=audit)
    assert source == old and before
    source['checks']['partial'] = False
    rows = source['coverage']['requirements']
    rows[-1]['case_ids'] = ['UI2']
    good = m._design_coverage_gaps(source, api_review=audit)
    assert good < before
    rows[-2]['case_ids'] = ['UI2']
    new = m._design_coverage_gaps(source, api_review=audit)
    assert new - before and not m._repair_verdict(dict(completed=True),before,new)['accepted']


def test_api_checked_against_its_own_assertions_only(monkeypatch):
    question = '任务被取消后接口记录状态为取消'
    entry = dict(id='P1-1',source='P1',text=question,domain='app',kind='text')
    case = dict(id='C1', title='核对状态', source_refs=['P1'], precondition='有已取消任务', steps=['查询任务'],
                expected='记录为已取消', plan=dict(kind='api',platforms=['service']))
    def offline(_,content,*,system_prompt):
        assert '接口用例未检查界面' in system_prompt
        return dict(coverage={'P1-1':['C1']},unsupported={}),{},'offline'
    monkeypatch.setattr(m,'_call',offline)
    result=dict(cases=[case], coverage=dict(requirements=[]), checks={})
    content=[dict(type='text',text=json.dumps(dict(clauses=[dict(id='P1',text=question)])))]
    review=m._audit_embedded_prd(result,[entry],'offline',content)
    assert review['completed'] and not review['uncovered_rule_ids']
