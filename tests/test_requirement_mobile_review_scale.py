"""Offline responses only. Exercise the full audit and repair merge paths."""
from collections import Counter
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from task_server.services import requirement_design_model as m


def sample(photos=74, paragraphs=23, per_source=1):
    clauses = [dict(id=f'P{i}', text=f'路径{i}展示设备状态') for i in range(1, paragraphs + 1)]
    content = [dict(type='text', text=json.dumps(dict(clauses=clauses)))]
    sources = [c['id'] for c in clauses]
    for i in range(1, photos + 1):
        ref = f'V{i}'
        sources.append(ref)
        content.extend([dict(type='text', text=json.dumps(dict(id=ref, kind='prd_image'))),
                        dict(type='image_url', image_url=dict(url=ref))])
    rules = [dict(id=f'{ref}-{n}', source=ref, text=f'{ref} 场景 {n} 的设备状态')
             for ref in sources for n in range(1, per_source+1)]
    cases = [dict(id=f'C{i}', title=r['text'], steps=['查看设备状态'], expected=r['text'] + '为已绑定',
                  source_refs=[r['source']]) for i, r in enumerate(rules, 1)]
    return content, rules, cases


def audit(monkeypatch, mutate, *, delay=1, photos=74, paragraphs=23, per_source=1):
    content, rules, cases = sample(photos, paragraphs, per_source)
    calls = []
    clock = [0]
    monkeypatch.setattr(m, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    index = {r['id']: c['id'] for r, c in zip(rules, cases)}

    def respond(_, prompt, *, system_prompt):
        data = json.loads(prompt[-1]['text'])
        calls.append(data)
        clock[0] += delay
        pics = {p['image_url']['url'] for p in prompt if p['type'] == 'image_url'}
        assert len(pics) <= m.MAX_PROTOTYPES
        assert all(r['source'] in pics or r['source'].startswith('P') for r in data['rules'])
        assert all(set(v for v in c['source_refs'] if v.startswith('V')) <= pics for c in data['cases'])
        links = {r['id']: [index[r.get('original_rule', r['id'])]] for r in reversed(data['rules'])}
        reply = dict(coverage=links, unsupported={})
        if mutate:
            mutate(reply, calls)
        return reply, {}, f'r{len(calls)}'

    monkeypatch.setattr(m, '_call', respond)
    result = dict(cases=cases, coverage=dict(requirements=[]), checks={})
    receipt = m._audit_embedded_prd(result, rules, 'offline', content)
    return receipt, calls, [r for r in result['coverage']['requirements'] if r.get('audit_rule')]


def test_mobile_visual_deadline_scales_to_actual_groups(monkeypatch):
    receipt, calls, rows = audit(monkeypatch, None, delay=70)
    assert receipt['completed'] and not receipt['uncovered_rule_ids']
    assert len(calls) == 7 and len(rows) == 97
    keys = [r['id'] for b in calls for r in b['rules']]
    assert keys == [f'R{i:04}' for i in range(1, 98)]
    assert [r['case_ids'] for r in rows] == [[f'C{i}'] for i in range(1, 98)]


def test_mobile_visual_review_has_shared_deadline(monkeypatch):
    receipt, calls, rows = audit(monkeypatch, None, delay=100, per_source=10)
    assert not receipt['completed'] and receipt['reason'] == 'model_timeout'
    assert len(calls) == 18  # 1800 seconds across all pages and batches
    assert not any(r['case_ids'] for r in rows)


def test_mobile_only_recovers_explicitly_missing_key(monkeypatch):
    def mutate(reply, calls):
        if len(calls) == 2:
            a, b, c = calls[-1]['rules'][:3]
            del reply['coverage'][a['id']]
            reply['coverage'][b['id']] = []
            reply['unsupported'][reply['coverage'][c['id']][0]] = ['材料没有该结论']
    receipt, calls, rows = audit(monkeypatch, mutate)
    assert receipt['completed'] and len(calls) == 8
    assert calls[1]['cases'] == calls[2]['cases']
    assert [r['original_rule'] for r in calls[2]['rules']] == [calls[1]['rules'][0]['original_rule']]
    assert calls[2]['rules'][0]['id'] != calls[1]['rules'][0]['id']
    assert receipt['unsupported_cases'] == {'C38': ['材料没有该结论']}
    assert [r['case_ids'] for r in rows[35:38]] == [['C36'], [], []]


@pytest.mark.parametrize('fault,expected', [('unknown', 2), ('unknown_case', 2), ('wrong_page', 2),
                                            ('mixed', 2), ('wrong_retry', 3), ('second_omission', 3),
                                            ('budget', 5)])
def test_cross_page_or_repeated_error_invalidates_all_links(monkeypatch, fault, expected):
    def mutate(reply, calls):
        nth = len(calls)
        links = reply['coverage']
        row = calls[-1]['rules'][0]
        if nth == 2 and fault != 'budget':
            old = links.pop(row['id'])
            if fault == 'unknown':
                links['R9999'] = old
            if fault == 'unknown_case':
                links[row['id']] = ['C999']
            if fault == 'wrong_page':
                links[calls[0]['rules'][0]['id']] = old
            if fault == 'mixed':
                links[row['original_rule']] = old
        if nth == 3 and fault == 'wrong_retry':
            links[calls[1]['rules'][0]['id']] = links.pop(row['id'])
        if nth == 3 and fault == 'second_omission':
            del links[row['id']]
        if fault == 'budget' and nth in (1, 3, 5):
            del links[row['id']]
    receipt, calls, rows = audit(monkeypatch, mutate)
    assert not receipt['completed'] and len(calls) == expected
    assert not any(row['case_ids'] for row in rows)


def test_one_visual_page_keeps_original_contract(monkeypatch):
    def mutate(reply, calls):
        del reply['coverage']['V2-1']
    receipt, calls, rows = audit(monkeypatch, mutate, photos=12)
    assert not receipt['completed'] and len(calls) == 1
    assert receipt["uncovered_rule_ids"] == ["V2-1"]


@pytest.mark.parametrize('failed', [False, True])
@pytest.mark.parametrize('text_only', [False, True])
def test_mobile_prd_supplement_workload_is_bounded_and_atomic(monkeypatch, text_only, failed):
    content, rules, _ = sample(per_source=3)
    missing = [r['id'] for r in rules if not text_only or r['source'].startswith('P')]
    draft = dict(cases=[], points=[], questions=['交互待定'])
    receipt = dict(uncovered_rule_ids=missing, unsupported_cases={})
    old = deepcopy((draft, receipt))
    pages = []

    def respond(_, prompt, *, system_prompt):
        page = json.loads(prompt[-1]['text'])
        pages.append(page)
        if failed and len(pages) == 2:
            raise m._ResponseTooLong('invalid_model_response')
        checks = [dict(rule_ids=[r['id']], title=r['text'], steps=['查看状态'],
                       expected=r['text']+'为已绑定', evidence='同屏截图', replaces=[],
                       precondition='测试数据已准备') for r in page['required_rules']]
        return dict(checks=checks, questions=[]), {}, 'mock'

    monkeypatch.setattr(m, '_call', respond)
    if failed:
        with pytest.raises(m._ResponseTooLong):
            m._repair_embedded_prd(draft, rules, receipt, 'offline', source_content=content)
        assert len(pages) == 2
    else:
        updated = m._repair_embedded_prd(draft, rules, receipt, 'offline', source_content=content)
        assert updated['questions'] == draft['questions']
        assert len({c['id'] for c in updated['cases']}) == len(missing)
        assert Counter(r['id'] for p in pages for r in p['required_rules']) == Counter(missing)
        for p in pages:
            assert 1 <= len(p['required_rules']) + len(p['rejected_cases']) <= 18
            assert len([v for v in p['allowed_source_ids'] if v.startswith('V')]) <= 12
    assert (draft, receipt) == old


@pytest.mark.parametrize('explicit', [False, True])
def test_split_mobile_repair_cannot_assume_replacement_or_retire_api(monkeypatch, explicit):
    content, rules, _ = sample()
    # One rejected case shares its sole source with many other cases, so the last
    # partition sees just one candidate even though this source is not unique.
    draft = dict(cases=[], points=[], questions=[])
    for i in range(20):
        draft['points'].append(dict(id=f'T{i}', title=f'页面{i}', refs=['P1'], expected='显示名称'))
        draft['cases'].append(dict(id=f'C{i}', title=f'路径{i}', precondition='已有记录',
                                   steps=['查看名称'], expected='显示名称', point_ids=[f'T{i}']))
    draft['cases'][0]['api_scenarios'] = [dict(source_ref='P1')]
    receipt = dict(unsupported_cases={c['id']: ['无依据限制'] for c in draft['cases']}, uncovered_rule_ids=[])
    raw = deepcopy(draft)
    seen = []

    def respond(_, prompt, *, system_prompt):
        page = json.loads(prompt[-1]['text'])
        ids = [c['id'] for c in page['rejected_cases']]
        assert 'C0' not in ids
        seen.append(ids)
        checks = [dict(rule_ids=['P1-1'], title=f'补写{j}', steps=['查看名称'], expected='名称可见',
                       evidence='同屏截图', precondition='有记录') for j in ids]
        if explicit:
            for row, cid in zip(checks, ids):
                row['replaces'] = [cid]
        return dict(checks=checks, questions=[]), {}, 'mock'

    monkeypatch.setattr(m, '_call', respond)
    revised = m._repair_embedded_prd(draft, rules, receipt, 'mock', source_content=content)
    assert [len(bucket) for bucket in seen] == [18, 1]
    assert [row for row in revised['cases'] if row['id'].startswith('C')] == (
        draft['cases'][:1] if explicit else draft['cases'])
    assert raw == draft


def test_mobile_omitted_key_does_not_reset_shared_deadline(monkeypatch):
    def mutate(reply, calls):
        if len(calls) == 7:
            del reply['coverage'][calls[-1]['rules'][0]['id']]
    receipt, calls, rows = audit(monkeypatch, mutate, delay=110)
    assert not receipt['completed'] and receipt['reason'] == 'model_timeout'
    assert len(calls) == 7  # 120 + 7*90 = 750 seconds, no retry at t=770
    assert not any(r['case_ids'] for r in rows)


def test_small_multipage_mobile_missing_key_and_foreign_keys(monkeypatch):
    def correct(reply, calls):
        if len(calls) == 1:
            del reply['coverage']['V6-1']
    receipt, calls, rows = audit(monkeypatch, correct, photos=13)
    assert receipt['completed'] and len(calls) == 3
    assert [r['id'] for r in calls[1]['rules']] == ['V6-1']

    def incorrect(reply, calls):
        if len(calls) == 2:
            reply['coverage']['V1-1'] = []
    receipt, calls, rows = audit(monkeypatch, incorrect, photos=13)
    assert not receipt['completed'] and receipt['reason'] == 'invalid_prd_review_rule'
    assert len(calls) == 2
    assert not any(r['case_ids'] for r in rows)
