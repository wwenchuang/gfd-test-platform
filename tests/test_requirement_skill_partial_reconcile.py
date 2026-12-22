"""Synthetic unit reviews, without running generation or using live data."""
import json

import pytest

import test_requirement_skill_stability as sample
from task_server.services import requirement_design_model as model


def run(monkeypatch, answer):
    clauses = [dict(id='P2', text='提交后扣除积分；取消则保留积分；余额不足时不可提交')]
    initial = [dict(id='P2-1', source='P2', kind='text', domain='app', text='提交扣分')]
    calls = sample.reply(monkeypatch, answer)
    rules, receipt = model._reconcile_prd_sources('offline', clauses, initial)
    assert len(calls) == 1
    return rules, receipt, json.loads(calls[0][0]['text'])


@pytest.mark.parametrize('last,reason', [
    ({}, 'missing'),
    ({'P2.3': ['P1-1']}, 'invalid_reference'),
    ({'P2.3': ['P2-2']}, 'invalid_reference'),
    ({'P2.3': []}, 'invalid_reference'),
    ({'P2.3': 'context'}, 'invalid_decision'),
    ({'P2.3': {'raw': 'secret'}}, 'invalid_decision'),
    ({'P2.3': 'uncertain'}, 'uncertain'),
])
def test_one_bad_entry_keeps_verified_neighbors_but_does_not_pass(monkeypatch, last, reason):
    rules, review, payload = run(monkeypatch, dict(links={'P2.1': ['P2-1'], 'P2.2': 'app', **last}))
    assert not review['completed'] and review['pending'] == ['P2.3']
    assert review['issues'] == {'P2.3': reason} and 'secret' not in str(review)
    assert review['links']['P2.1'] == ['P2-1']
    if reason == 'uncertain':
        assert review['links']['P2.2'] == ['P2-2']
        assert review['added'] == ['P2-2'] and rules[1]['text'] == '取消则保留积分'
    else:
        assert review['deferred'] == {'P2.2': 'app'}
        assert review['added'] == [] and len(rules) == 1
    assert payload['reply_template']['links'] == dict.fromkeys(payload['excerpts'], 'uncertain')


@pytest.mark.parametrize('answer,reason', [
    (RuntimeError('secret'), 'review_unavailable'),
    ({'links': 'secret'}, 'invalid_mapping'),
    ({'links': dict.fromkeys(['P2.1', 'P2.2', 'P2.3', 'secret'], 'app')}, 'unexpected_keys'),
])
def test_broken_envelope_never_turns_into_coverage(monkeypatch, answer, reason):
    rules, review, _ = run(monkeypatch, answer)
    assert len(rules) == 1 and not review['completed'] and not review['links']
    assert review['pending'] == ['P2.1', 'P2.2', 'P2.3']
    assert review['reason'] == reason and 'secret' not in str(review)


@pytest.mark.parametrize('refreshed', [True, False])
def test_external_focus_is_data_not_a_system_instruction(monkeypatch, tmp_path, refreshed):
    marker = '原单描述内容ABCD'
    source = dict(sample.source(tmp_path, text='发放失败不扣除积分'), pilot_focus=marker)
    replies = [sample.draft()]
    if refreshed:
        source['material_scope'] = 'refreshed'
        replies = [sample.inventory(), sample.draft(), dict(coverage={'P1-1': ['C1']}, unsupported={})]
    calls = []
    def call(name, content, *, system_prompt):
        calls.append((system_prompt, content))
        return replies[len(calls)-1], {}, 'local'
    monkeypatch.setattr(model, '_call', call)
    model.generate(source, tmp_path)
    assert len(calls) == len(replies)
    assert all(marker not in prompt for prompt, _ in calls)
    assert marker in str(calls[int(refreshed)][1])
    assert 'pilot_focus' in calls[int(refreshed)][0]
