"""Focused mobile repairs may locate a missed assertion, never inherit its link."""
from copy import deepcopy
import json
import socket

import pytest

from task_server.services import requirement_design_model as model


RULE = 'P1-1'
CID = 'RepairC1'
TEXT = '打开面板后，显示当前设备状态。'
STEP = '打开面板查看当前设备'
EXPECTED = '显示当前设备状态'
API = dict(kind='consistency', source_ref='P1', title='核对当前设备',
           precondition='已连接设备', steps=['查询当前设备'], expected='返回当前设备状态')


def review(monkeypatch, *, prior=None, primary=None, secondary=None, changes=None, case=None,
           options=None, context=None, tag='read-2', text=TEXT, recover=True, initial=False,
           linked=False, fail=False):
    def deny(*args, **kwargs):
        pytest.fail('network request')

    monkeypatch.setattr(socket.socket, 'connect', deny)
    budget = dict(continuation=True, targeted=True, reuse_verified=True, limit=10, used=0,
                  confirmations=[], design_candidates={CID: [RULE]})
    budget.update(options or {})
    frozen = deepcopy(budget)
    doc = dict(clauses=[dict(id='P1', text=text), dict(id='P2', text='打开列表查看设备数量')],
               operator_decisions=[])
    doc.update(context or {})
    content = [dict(type='text', text=json.dumps(doc))]
    current = dict(id=CID, title='设备状态', precondition='设备已连接', steps=[STEP],
                   source_refs=['P1'], expected=EXPECTED, plan=dict(kind='manual'))
    current.update(case or {})
    rules = [dict(id=RULE, source='P1', text=text, domain='app')]
    result = dict(cases=[current], coverage=dict(requirements=[]), checks={})
    reads = []

    def ask(engine, blocks, *, system_prompt):
        payload = json.loads(blocks[-1]['text'])
        if 'coverage' in payload['review_template']:
            return dict(coverage={RULE: [CID] if linked else []}, unsupported=primary or {}), {}, 'read-1'
        assert payload['candidates'] == {RULE: [CID]}
        assert blocks[0] == content[0]
        reads.append(payload)
        if fail:
            raise TimeoutError()
        proof = dict(case=CID, step=current['steps'][0], expected=current['expected'], quote=text)
        proof.update(changes or {})
        return dict(links={RULE: [proof]}, unsupported=secondary or {}), {}, tag

    monkeypatch.setattr(model, '_call', ask)
    token = model._RUN_BUDGET.set(budget)
    try:
        audit = model._audit_embedded_prd(result, rules, 'offline', content,
                                          unresolved=None if initial else prior or {}, recover_rows=recover)
    finally:
        model._RUN_BUDGET.reset(token)
    assert budget == dict(frozen, used=frozen['used'] + 1 + len(reads))
    assert audit['completed']
    row = next(r for r in result['coverage']['requirements'] if r.get('audit_rule') == RULE)
    assert bool(row['case_ids']) == (RULE not in audit['uncovered_rule_ids'])
    return row['case_ids'], audit, reads, result


@pytest.mark.parametrize('initial', [False, True])
def test_equal_verbatim_evidence_on_first_and_repaired_drafts(monkeypatch, initial):
    ids, audit, reads, _ = review(monkeypatch, initial=initial, options=dict(limit=4))
    assert ids == [CID] and len(reads) == 1
    assert audit['request_ids'] == ['read-1', 'read-2']
    proof, = audit['mobile_second_read'][0]['links'][RULE]
    assert proof == dict(case=CID, step=STEP, expected=EXPECTED, quote=TEXT)


@pytest.mark.parametrize('options', [
    dict(limit=3), dict(targeted=False), dict(continuation=False), dict(reuse_verified=False),
    dict(design_candidates={}), dict(design_candidates={CID: ['P1-2']}),
    dict(confirmations=['另一版确认条件']),
])
def test_only_explicit_frozen_continuations_with_room(monkeypatch, options):
    ids, _, reads, _ = review(monkeypatch, options=options)
    assert not ids and not reads


def test_standard_and_already_linked_repairs_make_no_extra_requests(monkeypatch):
    ids, _, calls, _ = review(monkeypatch, recover=False)
    assert not ids and not calls
    ids, _, calls, _ = review(monkeypatch, linked=True)
    assert ids == [CID] and not calls


@pytest.mark.parametrize('stage', ['prior', 'primary', 'secondary'])
def test_no_disputed_assertion_can_gain_a_repair_link(monkeypatch, stage):
    ids, audit, reads, _ = review(monkeypatch, **{stage: {CID: ['材料未定义该结果']}})
    assert not ids and CID in audit['unsupported_cases']
    assert len(reads) == (1 if stage == 'secondary' else 0)


@pytest.mark.parametrize('case', [
    dict(source_refs=['P2']), dict(expected='符合预期'), dict(api_outcome_gaps=[dict(source='P1')]),
    dict(api_scenarios=[dict(API, expected='HTTP 200')]),
    dict(api_scenarios=[dict(API, source_ref='P2')]), dict(plan=dict(kind='api')),
    dict(review_note='待核实'), dict(unexpected_navigation=True),
])
def test_no_read_for_ineligible_or_invalid_api_case(monkeypatch, case):
    ids, _, reads, _ = review(monkeypatch, case=case, options=dict(design_api_refs={CID: [RULE]}))
    assert not ids and not reads


@pytest.mark.parametrize('refs', [[], ['P1-2'], [RULE, RULE], [RULE]])
def test_embedded_api_needs_its_own_valid_rule_binding(monkeypatch, refs):
    ids, _, reads, _ = review(monkeypatch, case=dict(api_scenarios=[API]),
                              options=dict(design_api_refs={CID: refs}))
    assert bool(ids) == bool(reads) == (refs == [RULE])


@pytest.mark.parametrize('override', [
    dict(changes={'quote': '打开列表查看设备数量'}), dict(changes={'quote': '当前设备状态'}),
    dict(changes={'case': 'C1'}), dict(changes={'step': '打开面板'}),
    dict(changes={'expected': '显示当前设备'}), dict(tag='read-1'), dict(tag=''), dict(fail=True),
])
def test_partial_replayed_and_missing_proofs_remain_gaps(monkeypatch, override):
    ids, audit, reads, _ = review(monkeypatch, **override)
    assert not ids and len(reads) == 1 and audit['uncovered_rule_ids'] == [RULE]


def test_quoted_case_still_needs_boundary_and_separate_api_evidence(monkeypatch):
    ids, audit, reads, _ = review(monkeypatch, text='每个自然周成功学习至少7次可以参与。',
                                 case=dict(precondition='本周学习7次', steps=['查看报名资格'], expected='能够提交报名'))
    assert len(reads) == 1 and not ids and '低于' in audit['boundary_gaps'][RULE]
    ids, _, _, result = review(monkeypatch)
    assert ids == [CID]
    issues, _ = model._api_design_gaps(result, dict(reads={'P1'}, targets={RULE:'P1'}, unbound=set()))
    assert issues == {'P1'}


@pytest.mark.parametrize('size', [9, 49])
def test_later_page_dispute_and_excessive_scope_never_fill_a_gap(monkeypatch, size):
    rules = [dict(id=f'P1-{i+1}', source='P1', text=TEXT) for i in range(size)]
    keys = [r['id'] for r in rules]
    case = dict(id=CID, source_refs=['P1'], steps=[STEP], expected=EXPECTED, plan=dict(kind='manual'))
    design = dict(cases=[case], coverage=dict(requirements=[]), checks={})
    doc = dict(clauses=[dict(id='P1', text=TEXT)], operator_decisions=[])
    content = [dict(type='text', text=model._json(doc))]
    calls = []

    def ask(engine, blocks, *, system_prompt):
        page = json.loads(blocks[-1]['text'])
        calls.append(page)
        proof = dict(case=CID, step=STEP, expected=EXPECTED, quote=TEXT)
        rows = {rid: [proof] if rid == RULE else [] for rid in page['candidates']}
        issues = {} if len(calls) == 1 else {CID: ['材料没有该结果']}
        return dict(links=rows, unsupported=issues), {}, f'page{len(calls)}'

    monkeypatch.setattr(model, '_call', ask)
    monkeypatch.setattr(model, '_review_rule_groups',
                        lambda *a, **k: ({rid: [] for rid in keys}, {}, ['primary']))
    token = model._RUN_BUDGET.set(dict(continuation=True, targeted=True, reuse_verified=True,
                                       design_candidates={CID: keys}, limit=12, used=1))
    try:
        audit = model._audit_embedded_prd(design, rules, 'offline', content, unresolved={}, recover_rows=True)
    finally:
        model._RUN_BUDGET.reset(token)
    assert len(calls) == (2 if size == 9 else 0)
    assert audit['completed'] and audit['uncovered_rule_ids'] == keys and 'suspended_links' not in audit
    assert (CID in audit['unsupported_cases']) == (size == 9)


@pytest.mark.parametrize('picture', [False, True])
def test_visual_proof_requires_the_actual_cited_image(monkeypatch, picture):
    rules = [dict(id='V1-1', source='V1', text='当前设备状态位于面板顶部')]
    design = dict(cases=[dict(id=CID, source_refs=['V1'], steps=[STEP], expected=rules[0]['text'])],
                  coverage=dict(requirements=[]), checks={})
    content = [dict(type='text', text=model._json(dict(clauses=[], operator_decisions=[])))]
    if picture:
        content.extend([dict(type='text', text=model._json(dict(id='V1', kind='prd_image'))),
                        dict(type='image_url', image_url=dict(url='offline:signed-image'))])
    calls = []

    def ask(engine, blocks, *, system_prompt):
        assert picture and blocks[:-1] == content
        calls.append(blocks)
        proof = dict(case=CID, step=STEP, expected=rules[0]['text'], quote=rules[0]['text'])
        return dict(links={'V1-1': [proof]}, unsupported={}), {}, 'independent'

    monkeypatch.setattr(model, '_call', ask)
    monkeypatch.setattr(model, '_review_rule_groups', lambda *a, **k: ({'V1-1': []}, {}, ['primary']))
    token = model._RUN_BUDGET.set(dict(continuation=True, targeted=True, reuse_verified=True,
                                       design_candidates={CID: ['V1-1']}, limit=12, used=1))
    try:
        audit = model._audit_embedded_prd(design, rules, 'offline', content, unresolved={}, recover_rows=True)
    finally:
        model._RUN_BUDGET.reset(token)
    assert len(calls) == int(picture)
    assert audit['completed'] and audit['uncovered_rule_ids'] == ([] if picture else ['V1-1'])
