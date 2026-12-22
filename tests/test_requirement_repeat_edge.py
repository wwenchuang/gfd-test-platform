"""Offline regressions for a second attempt after an incomplete replacement."""
from copy import deepcopy
import json

import pytest

from task_server.services import requirement_design_model as model
from task_server.services import requirement_focused_retry as focus
from task_server.services import requirement_mobile_retry as retry
from test_requirement_reusable_design import check, sample, seal


@pytest.mark.parametrize('mode', ['evidence_only', 'repeated_notice', 'mixed_retry'])
def test_repeated_repair_requires_an_independent_check_and_keeps_open_questions(monkeypatch, mode):
    src, rules, previous, digest = sample()
    previous['cases'][0]['plan']['prerequisites'] = []
    previous['evidence']['confirmed_design'] = []
    audit = previous['evidence']['embedded_prd_audit']
    audit['api_rule_ids'] = {'C3': ['P3-1']}
    audit['format_issues'] = [retry._REPLACEMENT_NOTICE]
    question, = previous['questions']
    # A failed retry can retain the prior notice and append the same format issue again.
    previous['questions'] += audit['format_issues'] * (2 if mode == 'repeated_notice' else 1)
    previous['evidence']['repairs'] = [dict(
        requested=['P1-1'], rewritten=[],
        duplicates=[dict(id='New1_C1', kept='C1', rule_ids=['P1-1'])],
        verification=dict(complete=False, missing_rule_ids=['P1-1'],
                          rewritten_rule_ids=[], unresolved_case_ids=[]))]
    seal(previous)
    current = list(rules)
    review = deepcopy(audit['source_review'])
    if mode == 'mixed_retry':
        current.append(dict(rules[0], id='P1-2', text='空商品列表的展示'))
        review.update(added=['P1-2'])
        review['links']['P1.1'].append('P1-2')
    calls = []

    def generate(_, blocks, *, system_prompt):
        body = json.loads(blocks[-1]['text'])
        calls.append(body['allowed_rule_ids'])
        assert len(calls) <= 2
        parts = [check(r['id'], r['text'], r['id'] == 'P3-1') for r in body['rules'] if r['source'] != 'P1']
        same = check('P1-1', previous['cases'][0]['expected'])
        if mode == 'evidence_only':
            same['evidence'] = '保存同一操作的视频和截图'
        parts.append(same)
        if 'P1-2' in calls[-1]:
            parts.append(check('P1-2', same['expected'] if len(calls) == 1 else '无商品时出现空列表'))
        return dict(checks=parts, questions=[]), {}, f'offline-{len(calls)}'

    monkeypatch.setattr(model, '_call', generate)
    token = model._RUN_BUDGET.set(dict(targeted=True, continuation=True, reuse_verified=True,
                                       confirmations=[], limit=40, used=0))
    log = []
    try:
        checkpoint = dict(rules=rules, result=previous, confirmations=[])
        api = dict(_reuse=retry.prepare_revision(src, checkpoint, digest, current, review))
        content = focus.bind(model._input(src, None)[0], [])
        final, _, _ = retry.design_checks('offline', content, current, previous, log, api)
    finally:
        model._RUN_BUDGET.reset(token)
    assert question in final['questions']
    if mode != 'repeated_notice':
        assert log[-1]['verification']['missing_rule_ids'] == ['P1-1']
        assert ('incomplete_replacement', retry._REPLACEMENT_NOTICE) in api['format_gaps']
    if mode == 'mixed_retry':
        assert any(c['expected'] == '无商品时出现空列表' for c in final['cases'])
