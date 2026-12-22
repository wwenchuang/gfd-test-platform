"""Version-card scope failures must not guess an owner change or trigger side effects."""
import json

import pytest

from task_server.services import my_test_versions as cards, requirement_command_jobs as jobs
from task_server.services import requirement_version_case_design as flow
from test_review_design_materials import version


LINK = 'https://project.feishu.cn/example/story/detail/71'
CONFIG = dict(mode='development_design', work_item_type_key='story', project_key='p', app_id='app')
ROW = dict(story='71', owner='test', result=json.dumps(dict(
    selection=dict(planning_version_id='52', version_case_design=True), status='prd_sync_waiting_node')))


@pytest.fixture
def story(monkeypatch):
    node = dict(id='design', name=flow.DESIGN_NODE, owners=['tester'])
    item = dict(id=71, simple_name='example', name='示例需求', current_nodes=[node.copy()],
                workflow_infos=dict(workflow_nodes=[node]),
                fields=[dict(field_key='planning_version', field_value=[52])])
    monkeypatch.setattr(flow.project, 'project_headers', lambda: {'X-USER-KEY': 'tester'})
    monkeypatch.setattr(jobs, '_story', lambda *args: item)

    def forbidden(*args, **kwargs):
        pytest.fail('blocked scope must not enqueue, read documents or write back')
    for module, key in [(jobs, 'enqueue'), (jobs, '_sync_and_writeback'), (jobs, '_finish_node'),
                        (flow.materials, 'document_material'), (flow.project, 'project_post')]:
        monkeypatch.setattr(module, key, forbidden)
    return item


def blocked(reason):
    return dict(status='version_design_scope_changed', reason=reason)


@pytest.mark.parametrize('versions,reason', [
    ([], 'planning_version_unverified'), (None, 'planning_version_unverified'),
    ([52, None], 'planning_version_unverified'), ([53], 'planning_version_mismatch'),
    ([52, '53'], 'planning_version_ambiguous'),
])
def test_version_card_and_waiting_command_preserve_version_reason(story, versions, reason):
    story['fields'][0]['field_value'] = versions
    if reason == 'planning_version_ambiguous':
        story['relation_fields_detail'] = [dict(field_key='planning_version', detail=[
            dict(project_key='p', work_item_type_key='version', story_id=i) for i in versions])]
        assert list(cards._relations(story, 'p')) == [('version', '52'), ('version', '53')]
    assert flow.start('test', [CONFIG], LINK, '52') == blocked(reason)
    result = flow.advance(ROW, CONFIG, {})
    assert result == cards.summarize_command(result) == blocked(reason)


@pytest.mark.parametrize('problem,reason', [
    ('missing', 'design_node_unverified'), ('duplicate', 'design_node_unverified'),
    ('invalid_id', 'design_node_unverified'), ('duplicate_active', 'design_node_unverified'),
    ('owner_missing', 'design_owner_unverified'), ('active_owner_missing', 'design_owner_unverified'),
    ('owner_string', 'design_owner_unverified'),
    ('owner_empty', 'design_owner_unverified'), ('another_owner', 'design_owner_mismatch'),
])
def test_node_and_owner_failures_never_borrow_an_unverified_identity(story, problem, reason):
    nodes = story['workflow_infos']['workflow_nodes']
    if problem == 'missing':
        nodes.clear()
    elif problem == 'duplicate':
        nodes.append(dict(nodes[0], id='another'))
    elif problem == 'invalid_id':
        nodes[0]['id'] = None
    elif problem == 'duplicate_active':
        story['current_nodes'].append(dict(nodes[0], owners=['other']))
    elif problem == 'active_owner_missing':
        story['current_nodes'][0].pop('owners')
    elif problem == 'owner_missing':
        nodes[0].pop('owners')
        story['current_nodes'] = []
    else:
        story['current_nodes'][0]['owners'] = dict(
            owner_string='tester-extra', owner_empty=[], another_owner=['other'])[problem]
    assert flow.start('test', [CONFIG], LINK, '52') == blocked(reason)
    assert flow.advance(ROW, CONFIG, {}) == blocked(reason)


def test_unmatched_scope_and_unreadable_project_never_echo_error_text(story, monkeypatch):
    assert flow.start('test', [], LINK, '52') == blocked('design_scope_unverified')
    assert flow.start('test', [CONFIG, CONFIG], LINK, '52') == blocked('design_scope_unverified')
    story['simple_name'] = 'other'
    assert flow.start('test', [CONFIG], LINK, '52') == blocked('design_scope_unverified')

    def rejected(*args):
        raise flow.project.ProjectRejected('private response')
    monkeypatch.setattr(jobs, '_story', rejected)
    assert flow.start('test', [CONFIG], LINK, '52') == blocked('design_story_unverified')


def test_read_current_owners_on_each_tick_and_on_completed_design_refresh(story, monkeypatch):
    def request(cfg, story_id, fields, headers):
        return dict(story, current_nodes=[dict(id='design', owners=['other'])]) if 'current_nodes' in fields else story
    monkeypatch.setattr(jobs, '_story', request)
    assert flow.advance(ROW, CONFIG, {}) == blocked('design_owner_mismatch')
    story['workflow_infos']['workflow_nodes'][0]['actual_finish_time'] = 10
    result = flow.refresh_materials(ROW, CONFIG, {}, 'refresh')
    assert result['status'] == 'blocked' and result['scope_reason'] == 'design_owner_mismatch'
    assert result['reason'] == 'version_design_scope_changed'


def test_an_inactive_owned_node_is_still_a_wait_not_a_scope_failure(story):
    story['current_nodes'] = [dict(id='other')]
    story['fields'][0]['field_value'] = [52, '52']
    assert flow.advance(ROW, CONFIG, {}) == {'status': 'prd_sync_waiting_node'}


@pytest.mark.parametrize('problem,reason', [
    ('inactive', 'design_node_inactive'), ('reassigned', 'design_owner_mismatch'),
    ('replaced', 'design_node_unverified'),
])
def test_late_scope_change_prevents_writeback(version, monkeypatch, problem, reason):
    run, _, item, _, calls, _, _ = version
    initial = flow.generation.create_design

    def changed(*args):
        result = initial(*args)
        if problem == 'inactive':
            item['current_nodes'] = []
        elif problem == 'reassigned':
            item['current_nodes'] = [dict(id='design', owners=['other'])]
        else:
            fresh = dict(item['current_nodes'][0], id='replacement')
            item['workflow_infos']['workflow_nodes'][0] = fresh
            item['current_nodes'] = [fresh]
        return result
    monkeypatch.setattr(flow.generation, 'create_design', changed)
    result = run()
    assert result['status'] == 'version_design_scope_changed' and result['reason'] == reason
    assert not calls


@pytest.mark.parametrize('expected', ['', None, False])
def test_bad_stored_version_never_matches_a_valid_story(story, expected):
    row = dict(ROW, result=json.dumps(dict(
        selection=dict(planning_version_id=expected), status='prd_sync_waiting_node')))
    assert flow.advance(row, CONFIG, {}) == blocked('planning_version_unverified')


@pytest.mark.parametrize('malformed', [['bad-node'], {'id': 'design'}, [None]])
def test_unreadable_current_assignment_is_not_a_waiting_or_completed_node(story, malformed):
    story['current_nodes'] = malformed
    assert flow.advance(ROW, CONFIG, {}) == blocked('design_node_unverified')


@pytest.mark.parametrize('value,expected', [
    ('', 'active'), (None, 'active'), (0, 'active'),
    (1797309000000, 'completed'), ('2026-12-10T01:52:08.742Z', 'completed'),
    ('2026-12-10T01:52:08.123456789+08:00', 'completed'),
    ('2026-12-10T01:52:08', 'completed'),
    ('2026-12-10', 'unverified'), (' ', 'unverified'), ('0','unverified'),
    ('2026-02-31T00:00:00Z', 'unverified'), ('2026-12-14T25:99:60Z', 'unverified'),
    ('bad', 'unverified'), (True, 'unverified'), (-1, 'unverified'), ([], 'unverified')])
def test_live_workflow_completion_wire_values(story, value, expected):
    node = story['workflow_infos']['workflow_nodes'][0]
    node['actual_finish_time'] = value
    if expected == 'completed':
        story['current_nodes'] = []
    assert flow._node_snapshot(story,flow.DESIGN_NODE,'tester')['status'] == expected
    if expected == 'unverified':
        assert flow._node_scope(story, 'tester')[2] == 'design_node_unverified'
    else:
        assert flow._node_scope(story, 'tester')[1:] == (expected == 'active',None)


def test_empty_finish_only_identifies_an_active_node_with_matching_id(story):
    node = story['workflow_infos']['workflow_nodes'][0]
    node['actual_finish_time'] = ''
    story['current_nodes'] = []
    assert flow._node_snapshot(story, flow.DESIGN_NODE, 'tester')['status'] == 'waiting'
    story['workflow_infos']['workflow_nodes'].append(dict(node,name='另一个节点'))
    assert flow._node_snapshot(story,flow.DESIGN_NODE,'tester')['status'] == 'unverified'
    assert flow._node_scope(story,'tester')[2] == 'design_node_unverified'
