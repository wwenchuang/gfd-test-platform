"""Offline synthetic fixtures for bounded long mobile source review."""
import json

import pytest

from task_server.services import requirement_design_model as m


def document(sizes=(38, 38) * 7, counts=None, exact=None):
    docs, rules = [], []
    for i, n in enumerate(sizes, 1):
        ref = f'P{i}'
        lines = [f'用户提交申请后，应显示申请状态{i}-{j}' for j in range(1, n + 1)]
        docs.append(dict(id=ref, text='\n'.join(lines)))
        for j in range(1, (counts[i-1] if counts else 10) + 1):
            value = lines[j-1] if exact and j <= exact[i-1] else f'应显示申请状态{i}-{j}'
            rules.append(dict(id=f'{ref}-{j}', source=ref, kind='text', text=value, domain='app'))
    rules.append(dict(id='V1-1', source='V1', kind='ui', text='独立图示', domain='app'))
    return docs, rules


def simulate(monkeypatch, fixture=None, *, verify=True, desktop=False, reply=None):
    docs, rules = fixture or document()
    calls = []
    def read(_, blocks, system_prompt):
        body = json.loads(blocks[0]['text'])
        calls.append(body)
        assert list(body['excerpts']) == list(body['reply_template']['links'])
        assert set(body['originals']) == set(body['allowed_rule_ids'])
        assert set(body['originals']) == {k.split('.')[0] for k in body['excerpts']}
        assert len(body['excerpts']) <= 80
        assert all(set(body['allowed_rule_ids'][ref]) == {r['id'] for r in body['rules']
                   if r['source'] == ref} for ref in body['originals'])
        assert all('private' not in v for v in (str(body), system_prompt))
        links = {k: [body['allowed_rule_ids'][k.split('.')[0]][0]] for k in reversed(body['excerpts'])}
        data = {'links':links}
        if reply:
            reply(calls, data)
        return data, {}, f'read-{len(calls)}'
    monkeypatch.setattr(m, '_call', read)
    out, receipt = m._reconcile_prd_sources_chunked('offline', docs, rules, verify_sources=verify, desktop=desktop)
    total = receipt['checked']
    assert total == len(receipt['links']) + len(receipt['pending']) + len(receipt.get('deferred',{}))
    assert 'private' not in str(receipt)
    return out, receipt, calls


def test_dense_mobile_splits_at_source_boundaries_without_increasing_retry_allowance(monkeypatch):
    fixture = document()
    out, review, calls = simulate(monkeypatch, fixture)
    assert out == fixture[1] and review['completed'] and len(calls) == 10
    assert review['request_ids'] == [f'read-{i}' for i in range(1,11)]
    assert all(set(call['reply_template']['links'].values()) == {None} for call in calls)
    assert [ref for call in calls for ref in call['originals']] == [r['id'] for r in fixture[0]]
    assert all(v == [k.split('.')[0]+'-1'] for k, v in review['links'].items())
    assert all('context' not in call['allowed_decisions'] for call in calls)


@pytest.mark.parametrize('mode', ['short', 'desktop', 'unverified', 'long_single', 'literal'])
def test_other_documents_preserve_the_original_contract(monkeypatch, mode):
    fixture = document()
    if mode == 'short':
        fixture = document((40,40)*4)
    elif mode == 'long_single':
        fixture = document((421,))
    elif mode == 'literal':
        fixture = document((40,40)*5, [40]*10, [40]*10)
    out, review, calls = simulate(monkeypatch, fixture, verify=mode!='unverified', desktop=mode=='desktop')
    assert len(calls) == {'short':4, 'desktop':7, 'unverified':7, 'long_single':6, 'literal':0}[mode]
    assert review['completed'] and out == fixture[1]
    assert all('allowed_decisions' not in call for call in calls)


def test_only_recheck_the_failed_rows_and_postponed_additions(monkeypatch):
    def edit(calls, data):
        body = calls[-1]
        if len(calls) == 1:
            data['links'].update({'P1.1':'context','P1.2':'operations','P1.3':{'raw':'private'},
                                  'P1.4':[], 'P1.5':['P2-1'], 'P1.6':None})
        elif 'recheck_reasons' in body:
            assert len(calls) == 3
            assert set(body['excerpts']) == {f'P1.{i}' for i in range(1,7)}
            assert list(body['originals']) == ['P1']
            assert body['recheck_details'] == {'P1.1':'ineligible_context', 'P1.2':'deferred',
                'P1.3':'unexpected_type','P1.4':'empty_reference','P1.5':'outside_source','P1.6':'empty_value'}
            data['links']['P1.2'] = 'operations'
    out, review, calls = simulate(monkeypatch, reply=edit)
    assert len(calls) == 11 and review['completed'] and review['recheck_request_ids'] == ['read-3']
    assert review['added'] == ['P1-11']
    assert out[10]['text'] == '用户提交申请后，应显示申请状态1-2' and out[10]['domain'] == 'operations'


@pytest.mark.parametrize('vote', [None, 'uncertain', 'context', '', False, 0, 'P1.2', 'P2-1', [],
                                 ['context'], ['P2-1'], {'decision':'app'}, ['P1-1','P2-1']])
def test_bad_votes_stay_pending_on_both_reads(monkeypatch, vote):
    def edit(calls, data):
        if 'P1.2' in data['links']:
            data['links']['P1.2'] = vote
    out, review, calls = simulate(monkeypatch, reply=edit)
    assert not review['completed'] and review['pending'] == ['P1.2']
    assert 'P1.2' not in review['links'] and len(out) == 141
    assert len(calls) == 11 and sum('recheck_reasons' in c for c in calls) == 1
    assert review['recheck_attempts'][0]['request_id'] == 'read-3'
    assert not review['recheck_attempts'][0]['accepted']


def test_dense_table_rule_fanout_not_just_row_count_controls_split(monkeypatch):
    fixture = document((80,)*5 + (4,)*8, [5]*5 + [22]*8)
    out, review, calls = simulate(monkeypatch, fixture)
    assert out == fixture[1] and review['completed']
    assert len(calls) == 7 and max(len(c['rules']) for c in calls) <= 96


@pytest.mark.parametrize('vote', ['uncertain', 'context', None])
def test_only_verified_headings_are_context_candidates(monkeypatch, vote):
    docs, rules = document()
    docs[0]['text'] = '三、产品方案\n3. 仅退款后显示\n' + docs[0]['text']
    def edit(calls, data):
        body = calls[-1]
        if 'P1.1' in data['links']:
            assert body['context_candidates'] == {'P1.1':'通用章节标题'}
            data['links']['P1.1'] = vote
        if 'P1.2' in data['links']:
            data['links']['P1.2'] = 'context'
    _, receipt, _ = simulate(monkeypatch, (docs, rules), reply=edit)
    assert receipt['completed'] is False and 'P1.2' in receipt['pending']
    if vote == 'context':
        assert receipt['links']['P1.1'] == 'context'
        assert receipt['decisions']['P1.1']['excerpt'] == '三、产品方案'
    else:
        assert 'P1.1' in receipt['pending']


@pytest.mark.parametrize('at', [1, 2, 3])
@pytest.mark.parametrize('error', ['model_http_429', 'missing_key', 'private'])
def test_permission_rate_limit_and_unknown_failures_stop_later_groups(monkeypatch, at, error):
    def edit(calls, data):
        if len(calls) == at:
            raise ValueError(error)
        if at == 3 and len(calls) == 1:
            data['links']['P1.1'] = 'uncertain'
    _, receipt, calls = simulate(monkeypatch, reply=edit)
    assert len(calls) == at and not receipt['completed'] and 'P14.38' in receipt['pending']
    if at > 1:
        assert receipt['links']['P1.2'] == ['P1-1']


def test_all_uncertain_is_fully_accounted_for_in_fixed_budget(monkeypatch):
    def edit(calls, data):
        data['links'] = dict.fromkeys(data['links'], 'uncertain')
    _, receipt, calls = simulate(monkeypatch, reply=edit)
    assert len(calls) == 17 and sum('recheck_reasons' in body for body in calls) == 7
    assert receipt['checked'] == len(receipt['pending']) == 532 and not receipt['links']
    assert len(receipt['recheck_attempts']) == 7 and not receipt.get('recheck_request_ids')
    assert all(not note['accepted'] for note in receipt['recheck_attempts'])


@pytest.mark.parametrize('fault', ['unexpected','other_page','wrong_owner','double_key','empty','extra_field','timeout'])
def test_corrupted_page_never_consumes_a_sibling_or_loosens_the_followup(monkeypatch, fault):
    def edit(calls, data):
        if 'P1.2' not in data['links']:
            return
        if fault == 'other_page':
            data['links']['P2.1'] = ['P1-1']
        elif fault == 'unexpected':
            data['links']['private'] = ['P1-1']
        elif fault == 'wrong_owner':
            data['links']['P1.2'] = ['P2-1']
        elif fault == 'double_key':
            data['links'][' P1.2 '] = ['P1-1']
        elif fault == 'empty':
            data['links'] = []
        elif fault == 'extra_field':
            data['approved'] = True
        elif fault == 'timeout':
            raise TimeoutError('private')
    out, receipt, calls = simulate(monkeypatch, reply=edit)
    assert len(calls) == 11 and not receipt['completed']
    assert 'P1.2' in receipt['pending'] and 'P1.2' not in receipt['links']
    assert list(calls[2]['originals']) == ['P1']
    assert receipt['links']['P2.1'] == ['P2-1'] and receipt['links']['P14.1'] == ['P14-1']
    assert out == document()[1]


def test_recheck_cannot_change_a_completed_page_or_silently_move_a_rule(monkeypatch):
    def edit(calls, data):
        if len(calls) == 1:
            data['links']['P1.1'] = None
        if 'recheck_reasons' in calls[-1]:
            assert set(calls[-1]['excerpts']) == {'P1.1'}
            data['links'].update({'P2.1':'app', 'P1.1':'operations'})
    out, review, calls = simulate(monkeypatch, reply=edit)
    assert not review['completed'] and review['pending'] == ['P1.1']
    assert out == document()[1] and review['links']['P2.1'] == ['P2-1']


def test_no_context_for_numbered_fragment_next_to_business_condition(monkeypatch):
    docs, rules = document()
    docs[0]['text'] = '一、产品方案；首次登录需核对账号\n' + docs[0]['text']
    rules.append(dict(id='P1-11', source='P1', kind='text', domain='app', text='首次登录需核对账号'))
    def edit(calls, data):
        if 'P1.1' in data['links']:
            assert 'P1.1' not in calls[-1]['context_candidates']
            data['links']['P1.1'] = 'context'
    _, review, _ = simulate(monkeypatch, (docs, rules), reply=edit)
    assert not review['completed'] and review['pending'] == ['P1.1']


def test_only_exact_verified_packed_header_may_be_context(monkeypatch):
    docs, rules = document()
    header = '【PRD 文档表格 · 需求详情 第 1 行】模块 ｜ 需求详情 ｜ 图示'
    docs[-1]['text'] = '\n'.join([header, '【PRD 文档表格 · 需求详情 第 2 行】模块 ｜ 需求详情 ｜ 图示',
                       '【PRD 文档表格 · 需求内容 第 1 行】模块 ｜ 必须登录 ｜ 图示'])
    def edit(calls,data):
        for key in list(data['links']):
            if key.startswith('P14.'):
                data['links'][key] = 'context'
    _, review, _ = simulate(monkeypatch, (docs, rules), reply=edit)
    assert not review['completed'] and review['pending'] == ['P14.2','P14.3']
    assert review['links']['P14.1'] == 'context'
    assert review['decisions']['P14.1']['excerpt'] == header


def test_all_literal_matches_and_empty_document_are_free(monkeypatch):
    docs, rules = document((38,38)*6,[38]*12,[38]*12)
    out, review, calls = simulate(monkeypatch,(docs,rules))
    assert out == rules and not calls and review['completed']
    out, review, calls = simulate(monkeypatch,([],[]))
    assert out == [] and not calls and review['checked'] == 0


def test_document_only_limits_are_not_reused_as_a_repeat_allowance(monkeypatch):
    docs, rules = document((38,38)*30)
    def edit(calls, data):
        data['links'] = dict.fromkeys(data['links'], 'uncertain')
    _, review, calls = simulate(monkeypatch, (docs,rules), reply=edit)
    assert sum('recheck_reasons' in body for body in calls) == 30
    assert len(calls) == 63 and len(review['pending']) == 2280
