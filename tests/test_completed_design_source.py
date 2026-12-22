"""Offline replay of the exact sources used for a closed design. No new sources or submissions."""
from copy import deepcopy

import pytest

from task_server.services import (
    feishu_development_design as generation, feishu_wiki_acceptance as wiki, requirement_design,
    requirement_intake, requirement_version_case_design as flow, workbench_design_materials as materials,
)
from task_server.services.completed_design_source import check_source


def field(name, value):
    return dict(field_key=name, field_value=value)


def page(node, title, y, header=False):
    return dict(type='FRAME', id=node, name='标题' if header else title,
                children=[dict(type='TEXT', characters=title)] if header else [],
                absoluteBoundingBox=dict(x=0, y=y, width=2200 if header else 375, height=100 if header else 812))


@pytest.fixture
def board(monkeypatch):
    cfg = dict(project_key='project', app_id='app', figma_field='design', figma_files=['Mobile'])
    item = dict(id=111, name='客户端侧：EPONE设备异常分级展示', fields=[
        field('planning_version', [52, 53]), field('design', materials._url('Mobile', '1:1')),
        field('wiki', 'https://tenant.feishu.cn/wiki/Approved')])
    policy = dict(agiletc=dict(create_for_version='52', version_label='V2.0.8'))
    canvas = dict(type='CANVAS', id='1:1', name='V2.0.8 总览', children=[
        page('2:1', '其他功能', -1800, True), page('2:2', '无关页面', -1600),
        page('3:1', '异常问题分级展示+机器装扮', 0, True), page('3:3', '模型列表', 400),
        page('3:2', '设备异常', 200), page('4:1', '圣诞活动', 1600, True), page('4:2', '首页', 1800),
        page('5:1', '另一个需求', 3000, True)])
    data = dict(version='f1', document=dict(type='DOCUMENT', children=[canvas]))

    def fetch(path, query):
        assert path == '/files/Mobile'
        return deepcopy(data)

    monkeypatch.setattr(materials.knowledge_service, 'figma_api_json', fetch)
    return cfg, item, ['需求正文'], policy, canvas, data


def signed(snapshot):
    snapshot['id'] = requirement_design._source_id({k: v for k, v in snapshot.items() if k != 'id'})
    return snapshot


@pytest.fixture
def setup_source(monkeypatch, board):
    cfg, item, clauses, policy, _, data = board
    cfg.update(user_id='owner', mode='development_design')
    item['fields'].append(field('description', '限移动端'))
    clauses.append('【PRD 文档表格】达到告警级别时显示通知')
    images = [wiki.DocumentImage('PRD 内嵌图片 1 · 告警', b'levels')]
    monkeypatch.setattr(wiki, 'read_wiki_material', lambda link: wiki.DocumentMaterial(clauses, tuple(images)))
    monkeypatch.setattr(materials.feishu_project_client, 'project_post', lambda *a, **k: pytest.fail('remote'))
    exports = []

    def export(scope, link):
        key, node = generation.prototype_reference(scope, link)
        exports.append(node)
        return dict(file_key=key, node_id=node, version=data['version']), node.encode()

    monkeypatch.setattr(generation, '_prototype', export)
    monkeypatch.setattr(requirement_design, '_store', lambda owner, meta, blobs, **kw: signed(meta))
    monkeypatch.setattr(requirement_design, '_db', lambda: pytest.fail('unexpected DB access'))

    def prepare(shared=True, notes=True, refreshed=False):
        if not shared:
            item['name'] = '圣诞活动方案'
        revision = materials.approval_revision(item, clauses, cfg, policy, images=images)
        prior = dict(selection=dict(version_case_design=True, planning_version_id='52'),
                     prd_image_count=len(images), prd_review_revision=revision, confirmed_prd_revision=revision,
                     design_only_recovery=True, design_pin=['111', '52', 'node', ['52', '53']])
        effective = dict(policy)
        if notes:
            prior['confirmed_criteria'] = dict(story='111', version='52', revision=revision,
                                               notes=['只在客户端核实提示', '其他入口可见性待确认'])
            effective.update(design_clarifications=prior['confirmed_criteria'])
        prior['design_fields_revision'] = flow._design_fields_revision(cfg, effective, item)
        if shared:
            choices = materials.discover_figma(cfg, item, clauses, policy, accept_linked_group=True,
                                               include_prd_links=True).candidates
            prior['figma_section_selection'] = dict(revision=choices[0]['revision'], frames=['3:2'])
            selected = materials.selected_section(cfg, item, clauses, policy, prior['figma_section_selection'])
        else:
            selected = materials.discover_figma(cfg, item, clauses, policy, accept_linked_group=True,
                                                include_prd_links=True)
        prior.update(figma_frame_count=len(selected.links), figma_origin=selected.origin, figma_unavailable=[])
        source_cfg = dict(materials.generation_scope(cfg, selected), acceptance_field='wiki', prd_images=images)
        if notes and not refreshed:
            source_cfg.update(design_clarifications=prior['confirmed_criteria']['notes'])
        event = requirement_intake._event(flow._item(source_cfg, item, '111', document_clauses=clauses)[0])
        frozen = generation.store_source(source_cfg, event, selected.links, refreshed=refreshed)
        if refreshed:
            prior['material_refresh'] = dict(status='draft_ready', design=dict(source_id=frozen['id']),
                                             prd_revision=revision)
        monkeypatch.setattr(requirement_design, '_store', lambda *a, **k: pytest.fail('unexpected store'))
        exports.clear()
        return cfg, policy, item, prior, frozen, '111', '52'

    return prepare, images, exports


@pytest.mark.parametrize('shared,notes', [(True, True), (True, False), (False, True), (False, False)])
def test_original_workbench_source_after_manual_completion(setup_source, shared, notes):
    prepare, _, exports = setup_source
    args = prepare(shared, notes)
    before = deepcopy(args)
    assert 'design' not in args[3] and 'material_revision' not in args[3]
    assert check_source(*args) is None
    assert before == args and not exports


@pytest.mark.parametrize('change', [
    'app', 'project', 'story', 'version', 'other_version', 'title', 'description', 'name_field_digest',
    'wrong_revision', 'prd_field', 'table', 'image_caption', 'image', 'image_removed', 'prd_review_revision',
    'material_revision', 'note_story', 'note_version', 'note_revision', 'note_text', 'note_removed',
    'wrong_scope', 'ref', 'frame', 'clause', 'sha', 'note_ref', 'remove_confirmation', 'file_hash',
    'extra_prd_image', 'missing_prd_image', 'missing_frame', 'frame_count', 'substitution',
    'section_lost', 'wrong_member', 'hidden_member', 'version_link', 'invalid_signature', 'no_source_identity',
])
def test_reject_stale_or_partial_design(setup_source, board, change):
    prepare, images, _ = setup_source
    cfg, policy, item, prior, frozen, story, version = prepare()
    canvas = board[4]
    if change == 'app': cfg['app_id'] = 'other'
    if change == 'project': cfg['project_key'] = 'other'
    if change == 'story': story = '112'
    if change == 'version': version = '53'
    if change == 'other_version': item['fields'][0]['field_value'] = [52]
    if change == 'title': item['name'] += ' 改'
    if change == 'description': item['fields'][-1]['field_value'] += ' 改'
    if change == 'name_field_digest': prior.pop('design_fields_revision')
    if change == 'wrong_revision': prior['confirmed_prd_revision'] = 'f' * 64
    if change == 'prd_field': item['fields'][2]['field_value'] += 'Other'
    if change == 'table': board[2][-1] += ' 改'
    if change == 'image_caption': images[0] = wiki.DocumentImage('其他截图', b'levels')
    if change == 'image': images[0] = wiki.DocumentImage(images[0].caption, b'changed')
    if change == 'image_removed': images.clear()
    if change == 'prd_review_revision': prior['prd_review_revision'] = 'e' * 64
    if change == 'material_revision': prior['material_revision'] = 'a' * 64
    if change == 'note_story': prior['confirmed_criteria']['story'] = '112'
    if change == 'note_version': prior['confirmed_criteria']['version'] = '53'
    if change == 'note_revision': prior['confirmed_criteria']['revision'] = 'd' * 64
    if change == 'note_text': prior['confirmed_criteria']['notes'][1] = '显示入口'
    if change == 'note_removed': prior.pop('confirmed_criteria')
    if change == 'wrong_scope': frozen['material_scope'] = 'description_only'
    if change == 'ref': frozen['requirement_ref']['source'] = 'feishu-project:other'
    if change == 'frame': frozen['figma_refs'][0]['node_id'] = '3:3'
    if change == 'clause': frozen['clauses'][0]['text'] += ' 改'
    if change == 'sha': frozen['prototypes'][-1]['sha256'] = '0' * 64
    if change == 'note_ref': frozen['confirmed_source_ids'].reverse()
    if change == 'remove_confirmation': frozen['clauses'].pop()
    if change == 'file_hash': frozen['prd_file_sha256'] = 'b' * 64
    if change == 'extra_prd_image': frozen['prototypes'].append(frozen['prototypes'][-1])
    if change == 'missing_prd_image': frozen['prototypes'].pop()
    if change == 'missing_frame': frozen['figma_refs'].clear()
    if change == 'frame_count': prior['figma_frame_count'] = 0
    if change == 'substitution': prior['figma_section_selection']['frames'] = ['3:3']
    if change == 'section_lost': prior.pop('figma_section_selection')
    if change == 'wrong_member': canvas['children'][4]['absoluteBoundingBox']['y'] = 1700
    if change == 'hidden_member': canvas['children'][4]['visible'] = False
    if change == 'version_link': canvas['name'] = 'V2.0.7 总览'
    if change == 'invalid_signature': prior['figma_section_selection']['revision'] = 'c' * 64
    signed(frozen)
    if change == 'no_source_identity': frozen.pop('id')
    with pytest.raises(ValueError, match='^(design_inputs_changed|figma_frame_unavailable)$'):
        check_source(cfg, policy, item, prior, frozen, story, version)


def test_focus_is_not_approved_criteria(setup_source):
    args = setup_source[0](shared=False, refreshed=True)
    frozen = args[4]
    frozen['pilot_focus'] = '；'.join(args[3]['confirmed_criteria']['notes'])
    with pytest.raises(ValueError, match='^design_inputs_changed$'):
        check_source(*args[:4], signed(frozen), *args[5:])


@pytest.mark.parametrize('change', ['unrelated', 'heading', 'member_name', 'new_member', 'layout', 'image',
                                    'file_missing', 'visibility', 'missing_version', 'transient'])
def test_recheck_shared_canvas_and_exact_export_when_file_changes(setup_source, board, monkeypatch, change):
    prepare, _, exports = setup_source
    args = prepare()
    canvas, data = board[4:6]
    data['version'] = 'f2'
    canvas['children'].append(page('9:2', '其他需求页面', 3400))
    if change == 'heading': canvas['children'][2]['children'][0]['characters'] += '+其他功能'
    if change == 'member_name': canvas['children'][3]['name'] = '新列表'
    if change == 'new_member': canvas['children'].append(page('3:9', '范围变化', 350))
    if change == 'layout': canvas['children'][4]['absoluteBoundingBox']['x'] = 12
    if change == 'file_missing': data['document'] = {}
    if change == 'visibility': canvas['children'][4]['visible'] = False
    if change == 'missing_version': data.pop('version')
    if change in ('image', 'transient'):
        def export(*_):
            return dict(file_key='Mobile', node_id='3:2', version='f3' if change == 'transient' else 'f2'), b'new'
        monkeypatch.setattr(generation, '_prototype', export)
    if change == 'unrelated':
        assert check_source(*args) is None and exports == ['3:2']
        return
    with pytest.raises(ValueError, match='^(design_inputs_changed|figma_frame_unavailable)$'):
        check_source(*args)


@pytest.mark.parametrize('changed', ['none', 'source', 'revision', 'state'])
def test_matching_refresh_requires_current_receipt(setup_source, changed):
    args = setup_source[0](shared=False, notes=False, refreshed=True)
    refresh = args[3]['material_refresh']
    if changed == 'none':
        assert check_source(*args) is None
        return
    if changed == 'source':
        refresh['design']['source_id'] = 'a' * 64
    if changed == 'revision':
        refresh['prd_revision'] = 'a' * 64
    if changed == 'state':
        refresh['status'] = 'queued'
    with pytest.raises(ValueError, match='^design_inputs_changed$'):
        check_source(*args)


@pytest.mark.parametrize('error', [OSError('secret'), ValueError('secret'), RuntimeError('secret')])
def test_fetch_exception_does_not_leak_materials(setup_source, monkeypatch, error):
    args = setup_source[0]()
    def fail(*a, **k):
        raise error
    monkeypatch.setattr(wiki, 'read_wiki_material', fail)
    with pytest.raises(ValueError, match='^design_inputs_changed$'):
        check_source(*args)


@pytest.mark.parametrize('change', ['new_render', 'title', 'image', 'notes', 'owner', 'active', 'association', 'layout', 'ordinary', 'space', 'trimmed_item'])
def test_refresh_completed_recovery_without_advancing(monkeypatch, setup_source, board, change):
    import json
    import sqlite3
    from task_server.services import requirement_command_jobs as jobs

    if change == 'space':
        board[1]['name'] = '机器装扮模块 '
    cfg, policy, item, prior, frozen, story, version = setup_source[0](shared=change != 'ordinary')
    item['workflow_infos'] = dict(workflow_nodes=[dict(id='node', name='测试用例设计',
                                                     owners=['user'], actual_finish_time=123456)])
    item['current_nodes'] = []
    prior.update(status='design_inputs_changed', title=item['name'],
                 material_refresh=dict(id='ticket', status='queued', repair_draft=True))
    db = sqlite3.connect(':memory:')
    db.row_factory = sqlite3.Row
    db.execute('CREATE TABLE sources(owner,id,meta,created)')
    db.execute('INSERT INTO sources VALUES(?,?,?,1)', ('owner', frozen['id'], json.dumps(
        {key: value for key, value in frozen.items() if key != 'id'})))
    monkeypatch.setattr(requirement_design, '_db', lambda: db)
    monkeypatch.setattr(flow.project, 'project_headers', lambda: {'X-USER-KEY': 'user'})
    monkeypatch.setattr(jobs, '_story', lambda *a: item)
    new = []
    monkeypatch.setattr(requirement_design, '_store', lambda owner, meta, blobs, **kw: new.append(signed(meta)) or meta['id'])
    monkeypatch.setattr(generation, '_prototype', lambda scope, link: (
        dict(zip(['file_key', 'node_id', 'version'], (*generation.prototype_reference(scope, link), 'f2'))), b'new'))
    monkeypatch.setattr(requirement_design, 'start', lambda *a, **k: dict(id='fresh',status='completed'))
    monkeypatch.setattr(requirement_design, 'completed_design', lambda *a: (new[0],dict(result=dict(cases=[1]))))
    monkeypatch.setattr(flow.requirement_coverage, 'review_gaps', lambda *a: [])
    cfg['username'] = 'qa'
    board[5]['version'] = 'f2'
    if change == 'space': prior['title'] = prior['title'].strip()
    if change == 'trimmed_item': item['name'] += ' '
    if change == 'title': item['name'] += '改'
    if change == 'image': setup_source[1].clear()
    if change == 'notes': prior['confirmed_criteria']['revision'] = 'c' * 64
    if change == 'owner': item['workflow_infos']['workflow_nodes'][0]['owners'] = ['another']
    if change == 'active': item['current_nodes'] = [dict(id='node', owners=['user'])]
    if change == 'association': item['fields'][0]['field_value'] = [52]
    if change == 'layout': board[4]['children'][4]['name'] += '改'
    row = dict(story=story, owner='owner', result=json.dumps(prior))
    fresh = flow.refresh_materials(row, cfg, policy, 'ticket')
    if change not in ('new_render', 'ordinary', 'space'):
        assert fresh['status'] == 'blocked' and not new
        return
    assert fresh['status'] == 'draft_ready', fresh
    assert new[0]['confirmed_source_ids'] == frozen['confirmed_source_ids']
    assert new[0]['clauses'] == frozen['clauses'] and new[0]['id'] != frozen['id']
    assert new[0]['figma_refs'] == [dict(r, version='f2') for r in frozen['figma_refs']]
    prior['material_refresh'].update(fresh)
    check_source(cfg, policy, item, prior, new[0], story, version)
    with pytest.raises(ValueError, match='design_inputs_changed'):
        check_source(cfg, policy, item, prior, frozen, story, version)
