"""Offline continuation of audited, but incompletely generated, rule pages."""
from copy import deepcopy
import json

import pytest

from task_server.services import requirement_design_model as model
from task_server.services import requirement_mobile_retry as retry
from task_server.services.requirement_focused_retry import bind
from test_requirement_reusable_design import check, sample, seal


PREFIX = '下列规则的用例仍需补齐。'
NOTES = [PREFIX+'P2-1、P3-1', PREFIX+'P4-1']
PRODUCT = PREFIX+'P4-1 的库存是否包含预订？'


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(model, '_call', lambda *a, **k: pytest.fail('unexpected model call'))
    token = model._RUN_BUDGET.set(dict(targeted=True, continuation=True, reuse_verified=True,
                                       confirmations=[], used=0, limit=40))
    try:
        yield
    finally:
        model._RUN_BUDGET.reset(token)


def archive():
    src, rules, old, digest = sample()
    ev = old['evidence']
    ev.update(confirmed_design=[], repairs=[])
    audit = ev['embedded_prd_audit']
    audit.update(format_issues=list(NOTES), uncovered_rule_ids=['P2-1','P3-1','P4-1'])
    old['coverage']['requirements'][2]['case_ids'] = []
    old['questions'].extend([PRODUCT, *NOTES])
    for ids in (['P2-1','P3-1'], ['P4-1']):
        for error in ('missing_check_rules', 'invalid_checks'):
            ev['repairs'].append(dict(reason='复核批次引用与格式', accepted=False, error_code=error,
                                      pending_rule_ids=list(ids)))
    seal(old)
    return src, rules, old, digest


def prepare(src, rules, old, digest):
    checkpoint = dict(rules=rules, result=old, confirmations=[])
    return retry.prepare_revision(src, checkpoint, digest, rules,
                                  old['evidence']['embedded_prd_audit']['source_review'])


@pytest.mark.parametrize('mode', ['valid', 'missing_api', 'echo', 'timeout'])
def test_resume_only_verified_pending_pages(monkeypatch, mode):
    src, rules, old, digest = archive()
    original = deepcopy(old)
    work = prepare(src, rules, old, digest)
    assert work and work['receipt']['retained_case_ids'] == ['C1']
    assert work['receipt']['rule_ids'] == ['P2-1','P3-1','P4-1']
    assert not work['receipt'].get('retry_duplicate_rules')
    calls = []

    def reply(engine, blocks, *, system_prompt):
        data = json.loads(blocks[-1]['text'])
        calls.append(data)
        assert 'P1-1' not in data['allowed_rule_ids']
        assert not set(NOTES).intersection(data['previous_questions'])
        if mode == 'timeout':
            raise TimeoutError()
        checks = [check(k, '核实当前条件下的业务结果'+k, k == 'P3-1' and mode != 'missing_api')
                  for k in data['allowed_rule_ids']]
        return dict(checks=checks, questions=[NOTES[0]] if mode == 'echo' else ['新增业务疑问？']), {}, 'offline'

    monkeypatch.setattr(model, '_call', reply)
    api, log = {'_reuse':work}, []
    draft, _, _ = retry.design_checks('fixture', bind(model._input(src, None)[0], []), rules, old, log, api)
    assert old == original and calls[0]['required_reads'] == ['P3-1']
    assert PRODUCT in draft['questions'] and old['questions'][0] in draft['questions']
    assert log[-1]['batch_resume'] == dict(
        notices=NOTES, rule_ids=['P2-1','P3-1','P4-1'],
        kept=[q for q in NOTES if q in draft['questions']])
    if mode in ('timeout','missing_api'):
        assert not log[-1]['verification']['complete'] and api['format_gaps']
        assert set(NOTES) <= set(draft['questions'])
    else:
        assert log[-1]['verification']['complete'] and not api.get('format_gaps')
        assert NOTES[1] not in draft['questions'] and api['claims']
        assert (NOTES[0] in draft['questions']) == (mode == 'echo')


@pytest.mark.parametrize('issue', ['mixed','unrecorded','foreign','accepted','partial','covered',
                                   'mismatch','wrong_error','old','extra','wrong_order','no_question',
                                   'unknown','duplicate','invalid_source','invalid_skill'])
def test_untrusted_or_other_diagnostics_use_existing_fallback(issue):
    src, rules, old, digest = archive()
    ev = old['evidence']
    audit = ev['embedded_prd_audit']
    receipt = ev['repairs'][0]
    if issue == 'mixed': audit['format_issues'].append(retry._REPLACEMENT_NOTICE)
    if issue == 'unrecorded': ev['repairs'].pop(0)
    if issue == 'foreign': audit['format_issues'][0] = PREFIX+'P99-1'
    if issue == 'accepted': receipt['accepted'] = True
    if issue == 'partial': audit['missing_rule_count'] = 1
    if issue == 'covered': old['coverage']['requirements'][2]['case_ids'] = ['C3']
    if issue == 'mismatch': audit['uncovered_rule_ids'].remove('P3-1')
    if issue == 'wrong_error': receipt['error_code'] = 'invalid_checks'
    if issue == 'old': ev['prompt_version'] = 'earlier'
    if issue == 'extra': ev['repairs'].append(dict(verification={}))
    if issue == 'wrong_order': receipt['pending_rule_ids'].reverse()
    if issue == 'no_question': old['questions'].remove(NOTES[0])
    if issue == 'unknown': audit['format_issues'].append('另有其他问题')
    if issue == 'duplicate': audit['format_issues'].append(NOTES[0])
    if issue == 'invalid_source': audit['source_review']['completed'] = False
    if issue == 'invalid_skill': audit['skill_revision'] = 'earlier'
    seal(old)
    assert prepare(src, rules, old, digest) is None


@pytest.mark.parametrize('mode', ['empty', 'steps', 'api', 'timeout', 'mixed', 'permission',
                                  'invalid_model', 'budget', 'strict', 'not_continuation'])
def test_split_page_only_isolates_persistent_local_row_errors(monkeypatch, mode):
    budget = model._RUN_BUDGET.get()
    if mode == 'budget':
        budget['limit'] = 3
    if mode == 'not_continuation':
        budget['continuation'] = False
    calls, history, missing = [], [], []
    group = [dict(id=f'P{i}-1', source=f'P{i}', text='查看设备状态') for i in (1, 2)]

    def ask(engine, blocks, *, system_prompt):
        data = json.loads(blocks[-1]['text'])
        calls.append(data)
        keys = data['allowed_rule_ids']
        if len(keys) > 1:
            return dict(checks=[], questions=[]), {}, 'split'
        if keys == ['P2-1']:
            assert 'correction' not in data
            return dict(checks=[check('P2-1','显示设备状态')],questions=['需核实显示范围']), {}, 'sibling'
        if mode == 'timeout' or mode == 'mixed' and len(calls) == 3:
            raise TimeoutError()
        if mode in ('permission','invalid_model'):
            raise ValueError('model_http_403' if mode == 'permission' else 'invalid_model')
        bad = check('P1-1','显示设备状态')
        if mode == 'steps':
            bad['steps'] = []
        return dict(checks=[bad] if mode in ('api','steps') else [], questions=[]), {}, 'bad-row'

    monkeypatch.setattr(model, '_call', ask)
    if mode == 'strict':
        with pytest.raises(ValueError, match='invalid_checks'):
            retry._make_group('fixture', [], {}, group, set(), history)
        return
    draft, _, tag = retry._make_group('fixture', [], {}, group, {'P1-1'} if mode=='api' else set(),
                                      history, incomplete=missing)
    assert budget['used'] == len(calls) <= budget['limit']
    if mode in ('empty','steps','api'):
        assert missing == ['P1-1'] and tag == 'sibling'
        assert draft['cases'][0]['_candidate_rules'] == ['P2-1']
        assert draft['questions'] == ['需核实显示范围']
        assert [r['allowed_rule_ids'] for r in calls[2:]] == [['P1-1'],['P1-1'],['P2-1']]
    else:
        assert draft is None and missing == ['P1-1','P2-1']
        assert all(c['allowed_rule_ids'] != ['P2-1'] for c in calls)
