"""Generated fixtures only. Validate audit transport independently of case generation."""
import json
from unittest.mock import patch

import pytest

from task_server.services import requirement_design_model as m


def document():
    return [dict(type='text', text='{"design_target":"desktop_client"}')]


def batch(size=96):
    rules = [dict(id=f'P{i//12+1}-{i%12*3+1}', source=f'P{i//12+1}', text=f'显示第{i}项')
             for i in range(size)]
    cases = [dict(id=f'C{i+1}', source_refs=[r['source']], steps=[f'打开第{i}项'], expected=f'显示第{i}项',
                  plan=dict(kind='manual', platforms=['unknown']))
             for i, r in enumerate(rules)]
    return rules, cases


def test_large_desktop_uses_unambiguous_keys_and_restores_original_ids(monkeypatch):
    rules, cases = batch(524)
    index = {r['id']: case['id'] for r, case in zip(rules, cases)}
    seen = []

    def ask(_, content, system_prompt):
        body = json.loads(content[-1]['text'])
        rows = body['rules']
        keys = list(body['review_template']['coverage'])
        assert keys == [r['id'] for r in rows]
        assert keys == [f'R{i:04}' for i in range(len(seen)+1, len(seen)+len(rows)+1)]
        assert 'original_rule' in system_prompt
        for row in rows:
            assert row['original_rule'].split('-')[0] == row['source']
            seen.append(row['original_rule'])
        links = {r['id']:[index[r['original_rule']]] for r in reversed(rows)}
        return dict(coverage=links, unsupported={}), {}, 'run'

    monkeypatch.setattr(m, '_call', ask)
    links, issues, requests = m._review_rule_groups('offline', document(), '', rules, cases, [])
    assert links == {rid: [cid] for rid, cid in index.items()}
    assert not issues and len(requests) == len(m._review_batches(rules, cases)[1])
    assert seen == list(index) == [r['id'] for r in rules]
    assert all('original_rule' not in r for r in rules)


@pytest.mark.parametrize('wrong', ['previous', 'mixed', 'unknown'])
def test_bad_or_mixed_batch_key_never_accepted(monkeypatch, wrong):
    rules, cases = batch()
    calls = []

    def ask(_, content, system_prompt):
        body = json.loads(content[-1]['text'])
        links = body['review_template']['coverage']
        calls.append(list(links))
        if len(calls) == 2:
            key = dict(previous=calls[0][0], mixed=rules[48]['id'], unknown='R9999')[wrong]
            links[key] = links.pop(calls[1][0])
        return body['review_template'], {}, 'run'

    monkeypatch.setattr(m, '_call', ask)
    result = dict(cases=cases, coverage=dict(requirements=[]), checks={})
    receipt = m._audit_embedded_prd(result, rules, 'offline', document())
    assert not receipt['completed'] and receipt['reason'] == 'invalid_prd_review_rule'
    assert len(calls) == 2 and receipt['missing_rule_count'] == 48
    assert all(not row['case_ids'] for row in result['coverage']['requirements'])


def test_retry_restores_only_missing_key_and_retains_objection(monkeypatch):
    rules, cases = batch()
    calls = []

    def ask(_, content, system_prompt):
        body = json.loads(content[-1]['text'])
        keys = [r['original_rule'] for r in body['rules']]
        calls.append(keys)
        reply = body['review_template']
        if len(calls) == 1:
            del reply['coverage'][body['rules'][9]['id']]
            reply['unsupported'] = {'C2':['未说明该强制要求']}
        if len(calls) == 2:
            assert keys == [rules[9]['id']]
            reply['coverage'][body['rules'][0]['id']] = ['C10']
        return reply, {}, 'run'

    monkeypatch.setattr(m, '_call', ask)
    links, issues, requests = m._review_rule_groups('offline', document(), '', rules, cases, [])
    assert len(requests) == 3 and len(links) == len(rules)
    assert issues == {'C2':['未说明该强制要求']}
    assert {r: c for r, c in links.items() if c} == {rules[9]['id']: ['C10']}


def test_small_desktop_preserves_canonical_ids():
    rules, cases = batch(2)
    response = dict(coverage={r['id']:[] for r in rules}, unsupported={})
    with patch.object(m, '_call', return_value=(response, {}, 'run')) as call:
        m._review_rule_groups('offline', document(), '', rules, cases, [])
        assert json.loads(call.call_args.args[1][-1]['text'])['rules'] == rules


def test_optional_timeout_leaves_primary_result_and_real_request_id():
    rules, cases = batch(2)
    cases[1]['plan']['evidence'] = '复核索引 P1-4\n记录第 1 项'
    result = dict(cases=cases, coverage=dict(requirements=[]), checks={})
    primary = dict(coverage={'P1-1':['C1'], 'P1-4':[]}, unsupported={})
    with patch.object(m, '_call', side_effect=[(primary, {}, 'main'), TimeoutError()]) as call:
        receipt = m._audit_embedded_prd(result, rules, 'offline', document())
    assert receipt['completed'] and receipt['request_id'] == 'main' and call.call_count == 2
    assert 'request_ids' not in receipt and receipt['uncovered_rule_ids'] == ['P1-4']
    assert receipt['desktop_second_read'][0]['reason'] == 'response_unavailable'
    assert [r['case_ids'] for r in result['coverage']['requirements']] == [['C1'], []]


def test_optional_preserves_source_order_when_template_contains_double_digits():
    rules, cases = batch(4)
    ids = [r['id'] for r in rules]
    cases[0]['plan'] = dict(evidence='复核索引 ' + ' '.join(ids))
    links = {rid:[] for rid in ids}
    with patch.object(m, '_call', return_value=(dict(links=links,unsupported={}), {}, 'opt')) as call:
        m._desktop_empty_review('offline', document(), rules, cases, links, {})
    body = json.loads(call.call_args.args[1][-1]['text'])
    assert ids == [r['id'] for r in body['rules']] == list(body['review_template']['links']) == list(body['candidates'])


def test_two_image_pages_never_share_aliases_or_drop_case_evidence(monkeypatch):
    content = document()
    cases, rules, issued = [], [], []
    for i in range(1, m.MAX_PROTOTYPES + 2):
        source = f'V{i}'
        content.extend([dict(type='text', text=json.dumps(dict(id=source))),
                        dict(type='image_url', image_url={'url':source})])
        cases.append(dict(id=f'C{i}', source_refs=[source]))
        rules.extend(dict(id=f'{source}-{j}', source=source, text=f'字段{j}') for j in range(1, 8))

    def ask(_, inputs, system_prompt):
        body = json.loads(inputs[-1]['text'])
        shown = {row['image_url']['url'] for row in inputs if row['type'] == 'image_url'}
        links = body['review_template']['coverage']
        assert not set(issued).intersection(links)
        issued.extend(links)
        for row in body['rules']:
            assert row['source'] in shown
            links[row['id']] = ['C' + row['source'][1:]]
        return body['review_template'], {}, 'run'

    monkeypatch.setattr(m, '_call', ask)
    links, issues, requests = m._review_rule_groups('offline', content, '', rules, cases, [])
    assert not issues and len(requests) == 3
    assert links == {r['id']: ['C' + r['source'][1:]] for r in rules}
