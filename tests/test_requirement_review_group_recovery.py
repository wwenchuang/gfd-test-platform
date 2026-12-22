"""Offline grouped review recovery, including a mixed-source 40 + 47 layout."""
import json

import pytest

from task_server.services import requirement_design_model as model


def review(monkeypatch, replies, calls):
    sources = [('P1', 40), ('V2', 10), ('V3', 15), ('V4', 9), ('V5', 7), ('V6', 4), ('V9', 1), ('V10', 1)]
    rules = [dict(id=f'{ref}-{i}', text='核对装扮名称', source=ref, domain='app', kind='text')
             for ref, count in sources for i in range(1, count+1)]
    cases = [dict(id='C1', title='核对名称', expected='名称与所选方案一致', steps=['查看名称'],
                  source_refs=[ref for ref, _ in sources]),
             dict(id='C2', title='仅正文', expected='显示预览', steps=['查看预览'], source_refs=['P1'])]
    context = [dict(type='text', text='{"clauses":[]}'), dict(type='image_url', image_url={'url':'offline'})]

    def ask(_, content, system_prompt):
        assert content[:-1] == context
        body = json.loads(content[-1]['text'])
        calls.append(body)
        assert [r['id'] for r in body['rules']] == list(body['review_template']['coverage'])
        response = dict(coverage={r['id']: ['C1'] for r in body['rules']}, unsupported={})
        if len(calls) in replies:
            replies[len(calls)](response)
        return response, {}, f'r{len(calls)}'
    monkeypatch.setattr(model, '_call', ask)
    result = dict(cases=cases, coverage=dict(requirements=[]), checks={})
    return model._audit_embedded_prd(result, rules, 'offline', context)


@pytest.mark.parametrize('typo', ['missing', 'case', 'key'])
def test_local_retry_keeps_objections_and_original_empty_rows(monkeypatch, typo):
    calls = []
    def bad(row):
        row['unsupported'] = {'C1': ['未经确认的限制']}
        row['coverage']['V2-1'] = []
        del row['coverage']['V3-11']
        if typo == 'case':
            row['coverage']['V3-11'] = ['C999']
        if typo == 'key':
            row['coverage']['V3-111'] = ['C1']
    receipt = review(monkeypatch, {2: bad}, calls)
    assert receipt['completed'] and receipt['request_ids'] == ['r1', 'r2', 'r3']
    assert receipt['unsupported_cases'] == {'C1': ['未经确认的限制']}
    assert 'V2-1' not in receipt.get('suspended_links', {})
    assert [len(b['rules']) for b in calls[:2]] == [40, 47]
    assert calls[2]['cases'] == calls[1]['cases']
    assert all(r['source'] != 'P1' for r in calls[2]['rules'])
    if typo != 'key':
        assert [r['id'] for r in calls[2]['rules']] == ['V3-11']


def test_corrected_reply_replaces_only_missing_indices(monkeypatch):
    calls = []
    receipt = review(monkeypatch, {2: lambda r:r['coverage'].pop('V3-13')}, calls)
    assert receipt['completed'] and receipt['uncovered_rule_ids'] == []
    assert len(calls) == 3


@pytest.mark.parametrize('wrong', ['missing', 'objection', 'other_batch', 'malformed', 'case', 'extra'])
def test_incomplete_or_cross_batch_response_never_passes(monkeypatch, wrong):
    calls = []
    def bad(row):
        if wrong == 'missing':
            del row['coverage']['V3-13']
        if wrong == 'case':
            row['coverage']['V3-13'] = ['C2']
        if wrong == 'objection':
            row['unsupported']['C999'] = ['错误编号，无法关联']
        if wrong == 'other_batch':
            row['coverage']['P1-1'] = ['C1']
        if wrong == 'malformed':
            row['unsupported']['C1'] = [42]
        if wrong == 'extra':
            row['objections'] = {'C1': ['另一处异议']}
    receipt = review(monkeypatch, {2:bad, 3:bad}, calls)
    assert not receipt['completed'] and len(receipt['uncovered_rule_ids']) == 87
    assert len(calls) == (3 if wrong == 'missing' else 2)


def test_objections_from_prior_groups_and_retry_accumulate(monkeypatch):
    calls = []

    def first(row):
        row['unsupported']['C1'] = ['正文未规定顺序']

    def second(row):
        row['unsupported']['C1'] = ['画板未规定显示时间']
        del row['coverage']['V4-6']

    def third(row):
        row['unsupported']['C1'] = ['画板未规定显示时间', '未规定自动操作']

    receipt = review(monkeypatch, {1: first, 2: second, 3: third}, calls)
    assert receipt['completed']
    assert receipt['unsupported_cases']['C1'] == ['正文未规定顺序', '画板未规定显示时间', '未规定自动操作']
    assert len(receipt['uncovered_rule_ids']) == 87


def test_small_table_does_not_retry_or_replace_missing_rule(monkeypatch):
    rules = [dict(id='P1-1', source='P1'), dict(id='P1-2', source='P1')]
    calls = []

    def ask(_, content, system_prompt):
        calls.append(content)
        return dict(coverage={'P1-1': []}, unsupported={}), {}, 'small'

    monkeypatch.setattr(model, '_call', ask)
    coverage, issues, requests = model._review_rule_groups('offline', [], '', rules, [], [])
    assert (coverage, issues, requests) == ({'P1-1': []}, {}, ['small'])
    assert len(calls) == 1


def long_table(monkeypatch, calls, *, errors=None, repeated=False):
    rules = [dict(id=f'P{i}-{j}', source=f'P{i}', text='页面状态')
             for i in range(1, 7) for j in range(1, 17)]
    cases = [dict(id=f'C{i}', source_refs=[f'P{i}'], expected='分端记录'*4000) for i in range(1, 7)]
    cases.append(dict(id='C7', source_refs=['V1'], expected='未分配到文字规则的视觉断言'))
    if repeated:
        for c in cases:
            c['source_refs'] = ['P1', 'P2', 'P3']
    context = [dict(type='text', text='{}'), dict(type='image_url', image_url={'url':'offline'})]

    def ask(_, content, system_prompt):
        assert content[:-1] == context
        body = json.loads(content[-1]['text'])
        calls.append(body)
        if errors and len(calls) in errors:
            raise ValueError(errors[len(calls)])
        return body['review_template'], {}, f'r{len(calls)}'

    monkeypatch.setattr(model, '_call', ask)
    return model._review_rule_groups('offline', context, '', rules, cases, [])


def test_wide_rule_groups_bound_case_payload_without_splitting_source(monkeypatch):
    calls = []
    coverage, _, requests = long_table(monkeypatch, calls)
    assert len(coverage) == 96 and len(calls) == len(requests) == 3
    assert all(len(group['rules']) == 32 for group in calls)
    assert [c['id'] for group in calls for c in group['cases']] == ['C1', 'C2', 'C7', 'C3', 'C4', 'C5', 'C6']


def test_timeout_reissues_only_smaller_source_groups(monkeypatch):
    calls = []
    coverage, _, requests = long_table(monkeypatch, calls, errors={1:'model_timeout'})
    assert len(coverage) == 96 and requests == ['r2', 'r3', 'r4', 'r5']
    assert [len(group['rules']) for group in calls] == [32, 16, 16, 32, 32]
    assert [c['id'] for group in calls[1:] for c in group['cases']] == ['C1', 'C7', 'C2', 'C3', 'C4', 'C5', 'C6']


@pytest.mark.parametrize('errors,expected', [({1:'model_timeout', 2:'model_timeout'},2),
                                               ({1:'model_request_failed'},1),
                                               ({1:'model_timeout', 4:'model_timeout'},4)])
def test_second_timeout_or_transport_error_stops_review(monkeypatch, errors, expected):
    calls = []
    with pytest.raises(ValueError, match='model_'):
        long_table(monkeypatch, calls, errors=errors)
    assert len(calls) == expected


def test_single_oversized_source_is_not_fragmented_or_truncated(monkeypatch):
    calls = []
    with pytest.raises(ValueError, match='model_timeout'):
        long_table(monkeypatch, calls, errors={1:'model_timeout'}, repeated=True)
    assert len(calls) == 1 and len(calls[0]['cases']) == 7


def test_large_review_reserves_time_to_preserve_receipt(monkeypatch):
    calls = []
    monkeypatch.setattr(model.time, 'monotonic', lambda: 500 if calls else 0)
    with pytest.raises(ValueError, match='model_timeout'):
        long_table(monkeypatch, calls)
    assert len(calls) == 1
