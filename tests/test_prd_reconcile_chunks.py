"""Source reconciliation is scoped by clause, bounded and lossless across batches."""
import json

import pytest

from task_server.services import requirement_design_model as model


def sample(*lengths):
    clauses, rules = [], []
    for n, length in enumerate(lengths, 1):
        source = f'P{n}'
        content = '\n'.join(f'第{n}段触发条件{i}' for i in range(1, length + 1))
        clauses.append(dict(id=source, text=content))
        rules.append(dict(id=source + '-1', source=source, domain='app', kind='text', text=f'第{n}段触发条件'))
    rules.append(dict(id='V1-1', source='V1', domain='app', kind='ui', text='图标'))
    return clauses, rules


def recorder(monkeypatch, change=None):
    calls = []

    def fake(_model, content, **kw):
        item = json.loads(content[0]['text'])
        assert len(item['excerpts']) <= 80
        calls.append(item)
        links = {key: [key.split('.')[0] + '-1'] for key in item['excerpts']}
        if change:
            change(len(calls), links)
        return {'links': links}, {}, 'check-' + str(len(calls))
    monkeypatch.setattr(model, '_call', fake)
    return calls


def test_small_documents_keep_original_receipt(monkeypatch):
    clauses, rules = sample(40, 40)
    calls = recorder(monkeypatch)
    result, receipt = model._reconcile_prd_sources_chunked('offline', clauses, rules)
    assert len(calls) == 1
    assert result == rules
    assert receipt == dict(completed=True, checked=80, pending=[], added=[], request_id='check-1',
                           links={f'P{i}.{j}': [f'P{i}-1'] for i in (1, 2) for j in range(1, 41)})


def test_packed_rows_and_sources_are_reviewed_in_original_order(monkeypatch):
    clauses, rules = sample(20, 60, 10, 71)
    clauses[2]['text'] = '\n'.join(f'【PRD 文档表格 · 异常 第 {i} 行】级别 ｜ 条件 ｜ 结果{i}' for i in range(1, 11))
    rules[2]['text'] = '级别条件结果'
    calls = recorder(monkeypatch)
    result, review = model._reconcile_prd_sources_chunked('offline', clauses, rules)
    assert [list(item['originals']) for item in calls] == [['P1', 'P2'], ['P3'], ['P4']]
    assert all({rule['source'] for rule in item['rules']} == set(item['originals']) for item in calls)
    assert result == rules and review['completed'] and len(review['links']) == review['checked'] == 161
    assert review['links']['P3.10'] == ['P3-1']
    assert review['request_ids'] == ['check-1', 'check-2', 'check-3']


def test_new_rule_identifiers_and_unrelated_visual_rules_survive(monkeypatch):
    clauses, rules = sample(60, 60, 60)

    def revise(n, links):
        links[f'P{n}.30'] = 'app' if n == 1 else 'operations'
    recorder(monkeypatch, revise)
    result, review = model._reconcile_prd_sources_chunked('offline', clauses, rules)
    assert review['completed'] and review['added'] == ['P1-2', 'P2-2', 'P3-2']
    assert [r['id'] for r in result] == ['P1-1', 'P1-2', 'P2-1', 'P2-2', 'P3-1', 'P3-2', 'V1-1']
    assert result[3]['domain'] == 'operations' and result[3]['text'] == '第2段触发条件30'
    assert review['links']['P3.30'] == ['P3-2']


@pytest.mark.parametrize('error', ['missing', 'wrong_source', 'timeout', 'unexpected'])
def test_incomplete_middle_batch_cannot_pass_or_hide_other_sources(monkeypatch, error):
    clauses, rules = sample(42, 42, 42)

    def revise(n, links):
        if n == 2:
            if error == 'missing':
                del links['P2.5']
                links['P2.6'] = 'operations'
            elif error == 'wrong_source':
                links['P2.5'] = ['P1-1']
            elif error == 'timeout':
                raise TimeoutError('not a diagnostic')
            else:
                links['P3.1'] = ['P3-1']
    calls = recorder(monkeypatch, revise)
    result, review = model._reconcile_prd_sources_chunked('offline', clauses, rules)
    assert len(calls) == 3 and result == rules
    assert not review['completed'] and 'P2.5' in review['pending'] and 'P2.5' not in review['links']
    assert review['checked'] == 126 and review['links']['P3.1'] == ['P3-1']
    assert review['links']['P1.42'] == ['P1-1'] and 'not a diagnostic' not in str(review)
    assert len(review['links']) + len(review['pending']) + len(review.get('deferred', {})) == 126
    if error == 'missing':
        assert review['deferred'] == {'P2.6': 'operations'}
        assert review['issues']['P2.5'] == 'missing'


def test_overlarge_source_is_explicitly_incomplete_without_splitting_or_billing_it(monkeypatch):
    clauses, rules = sample(40, 81, 60)
    calls = recorder(monkeypatch)
    output, review = model._reconcile_prd_sources_chunked('offline', clauses, rules)
    assert [list(item['originals']) for item in calls] == [['P1'], ['P3']]
    assert output == rules and not review['completed'] and review['checked'] == 181
    assert review['pending'] == [f'P2.{n}' for n in range(1, 82)]
    assert set(review['issues'].values()) == {'source_unit_limit'}
    assert len(review['links']) == 100


def test_literal_matches_need_no_model_and_are_included_in_total(monkeypatch):
    clauses, rules = sample(80, 80)
    clauses[0]['text'] = '\n'.join([rules[0]['text']] * 80)
    calls = recorder(monkeypatch)
    output, review = model._reconcile_prd_sources_chunked('offline', clauses, rules)
    assert len(calls) == 1 and output == rules and review['completed']
    assert review['checked'] == len(review['links']) == 160
    assert review['links']['P1.80'] == ['P1-1']


def test_internally_incomplete_receipt_is_a_gap_even_if_it_claims_success(monkeypatch):
    clauses, rules = sample(40, 41)
    original = model._reconcile_prd_sources

    def damaged(*args):
        output, receipt = original(*args)
        receipt['links'].pop('P1.3', None)
        return output, receipt
    recorder(monkeypatch)
    monkeypatch.setattr(model, '_reconcile_prd_sources', damaged)
    _, review = model._reconcile_prd_sources_chunked('offline', clauses, rules)
    assert not review['completed'] and review['pending'] == ['P1.3']
