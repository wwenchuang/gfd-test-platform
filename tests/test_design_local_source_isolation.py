"""Reference repair must not fabricate support or discard independently traceable cases."""
from copy import deepcopy
import json

import pytest

from task_server.services import requirement_coverage as coverage, requirement_design_model as m


RULE = dict(id='P6-1', source='P6', kind='text', domain='app', text='设备详情可进入二级页')
NOTE = dict(id='P12', text='【补充确认】两个机型分别验收。')
MATERIAL = dict(title='设备装扮', app='com.example', version='1',
                clauses=[dict(id='P6', text=RULE['text']), NOTE], confirmed_criteria=[NOTE])


def draft(refs=None):
    def pair(i, citations):
        point = dict(id=f'T{i}', title=f'入口 {i}', expected='进入二级页', refs=citations)
        case = dict(id=f'C{i}', title=f'打开入口 {i}', point_ids=[point['id']], precondition='有适配数据',
                    steps=['点击入口'], expected='进入二级页',
                    plan=dict(kind='manual', platforms=['ios'], prerequisites=[], evidence='截图'))
        return point, case
    first, one = pair(1, ['P6'])
    second, two = pair(2, ['P12'] if refs is None else refs)
    return dict(points=[first, second], cases=[one, two], questions=[])


def execute(monkeypatch, answers, rules=None, *, gaps=None):
    calls, repairs = [], []
    def ask(name, content, *, system_prompt):
        calls.append((json.loads(content[-1]['text']), system_prompt))
        reply = deepcopy(answers[len(calls)-1])
        if isinstance(reply, Exception):
            raise reply
        return reply, {}, 'request-' + str(len(calls))
    monkeypatch.setattr(m, '_call', ask)
    content = [dict(type='text', text=json.dumps(MATERIAL))]
    out = m._generate_embedded_prd('offline', content, '', rules or [RULE], api_review={},
                                   format_gaps=gaps, repairs=repairs, verify_sources=True)[0]
    return out, calls, repairs


@pytest.mark.parametrize('reply', [
    {'T2': []}, {'T2': ['P12']}, {'T2': ['P7']}, {'T2': ['P6-2']},
    {'T2': ['P6', 'V1']}, {'T2': ['P6', 'P6-99']}, {'T2': 'P6,P12'}, {'T2': ['P6/P12']},
    {'T2': 'P12'}, {' T2 ': ['P6'], 'T2': ['P6']}, {'T2': ['P6'], 'T3': []},
    {'T2': [None]}, {'T2': {'ref': 'P6'}}, {}, None,
])
def test_unverified_point_and_all_dependent_cases_are_quarantined(monkeypatch, reply):
    source = draft()
    source['cases'].append(dict(source['cases'][0], id='C3', point_ids=['T1','T2'],
                                api_scenarios=[{'source_ref':'P6'}]))
    gaps = []
    out, calls, repairs = execute(monkeypatch, [source, dict(point_sources=reply)], gaps=gaps)
    assert out == dict(points=source['points'][:1], cases=source['cases'][:1], questions=[])
    assert len(calls) == 2 and list(calls[1][0]['points_to_verify']) == ['T2']
    assert calls[0][0]['required_local_sources'] == ['P6']
    assert calls[0][0]['allowed_source_ids'] == ['P6', 'P12']
    assert repairs[-1]['accepted'] is False and repairs[-1]['corrected_points'] == 0
    assert gaps[0][0] == 'invalid_refs' and 'P6' in gaps[0][1] and 'T2' in gaps[0][1]
    assert 'P6-99' not in str(gaps) and 'P6/P12' not in str(gaps)


@pytest.mark.parametrize('refs, expected', [
    (' P6 ', ['P6']), ('P6-1', ['P6']), (['P6-1', 'P6'], ['P6']), (['P6','P12'], ['P6','P12']),
])
@pytest.mark.parametrize('corrected', [False, True])
def test_exact_single_source_is_local_only_and_needs_no_extra_rewrite(monkeypatch, refs, expected, corrected):
    answers = [draft(), dict(point_sources={' T2 ': refs})] if corrected else [draft(refs)]
    gaps = []
    out, calls, _ = execute(monkeypatch, answers, gaps=gaps)
    assert len(calls) == 1 + int(corrected) and gaps == []
    assert out['points'][1]['refs'] == expected
    assert out['cases'] == draft()['cases']


def test_keep_independently_repaired_points(monkeypatch):
    source = draft()
    source['points'].append(dict(source['points'][1], id='T3'))
    source['cases'].append(dict(source['cases'][1], id='C3', point_ids=['T3']))
    gaps = []
    out, calls, repairs = execute(monkeypatch, [source, dict(point_sources={' T2 ':['P6'], 'T3':[]})], gaps=gaps)
    assert [c['id'] for c in out['cases']] == ['C1','C2']
    assert out['points'][1]['refs'] == ['P6'] and 'T3' in gaps[0][1]
    assert len(calls) == 2 and repairs[-1]['corrected_points'] == 1


def test_never_publish_partial_without_a_gap_sink_or_without_a_valid_case(monkeypatch):
    with pytest.raises(ValueError, match='invalid_refs'):
        execute(monkeypatch, [draft(), dict(point_sources={'T2':[]})])
    broken = draft()
    broken['cases'] = broken['cases'][1:]
    with pytest.raises(ValueError, match='invalid_refs'):
        execute(monkeypatch, [broken, dict(point_sources={'T2':[]})], gaps=[])


def test_keep_independent_batch_after_missing_sources(monkeypatch):
    broken = draft()
    broken['cases'] = broken['cases'][1:]
    manual_rule = dict(RULE, source='P12', id='P12-1', text=NOTE['text'], domain='operations')
    manual = draft()
    manual.update(points=manual['points'][1:], cases=manual['cases'][1:])
    gaps = []
    out, calls, _ = execute(monkeypatch, [broken, dict(point_sources={'T2':[]}), manual],
                            [RULE, manual_rule], gaps=gaps)
    assert [c['id'] for c in out['cases']] == ['OpsC2']
    assert gaps[0][0] == 'invalid_refs' and len(calls) == 3


def test_no_credit_after_an_apparently_successful_review(monkeypatch, tmp_path):
    from task_server.services import ui_case_draft_service as ui
    monkeypatch.setattr(ui, '_top3_examples', lambda *a, **kw: [])
    monkeypatch.setattr(m, 'dashscope_text_model', lambda: 'offline')
    monkeypatch.setattr(m, '_inventory_embedded_prd', lambda *a: ([RULE], []))
    review = dict(completed=True, pending=[], added=[], checked=1, links={'P6.1':['P6-1']})
    monkeypatch.setattr(m, '_reconcile_prd_sources_chunked', lambda *a, **kw: ([RULE], review))
    source = dict(MATERIAL, prototypes=[], material_scope='refreshed', confirmed_source_ids=['P12'],
                  requirement_ref=dict(requirement_id='123'))
    replies = iter([draft(), dict(point_sources=dict(T2=[])), dict(coverage={'P6-1':['C1']}, unsupported={})])
    calls = []
    def respond(*a, **kw):
        calls.append(a)
        return next(replies), {}, 'offline'
    monkeypatch.setattr(m, '_call', respond)
    result = m.generate(source, tmp_path)
    assert len(calls) == 3 and [c['id'] for c in result['cases']] == ['C1']
    assert result['checks']['partial'] and not result['checks']['draft_complete']
    assert result['evidence']['audit_sha256'] == coverage.audit_fingerprint(result)
    assert result['evidence']['embedded_prd_audit']['format_issues']
    assert not coverage.audit_complete(result)
    assert coverage.review_gaps(result)[0]['code'] == 'design_incomplete'


@pytest.mark.parametrize('broken', [m._ResponseTooLong('response_too_large'), None,
                                    dict(point_sources={'T2':['P6']}, title='不要替换原始断言')])
def test_bad_recheck_payload_does_not_rewrite_or_split_good_cases(monkeypatch, broken):
    gaps = []
    out, calls, repairs = execute(monkeypatch, [draft(), broken], gaps=gaps)
    assert len(calls) == 2
    assert out['cases'] == draft()['cases'][:1] and out['points'] == draft()['points'][:1]
    assert gaps[0][0] == 'invalid_refs' and repairs[-1]['accepted'] is False


def test_normalization_is_atomic_when_a_case_binding_is_invalid(monkeypatch):
    source = draft(['P6'])
    source['points'][0]['refs'] = 'P6-1'
    source['cases'][1]['point_ids'] = ['T9']
    before = deepcopy(source)
    monkeypatch.setattr(m, '_call', lambda *a, **kw: (dict(case_points={' C2 ': ['T9']}), {}, 'offline'))
    with pytest.raises(ValueError, match='invalid_point_ids'):
        m._recheck_batch_sources('offline', source, dict(acceptance_inventory=[RULE], allowed_source_ids=['P6']),
                                 [], [], format_gaps=[])
    assert source == before
