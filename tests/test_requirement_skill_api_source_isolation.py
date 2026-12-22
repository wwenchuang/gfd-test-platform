"""A broken optional assertion must not erase an otherwise useful draft."""
import pytest
from task_server.services import requirement_design_model as model
from test_requirement_skill_embedded_api_design import answer, scene, scoped, compact, QUERY, GUI


@pytest.mark.parametrize('citation', ['P2', 'P2-1', 'V1', 'V1-1', 'P44', 'untrusted string', '', None, []])
def test_bad_api_link_stays_unbound_while_a_valid_sibling_keeps_its_source(monkeypatch, citation):
    draft = answer('P1')
    draft['cases'][0]['api_scenarios'] = [scene(citation), scene('P1-1')]
    rows = [('P1', QUERY, 'app'), ('P2', GUI, 'app'), ('V1', GUI, 'app')]
    result, _ = scoped(monkeypatch, rows, [draft])
    assert len(result['cases']) == 1
    assert [s['source_ref'] for s in result['cases'][0]['api_scenarios']] == ['P1']
    assert result['checks']['partial'] and result['questions']
    assert 'untrusted string' not in str(result)
    assert result['checks'].get('draft_complete') is False or any(
        not row['case_ids'] for row in result['coverage']['requirements'])


def test_screenshot_cannot_support_an_api_assertion(monkeypatch):
    draft = answer('V1')
    draft['cases'][0]['api_scenarios'] = [scene('V1')]
    result, _ = scoped(monkeypatch, [('V1', GUI, 'app')], [draft])
    assert result['cases'][0]['plan']['kind'] == 'ui'
    assert not result['cases'][0].get('api_scenarios')
    assert result['checks']['partial'] and not result['checks']['draft_complete']


def test_compact_manual_cannot_claim_other_points(monkeypatch):
    value = compact()
    row = value['checks'][0]
    row['rule_ids'] = ['P1-1']
    row['api_scenarios'] = [scene('P2-1')]
    result, _ = scoped(monkeypatch, [('P1', GUI, 'operations'), ('P2', QUERY, 'operations')], [value])
    assert not result['cases'][0].get('api_scenarios')
    assert result['cases'][0]['plan']['kind'] == 'manual'
    assert result['checks']['partial'] and result['questions']


def test_strict_binding_without_a_gap_recorder_still_rejects_unknown_ids():
    draft = answer()
    draft['cases'][0]['api_scenarios'] = [scene('P2')]
    with pytest.raises(ValueError, match='invalid_api_scenario_source'):
        model._bind_embedded_refs(draft, [dict(id='P1-1', source='P1')])


def test_native_api_plan_does_not_infer_a_fallback_on_bad_citation(monkeypatch):
    draft = answer()
    draft['cases'][0]['plan'].update(kind='api', platforms=['service'])
    draft['cases'][0]['api_scenarios'] = [scene('P2')]
    with pytest.raises(ValueError, match='invalid_api_scenario_source'):
        scoped(monkeypatch, [('P1', QUERY, 'app')], [draft])


@pytest.mark.parametrize('bad', ['P404', 'V1', None, ['P1']])
def test_orphan_in_valid_ui_draft_holds_both_sync_gates(monkeypatch, tmp_path, bad):
    from task_server.services import feishu_prd_first as sync, requirement_coverage
    from test_requirement_skill_embedded_api_design import generated
    draft = answer()
    draft['cases'][0]['api_scenarios'] = [scene(bad)]
    result = generated(monkeypatch, tmp_path, GUI, draft)
    assert result['cases'][0]['id'] == 'C1'
    assert not result['cases'][0].get('api_scenarios') and result['checks']['partial']
    assert any(item['code'] in sync.QUALITY_GAPS for item in requirement_coverage.review_gaps(result))
