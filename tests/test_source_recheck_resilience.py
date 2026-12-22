"""Offline checks for retaining independent evidence during the one scoped second read."""
import json

import pytest

from task_server.services import requirement_coverage as coverage, requirement_design_model as model


def review(monkeypatch, text, inventory, first, second=None, *, extra=False):
    docs = [dict(id='P1', text=text)]
    rules = [dict(id=f'P1-{n}', source='P1', kind='text', text=value, domain='app')
             for n, value in enumerate(inventory, 1)]
    calls = []

    def reply(_, content, system_prompt):
        calls.append(json.loads(content[0]['text']))
        assert len(calls) <= 2
        response = {'links': first if len(calls) == 1 else second}
        if extra and len(calls) == 2:
            response['completed'] = True
        return response, {}, f'check-{len(calls)}'

    monkeypatch.setattr(model, '_call', reply)
    rows, receipt = model._reconcile_prd_sources_chunked('offline', docs, rules, verify_sources=True)
    assert receipt['checked'] == len(receipt['links']) + len(receipt['pending']) + len(receipt.get('deferred', {}))
    return rows, receipt, calls


def test_short_review_recovers_an_exact_subset_without_approving_missing_answers(monkeypatch):
    rows, r, calls = review(monkeypatch, '显示进度；保留出厂基准；重试后需刷新',
        ['显示进度', '每台设备留存出厂基准'], {'P1.2':['P7-1'], 'P1.3':'uncertain'}, {'P1.2':['P1-2']})
    assert len(calls) == 2 and calls[1]['recheck_details'] == {'P1.2':'outside_source', 'P1.3':'uncertain'}
    assert not r['completed'] and r['pending'] == ['P1.3'] and len(rows) == 2
    assert r['links'] == {'P1.1':['P1-1'], 'P1.2':['P1-2']}
    assert r['recheck_attempts'][0]['recovered'] == 1


@pytest.mark.parametrize('extra, unexpected', [(True, {}), (False, {'P1.1':'app'}), (False, {' P1.2':'app'})])
def test_extraneous_votes_do_not_replace_a_previously_reviewed_row(monkeypatch, extra, unexpected):
    rows, r, calls = review(monkeypatch, '显示进度；保留出厂基准；重试后需刷新',
        ['显示进度', '设备留存出厂基准'], {'P1.2':None, 'P1.3':None},
        {'P1.2':['P1-2'], 'P1.3':'app', **unexpected}, extra=extra)
    assert len(calls) == 2 and not r['completed'] and r['pending'] == ['P1.2','P1.3']
    assert r['links'] == {'P1.1':['P1-1']} and len(rows) == 2


def test_only_reconfirmed_additions_survive_an_invalid_neighbor(monkeypatch):
    rows, r, calls = review(monkeypatch, '文案未定；保留出厂基准；上传后需审核；适用机型待查',
        ['初始读数'], {'P1.1':'uncertain', 'P1.2':'app', 'P1.3':'operations', 'P1.4':['P9-1']},
        {'P1.1':'operations', 'P1.2':'app', 'P1.3':'operations', 'P1.4':['P9-1']})
    assert not r['completed'] and r['pending'] == ['P1.4']
    assert r['deferred'] == {'P1.1':'operations'}
    assert r['links'] == {'P1.2':['P1-2'], 'P1.3':['P1-3']}
    assert r['added'] == ['P1-2','P1-3'] and r['recheck_attempts'][0]['recovered'] == 2
    assert [(row['text'], row['domain']) for row in rows[1:]] == [
        ('保留出厂基准','app'), ('上传后需审核','operations')]
    assert len(calls) == 2 and calls[1]['allowed_rule_ids'] == {'P1':['P1-1']}


def test_skipped_deferred_item_cannot_be_approved_by_its_first_vote(monkeypatch):
    rows, r, _ = review(monkeypatch, '保留出厂基准；适用机型待查', ['支持机型待查'],
                         {'P1.1':'app','P1.2':None}, {'P1.2':['P1-1']})
    assert len(rows) == 1 and r['links'] == {'P1.2':['P1-1']}
    assert not r['completed'] and r['pending'] == ['P1.1']


@pytest.mark.parametrize('second_vote', [['P1-1'], 'app'])
def test_second_read_cannot_drop_the_other_side_of_an_unsupported_shared_reference(monkeypatch, second_vote):
    rows, r, calls = review(monkeypatch, '校验具体任务号；显示错误原因', ['退款提示'],
                             {'P1.1':['P1-1'],'P1.2':['P1-1']}, {'P1.2':second_vote})
    assert calls[-1]['recheck_reasons'] == {'P1.1':'insufficient_evidence', 'P1.2':'insufficient_evidence'}
    assert not r['completed'] and 'P1.1' in r['pending'] and 'P1.1' not in r['links']
    assert not any('P1-1' in links for links in r['links'].values())


def test_recheck_keeps_first_valid_addition_even_when_a_new_answer_is_malformed(monkeypatch):
    rows, r, calls = review(monkeypatch, '保留出厂基准；历史记录读取；下一次读取时间',
                             ['加载后展示历史记录'],
                             {'P1.1':'app','P1.2':'uncertain','P1.3':'uncertain'},
                             {'P1.2':['P1-1'],'P1.3':['P9-1']})
    assert list(calls[-1]['excerpts']) == ['P1.2','P1.3']
    assert not r['completed'] and r['pending'] == ['P1.3']
    assert r['links'] == {'P1.1':['P1-2'], 'P1.2':['P1-1']}
    assert rows[-1]['text'] == '保留出厂基准' and rows[-1]['id'] == 'P1-2'


def test_known_header_is_context_only_in_its_exact_section_and_row(monkeypatch):
    head = '【PRD 文档表格 · 需求范围 第 1 行】范围 ｜ 本期内容'
    assert coverage.prd_context_note(head)
    for bad in (head.replace('范围 第','目标 第'), head.replace('第 1','第 2'),
                head + '只限首次', head + '\n断电后保留', head.replace('需求范围','需求内容')):
        assert not coverage.prd_context_note(bad)
    data = head.replace('第 1','第 2')
    _, r, calls = review(monkeypatch, head+'\n'+data, ['后台读取完整记录'],
                          {'P1.1':'context', 'P1.2':'context'}, {'P1.2':'context'})
    assert set(calls[0]['context_candidates']) == {'P1.1'}
    assert r['decisions']['P1.1']['excerpt'] == head
    assert not r['completed'] and r['pending'] == ['P1.2']


@pytest.mark.parametrize('vote', ['uncertain', 'context'])
def test_isolated_closing_quote_keeps_original_positions_and_explicit_decision(monkeypatch, vote):
    text = '红框显示“异常”，蓝框提示“已保护停机。”\n重试后仍显示'
    _, r, calls = review(monkeypatch, text, ['红框显示“异常”，蓝框提示“已保护停机', '重试后仍显示'],
                         {'P1.2':vote}, {'P1.2':vote})
    assert set(calls[0]['context_candidates']) == {'P1.2'}
    assert r['links']['P1.1'] == ['P1-1'] and r['links']['P1.3'] == ['P1-2']
    assert r['completed'] is (vote == 'context')
    if r['completed']:
        assert r['decisions']['P1.2']['excerpt'] == '”'
    else:
        assert r['pending'] == ['P1.2']


@pytest.mark.parametrize('line', ['显示异常。”', '显示“异常。”后应结束', '显示“异常。\n”'])
def test_not_a_standalone_closing_quote(monkeypatch, line):
    _, r, calls = review(monkeypatch, line, [line.split('。')[0]], {'P1.2':'context'}, {'P1.2':'context'})
    assert not calls[0]['context_candidates']
    assert not r['completed'] and r['pending'] == ['P1.2']
