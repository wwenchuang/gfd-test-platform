"""Exercise a quarantined mobile point alongside a separate, repairable requirement."""
from copy import deepcopy
import json

import pytest
from test_design_local_source_isolation import MATERIAL, RULE, draft
from task_server.services import requirement_coverage as coverage, requirement_design_model as m


@pytest.mark.parametrize('mode', ['complete', 'partial_source', 'unrelated_loss', 'no_progress',
                                  'bad_recheck', 'foreign_citation', 'timeout', 'bad_first_review',
                                  'already_linked', 'mixed_gaps'])
def test_keeps_bad_points_out_of_independent_repair_and_sync(monkeypatch, tmp_path, mode):
    from task_server.services import ui_case_draft_service as ui
    monkeypatch.setattr(ui, '_top3_examples', lambda *a, **kw: [])
    monkeypatch.setattr(m, 'dashscope_text_model', lambda: 'offline')
    rules = [RULE, dict(RULE, id='P6-2', text='点击返回后恢复设备详情页')]
    monkeypatch.setattr(m, '_inventory_embedded_prd', lambda *a: (rules, []))
    review = dict(completed=True, pending=[], added=[], checked=2, links={'P6.1':['P6-1'],'P6.2':['P6-2']})
    if mode == 'partial_source':
        review.update(completed=False, checked=3, pending=['P6.3'], issues={'P6.3':'invalid_decision'})
    monkeypatch.setattr(m, '_reconcile_prd_sources_chunked', lambda *a, **kw: (rules, review))
    source = dict(deepcopy(MATERIAL), prototypes=[], material_scope='refreshed', confirmed_source_ids=['P12'],
                  requirement_ref=dict(requirement_id='123'))
    source['clauses'][0]['text'] += '。' + rules[1]['text']
    if mode == 'mixed_gaps':
        original = m._generate_embedded_prd
        def add_other_problem(*a, **kw):
            answer = original(*a, **kw)
            kw['format_gaps'].append(('invalid_expected','未核对预期'))
            return answer
        monkeypatch.setattr(m, '_generate_embedded_prd', add_other_problem)
    supplement = draft()
    supplement['points'] = [dict(supplement['points'][0], title='返回', expected='恢复设备详情页',
                                 refs=['P500'] if mode == 'foreign_citation' else ['P6'])]
    supplement['cases'] = [dict(supplement['cases'][0], title='复核返回', steps=['点击返回'], expected='恢复设备详情页')]
    first = dict(coverage={'P6-1':['C1'], 'P6-2':['C1'] if mode == 'already_linked' else []}, unsupported={})
    second = dict(coverage={'P6-1':[] if mode == 'unrelated_loss' else ['C1'],
                            'P6-2':[] if mode == 'no_progress' else ['RepairC1']}, unsupported={})
    calls = []
    def respond(_, content, **kw):
        calls.append(json.loads(content[-1]['text']))
        number = len(calls)
        if (number == 3 and mode == 'bad_first_review') or (number == 5 and mode == 'bad_recheck'):
            raise RuntimeError('invalid_model_response')
        if number == 4:
            assert [v['id']for v in calls[-1]['required_rules']] == ['P6-2']
            assert calls[-1]['existing_titles'] == ['打开入口 1']
            if mode == 'timeout':
                raise TimeoutError()
        answer = [draft(), dict(point_sources=dict(T2=[])), first, supplement, second][number-1]
        return deepcopy(answer), {}, 'offline'
    monkeypatch.setattr(m, '_call', respond)
    result = m.generate(source, tmp_path)
    expected_calls = 3 if mode in ('already_linked', 'mixed_gaps', 'bad_first_review') else (
        4 if mode in ('timeout', 'foreign_citation') else 5)
    assert len(calls) == expected_calls
    accepted = mode in ('complete', 'partial_source')
    assert [x['id'] for x in result['cases']] == (['C1','RepairC1'] if accepted else ['C1'])
    assert [x['id'] for x in result['points']] == (['T1','RepairT1'] if accepted else ['T1'])
    evidence = result['evidence']
    audit = evidence['embedded_prd_audit']
    assert audit['format_issues'] and 'T2' in audit['format_issues'][0]
    assert audit['source_review']['completed'] == (mode != 'partial_source')
    assert result['checks']['partial'] and not result['checks']['draft_complete']
    assert evidence['audit_sha256'] == coverage.audit_fingerprint(result)
    assert not coverage.audit_complete(result)
    assert not coverage.design_sync_coverage(result, {'design_sync_policy':coverage.DESIGN_SYNC_POLICY},
                                             coverage.review_gaps(result))
    assert evidence['repairs'][-1]['accepted'] == accepted
