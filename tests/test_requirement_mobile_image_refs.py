"""Exercise image-scoped generation with synthetic model replies and no network."""
import json

import pytest

from task_server.services import requirement_design_model as model


def run_batch(monkeypatch, refs, *rechecks, missing_expected=(), clauses=None):
    document = dict(title='设置', app='app', version='1',
                    clauses=clauses or [dict(id='P5', text='成功后写入记录')])
    content = [dict(type='text', text=json.dumps(document))]
    rules = []
    for number, label in ((13, '调节区'), (17, '历史记录')):
        source = f'V{number}'
        content.extend([dict(type='text', text=json.dumps(dict(id=source, kind='prd_image'))),
                        dict(type='image_url', image_url=dict(url='mock-image-' + source))])
        rules.append(dict(id=source+'-1', source=source, domain='app', kind='ui', text=label))
    draft = dict(points=[], cases=[], questions=[])
    for index, value in enumerate(refs, 1):
        point = dict(id=f'T{index}', title=f'检查布局 {index}', refs=value, expected='显示对应区域')
        if index in missing_expected:
            point.pop('expected')
        draft['points'].append(point)
        draft['cases'].append(dict(id=f'C{index}', point_ids=[point['id']], title='核对界面',
                                   precondition='进入设置', steps=['打开设置详情'], expected='显示对应区域'))
    calls, repairs, gaps = [], [], []
    replies = iter([draft, *rechecks])

    def ask(name, payload, *, system_prompt):
        assert payload[:-1] == content[1:]
        calls.append((json.loads(payload[-1]['text']), system_prompt))
        return next(replies), {}, 'offline'

    monkeypatch.setattr(model, '_call', ask)
    out = model._generate_embedded_prd('offline', content, '', rules, format_gaps=gaps, repairs=repairs,
                                       api_review={}, verify_sources=True)[0]
    return out, calls, repairs, gaps


def test_verified_image_batch_normalizes_only_exact_ids_without_new_request(monkeypatch):
    out, calls, repairs, gaps = run_batch(monkeypatch, [' V13 ', 'V17-1', ['V13-1', 'V13', 'V17']])
    assert len(calls) == 1 and not gaps and not repairs
    assert [p['refs'] for p in out['points']] == [['V13'], ['V17'], ['V13', 'V17']]
    assert calls[0][0]['image_rule_ids'] == {'V13': ['V13-1'], 'V17': ['V17-1']}
    assert 'comparison_text' in calls[0][1]


def test_exact_scalar_supports_targeted_expectation_repair(monkeypatch):
    answer = dict(expectations=dict(T1=dict(expected='显示调节区', rule_ids=['V13-1'])))
    out, calls, repairs, gaps = run_batch(monkeypatch, ['V13-1', ['V17']], answer, missing_expected=[1])
    assert calls[1][0]['points_to_verify']['T1']['allowed_rule_ids'] == ['V13-1']
    assert len(calls) == 2 and repairs[-1]['corrected_points'] == 1 and not gaps
    assert out['points'][0]['expected'] == '显示调节区' and out['points'][0]['refs'] == ['V13']


def test_partial_expectations_retain_explicit_rule_links(monkeypatch):
    answer = dict(expectations=dict(T1=dict(expected='显示调节区', rule_ids=['V13-1'])))
    out, calls, repairs, gaps = run_batch(monkeypatch, ['V13', 'V17', 'V17'], answer, missing_expected=[1, 2])
    assert [c['id'] for c in out['cases']] == ['C1', 'C3']
    assert len(calls) == 2 and repairs[-1]['pending_points'] == 1 and not repairs[-1]['accepted']
    assert 'T2' in gaps[0][1]


def test_scope_informs_setup_but_cannot_be_cited_as_visual_proof(monkeypatch):
    users = '目标用户为客服、售后及研发测试人员'
    series = '适用机器系列 ｜ XH22 系列'
    clauses = [dict(id='P1', text=users + '\n收到完成回执后提示已结束'),
               dict(id='P2', text='【PRD 文档表格 · 二、需求范围 第 2 行】' + series)]
    out, calls, _, gaps = run_batch(monkeypatch, [['V13'], ['P1']], dict(point_sources=dict(T2=['P2'])),
                                    clauses=clauses)
    body, prompt = calls[0]
    assert body['scope_context'] == [users, series] and 'scope_context' in prompt
    assert body['allowed_source_ids'] == ['V13', 'V17']
    assert len(gaps) == 1 and [c['id'] for c in out['cases']] == ['C1']


def test_one_missing_point_does_not_discard_other_image_corrections(monkeypatch):
    answer = dict(point_sources={' T1 ': 'V13-1', 'T3': ['V17'], 'T4': [], 'T5': ['V13', 'P5']})
    out, calls, repairs, gaps = run_batch(monkeypatch, [[], None, 'T3', ['P5'], ['V1'], ['V13']], answer)
    assert len(calls) == 2
    assert set(calls[1][0]['points_to_verify']) == {'T1', 'T2', 'T3', 'T4', 'T5'}
    assert calls[1][0]['related_cases']['C1']['point_ids'] == ['T1']
    assert 'C6' not in calls[1][0]['related_cases']
    assert [c['id'] for c in out['cases']] == ['C1', 'C3', 'C6']
    assert [p['refs'] for p in out['points']] == [['V13'], ['V17'], ['V13']]
    assert len(gaps) == 3 and not repairs[-1]['accepted']
    assert repairs[-1]['pending_reasons'] == {'T2': 'omitted', 'T4': 'unverified', 'T5': 'invalid_refs'}


@pytest.mark.parametrize('bad', [
    'V13,V17', 'V13-2', 'V13/17', 'T1', 'P5', 'V1', '1', 'V013', ['V13', 'P5'], {'source': 'V13'},
])
def test_unsupported_or_ambiguous_refs_cannot_be_guessed(monkeypatch, bad):
    out, calls, repairs, gaps = run_batch(monkeypatch, [bad, ['V17']], dict(point_sources={'T1': bad}))
    assert len(calls) == 2 and len(gaps) == 1 and not repairs[-1]['accepted']
    assert [c['id'] for c in out['cases']] == ['C2']


@pytest.mark.parametrize('reply', [{'T1': 'V13', ' T1 ': 'V13'}, {'T1': 'V13', 'T8': 'V13'}])
def test_conflicting_or_foreign_keys_are_not_partial_replies(monkeypatch, reply):
    out, calls, repairs, gaps = run_batch(monkeypatch, [[], [], ['V17']], dict(point_sources=reply))
    assert len(calls) == 2 and len(gaps) == 2 and not repairs[-1]['accepted']
    assert [c['id'] for c in out['cases']] == ['C3']


def test_visual_only_recheck_excludes_unrelated_comparison_material(monkeypatch):
    answer = dict(point_sources={'T1': []})
    out, calls, repairs, gaps = run_batch(monkeypatch, [['P5'],['V17']],answer)
    assert calls[0][0]['text_rule_ids']=={}
    assert calls[0][0]['comparison_text']
    assert 'comparison_text' not in calls[1][0] and 'reference_styles' not in calls[1][0]
    assert calls[1][0]['allowed_source_ids']==['V13','V17']
    assert gaps and repairs[-1]['pending_reasons']=={'T1':'unverified'}
