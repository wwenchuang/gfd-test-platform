"""A version link is not consent to use every board on a shared Figma canvas."""
from copy import deepcopy
import re

import pytest

from task_server.services import workbench_design_materials as materials
from test_workbench_design_materials import config, field, story
from test_workbench_shared_canvas import page


SHARED = '异常问题分级展示+机器装扮'
ABNORMAL = '客户端侧：EPONE设备异常分级展示'
DRESS = '机器装扮模块 '
FESTIVAL = '圣诞活动方案'


@pytest.fixture
def board(config, monkeypatch):
    url = 'https://www.figma.com/design/Mobile/Qa?node-id=1-1'
    item = story(field('design', url), field('wiki', 'https://tenant.feishu.cn/wiki/Approved'))
    item.update(name=ABNORMAL, id=111)
    item['fields'][0]['field_value'] = [52, 53]
    policy = {'agiletc': {'create_for_version': '52', 'version_label': 'V2.0.8'}}
    canvas = dict(type='CANVAS', id='1:1', name='V2.0.8 总览', children=[
        page('2:1', '前一个功能', -1800, True), page('2:2', '无关页面', -1600),
        page('3:1', SHARED, 0, True), page('3:3', '模型列表', 400),
        page('3:2', '设备异常', 200), page('4:1', '圣诞活动', 1600, True),
        page('4:2', '首页', 1800), page('5:1', '其他需求', 3000, True),
        page('5:2', '无关详情', 3200)])
    data = dict(version='f1', document=dict(type='DOCUMENT', children=[canvas]))
    calls = []

    def fetch(path, query):
        calls.append((path, query))
        assert path == '/files/Mobile'
        return deepcopy(data)
    monkeypatch.setattr(materials.knowledge_service, 'figma_api_json', fetch)
    return config, item, ['需求正文'], policy, canvas, data, calls


def discover(board):
    return materials.discover_figma(*board[:4], accept_linked_group=True, include_prd_links=True)


def ids(found):
    return [materials._reference(link)[1] for link in found.links]


def candidate(board):
    result = discover(board)
    assert not result.links and result.reason == 'figma_search_ambiguous'
    assert len(result.candidates) == 1
    return result.candidates[0]


def test_independent_official_banner_auto_selects_only_its_own_frames(board):
    board[1]['name'] = FESTIVAL
    result = discover(board)
    assert ids(result) == ['4:2'] and result.origin == 'feishu'
    assert not result.candidates
    assert board[6] == [('/files/Mobile', {'ids': '1:1'})]


@pytest.mark.parametrize('name', [DRESS, ABNORMAL, '【APP/Pad】EPONE设备异常分级展示'])
def test_combined_heading_offers_a_verifiable_choice_never_a_default(board, name):
    cfg, item, prd, policy = board[:4]
    item['name'] = name
    choice = candidate(board)
    assert choice['heading'] == SHARED and choice['canvas'] == '1:1'
    assert choice['file_key'] == 'Mobile' and choice['release'] == '2.0.8'
    assert re.fullmatch('[a-f0-9]{64}', choice['revision'])
    assert choice['members'] == ['3:2', '3:3']
    assert [(row['id'], row['name']) for row in choice['frames']] == [('3:2', '设备异常'), ('3:3', '模型列表')]
    assert all(materials._reference(row['url']) == ('Mobile', row['id']) for row in choice['frames'])
    message = materials.confirmation(item, prd, discover(board), cfg, policy)
    assert message['status'] == 'awaiting_design_confirmation'
    assert message['figma_candidates'] == [choice]
    selection = {'revision': choice['revision'], 'frames': ['3:2']}
    assert ids(materials.selected_section(cfg, item, prd, policy, selection)) == ['3:2']


def test_generic_title_matching_does_not_require_product_vocabulary(board):
    board[1]['name'] = '客户端侧：账户注销模块'
    board[4]['children'][2]['children'][0]['characters'] = '账户注销 ＋ 数据迁移'
    assert candidate(board)['heading'] == '账户注销 ＋ 数据迁移'
    board[4]['children'][2]['children'][0]['characters'] = '账户注销'
    assert ids(discover(board)) == ['3:2', '3:3']


@pytest.mark.parametrize('change', [
    'story', 'title', 'project', 'app', 'version', 'version_set', 'prd', 'file_version',
    'canvas', 'heading', 'member', 'rename', 'hidden', 'new_frame', 'unlisted', 'ambiguous',
    'other_prd_frame', 'wrong_target', 'no_scope', 'other_file',
])
def test_selection_is_invalidated_when_scope_moves(board, change):
    cfg, item, prd, policy, canvas, data, _ = board
    selection = dict(revision=candidate(board)['revision'], frames=['3:2'])
    if change == 'story': item['id'] += 1
    if change == 'title': item['name'] = DRESS
    if change == 'project': cfg['project_key'] = 'other'
    if change == 'app': cfg['app_id'] = 'other'
    if change == 'version': canvas['name'] = 'V2.0.7'
    if change == 'version_set': item['fields'][0]['field_value'] = [52]
    if change == 'prd': prd.append('新增条件')
    if change == 'file_version': data['version'] = 'f2'
    if change == 'canvas': canvas['id'] = '3:1'
    if change == 'heading': canvas['children'][2]['children'][0]['characters'] = SHARED + '+其他模块'
    if change == 'member': canvas['children'][4]['absoluteBoundingBox']['y'] = 1700
    if change == 'rename': canvas['children'][3]['name'] = '其他页面'
    if change == 'hidden': canvas['children'][4]['visible'] = False
    if change == 'new_frame': canvas['children'].append(page('3:5', '新页面', 500))
    if change == 'unlisted': cfg['figma_files'] = ['Tablet']
    if change == 'ambiguous': canvas['children'].append(page('6:1', SHARED, 4500, True))
    if change == 'other_prd_frame': prd.append(materials._url('Mobile', '3:3'))
    if change == 'wrong_target': policy['agiletc']['create_for_version'] = '54'
    if change == 'no_scope': cfg['figma_files'] = []
    if change == 'other_file': item['fields'][1]['field_value'] = materials._url('Unapproved', '1:1')
    result = materials.selected_section(cfg, item, prd, policy, selection)
    assert not result.links and result.reason == 'figma_binding_changed'


@pytest.mark.parametrize('frames', [[], ['2:2'], ['3:1'], ['1:1'], ['4:2'], ['3:3','3:3'], ['3:3', []],
                                     '3:3', [None], [123], ['3:3?'], ['3:3\n'], ['https://other']])
def test_arbitrary_submitted_frames_are_rejected(board, frames):
    selection = dict(revision=candidate(board)['revision'], frames=frames)
    assert not materials.selected_section(*board[:4], selection).links


@pytest.mark.parametrize('extra', [None, {}, {'revision': 'foo', 'frames': ['3:2']}])
def test_client_cannot_supply_a_policy_or_replace_members(board, extra):
    args = dict(revision=candidate(board)['revision'], frames=['3:2'])
    for payload in [extra, dict(args, heading='other'), dict(args, members=['3:2']), dict(args, file_key='other')]:
        result = materials.selected_section(*board[:4], payload)
        assert not result.links and result.reason == 'figma_binding_changed'


@pytest.mark.parametrize('change', ['same_name', 'two_sections', 'version_unverified', 'mixed_version',
                                    'official_and_other', 'prds_only', 'wrong_prefix', 'short', 'extra_fields'])
def test_uncertain_matches_never_fall_back_to_whole_canvas(board, change):
    cfg, item, prd, policy, canvas, _, _ = board
    canvas['name'] = 'V2.0.8 ' + item['name']
    if change == 'same_name':
        canvas['children'].append(page('6:1', SHARED, 4500, True))
    if change == 'two_sections':
        canvas['children'].append(page('6:1', '异常分级展示＋其他功能', 4600, True))
    if change == 'version_unverified': policy.clear()
    if change == 'mixed_version': canvas['name'] = 'V2.0.8 / V2.0.7'
    if change == 'official_and_other': prd.append(materials._url('Mobile', '5:2'))
    if change == 'prds_only': prd.insert(0, '圣诞活动方案')
    if change == 'wrong_prefix': item['name'] = '其他设备参数展示'
    if change == 'short': item['name'] = '装扮'
    if change == 'extra_fields':
        item['fields'][1]['field_value'] = [materials._url('Mobile','1:1'), materials._url('Mobile','4:2')]
    result = discover(board)
    assert not result.links and not result.candidates


@pytest.mark.parametrize('change', ['hidden_banner', 'hidden_caption', 'renamed_to_empty'])
def test_invisible_section_is_a_boundary_not_another_storys_content(board, change):
    board[1]['name'] = FESTIVAL
    next_banner = board[4]['children'][7]
    if change == 'hidden_banner':
        next_banner['visible'] = False
    elif change == 'hidden_caption':
        next_banner['children'][0]['visible'] = False
    else:
        next_banner['children'][0]['characters'] = ''
    assert ids(discover(board)) == ['4:2']


def test_approved_selection_is_returned_in_canvas_order(board):
    selection = dict(revision=candidate(board)['revision'], frames=['3:3', '3:2'])
    assert ids(materials.selected_section(*board[:4], selection)) == ['3:2', '3:3']


def test_disconnected_version_binding_never_falls_back_to_search(board):
    board[1]['name'] = FESTIVAL
    board[1]['fields'][0]['field_value'] = [52, 53]
    board[3].clear()
    board[3]['figma_search_version'] = 'V2.0.8'
    result = discover(board)
    assert not result.links and not result.candidates
