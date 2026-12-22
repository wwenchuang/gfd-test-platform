"""An old pilot toggle can request special coverage, never a generation count."""
import pytest

from task_server.services import feishu_development_design as generation
from task_server.services import feishu_prd_first as pilot
from task_server.services import feishu_wiki_acceptance as wiki
from task_server.services import workbench_design_materials as materials


@pytest.mark.parametrize('settings,expanded', [
    ({}, False),
    ({'figma_focus':'仅提供补充说明'}, False),
    ({'figma_case_limit':14}, True),
    ({'figma_case_limit':3}, True),
    ({'figma_case_limit':91}, True),
    ({'expand_coupon_tiers':True}, True),
    ({'figma_case_limit':14, 'expand_coupon_tiers':False}, False),
    ({'expand_coupon_tiers':'false'}, False),
])
def test_legacy_pilot_switch_never_passes_a_design_budget(monkeypatch, settings, expanded):
    config = dict(project_key='P', work_item_type_key='story', app_id='A', acceptance_field='wiki')
    rule = dict(figma_field='link', planning_version_id='2', allowed_nodes=['design'],
                focus='原始关注点', figma_review_notes=['保留待确认项'], **settings)
    policy = dict(aliases=['兑换'], case_link_fields=['cases'], prd_first=rule)
    row = dict(owner='qa', story='1', result='{}')
    item = dict(name='兑换', fields=[dict(field_key='planning_version', field_value=[2])],
                current_nodes=[dict(id='design')])
    frame = 'https://www.figma.com/design/Mobile/name?node-id=1-2'
    monkeypatch.setattr(pilot.project, 'project_headers', lambda: {})
    monkeypatch.setattr(materials, 'document_material', lambda *_: wiki.DocumentMaterial(['核对当前需求']))
    monkeypatch.setattr(materials, 'approval_revision', lambda *a, **k: 'revision')
    monkeypatch.setattr(materials, 'discover_figma', lambda *a, **k: materials.FigmaDesign(links=[frame]))

    def generate(scope, event, links):
        assert links == [frame]
        assert 'design_case_limit' not in scope
        assert scope.get('expand_coupon_tiers', False) is expanded
        if expanded:
            assert scope.get('design_evidence_notes') == ['保留待确认项']
        return dict(status='design_busy')

    monkeypatch.setattr(generation, 'create_design', generate)
    assert pilot.advance(row, config, policy, story_reader=lambda *_:item)['status'] == 'design_busy'


@pytest.mark.parametrize('legacy', [None, 9, 18, 100])
def test_source_id_does_not_depend_on_retired_case_count(monkeypatch, legacy):
    config = dict(user_id='qa', expand_coupon_tiers=True, design_evidence_notes=['版本差异待确认'])
    if legacy is not None:
        config['design_case_limit'] = legacy
    event = dict(title='积分账户', requirement_id='7', app_id='app', source='feishu',
                 revision='revision', acceptance_criteria=['兑换完成可查到对应流水'])
    stored = []
    monkeypatch.setattr(generation.requirement_design, '_store',
                        lambda owner, meta, images: stored.append(meta) or 'sid')
    generation.store_source(config, event, None)
    assert 'design_case_limit' not in stored[0]
    assert stored[0]['expand_coupon_tiers'] is True
    assert stored[0]['design_evidence_notes'] == config['design_evidence_notes']
