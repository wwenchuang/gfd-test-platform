"""Offline reader and storage contracts for opted-in Feishu material."""
import hashlib
import io
from copy import deepcopy

import pytest
from PIL import Image

from task_server.services import feishu_development_design as generation
from task_server.services import feishu_wiki_acceptance as wiki
from task_server.services import requirement_design as design
from task_server.services import requirement_design_model as model
from task_server.services import requirement_intake as intake
from task_server.services import workbench_design_materials as materials


def png(seed):
    out = io.BytesIO()
    Image.new('RGB', (10, 10), (seed, 55, 80)).save(out, format='PNG')
    return out.getvalue()


def document(monkeypatch, count, tables=0, sheets=0):
    nodes = [dict(block_id=f'i{i}', block_type=27, image=dict(token=f'Image{i}')) for i in range(count)]
    nodes.extend(dict(block_id=f's{i}', block_type=30) for i in range(sheets))
    root = dict(block_id='root', block_type=1, children=[n['block_id'] for n in nodes])
    for index in range(tables):
        table = f'table{index}'
        root['children'].append(table)
        keys = [table + 'a', table + 'b']
        nodes.append(dict(block_id=table, block_type=31, table=dict(property=dict(column_size=2)), children=keys))
        for key in keys:
            nodes.append(dict(block_id=key, block_type=32, children=[key + 'text']))
            nodes.append(dict(block_id=key + 'text', block_type=2, text=dict(elements=[dict(text_run=dict(content=key))])))
    calls = []

    def get(path):
        if path.endswith('raw_content'):
            return dict(data=dict(content='完整正文'))
        all_blocks = [root, *nodes]
        start = int(path.split('page_token=')[1]) if 'page_token=' in path else 0
        end = start + wiki.MAX_BLOCK_PAGE_SIZE
        return dict(data=dict(items=all_blocks[start:end], has_more=end < len(all_blocks), page_token=str(end)))

    def media(token):
        calls.append(token)
        return png(int(token[5:]))

    monkeypatch.setattr(wiki, '_document', lambda link: ('Doc', get, media))
    return calls


def event():
    return intake._event(dict(source='feishu-project:project', app_id='app', requirement_id='123', revision='rev',
                              title='材料', event_id='event', acceptance_criteria=['完整正文']))


@pytest.fixture
def store(tmp_path, monkeypatch):
    # Isolate storage and Figma. Exercise the real model input limits.
    monkeypatch.setattr(design, '_root', lambda: tmp_path)
    monkeypatch.setattr(generation, '_prototype', lambda cfg, link: (
        dict(file_key='F', node_id=link, version='A'), png(77)))

    def write(images, frames=0, data=None, refreshed=False):
        cfg = dict(user_id='owner', app_id='app', project_key='project', prd_images=images)
        if frames:
            cfg['figma_field'] = 'figma'
        return generation.store_source(cfg, data or event(), [f'1:{n}' for n in range(frames)], refreshed=refreshed)
    return write


def test_large_prd_keeps_all_images_and_seven_tables(monkeypatch, store):
    calls = document(monkeypatch, 34, tables=7)
    material = wiki.read_wiki_material('approved', large_prd=True)
    assert len(material.images) == 34 and calls == [f'Image{i}' for i in range(34)]
    assert all(f'table{i}a ｜ table{i}b' in '\n'.join(material.clauses) for i in range(7))
    assert [im.png for im in material.images] == [png(i) for i in range(34)]
    source = dict(event(), acceptance_criteria=material.clauses)
    sid = store(material.images, 12, source)
    assert store(material.images, 12, source) == sid
    with design._db() as db:
        _, stored = design._source(db, 'owner', sid)
        blobs = dict(db.execute('SELECT id,image FROM images WHERE owner=? AND source=?', ('owner', sid)))
        assert len(blobs) == 46 and len(stored['figma_refs']) == 12
        assert [c['text'] for c in stored['clauses']] == material.clauses
        for index, entry in enumerate(stored['prototypes'], 1):
            assert entry['id'] == f'V{index}' and entry['file'] == f'prototype-{index}.png'
            assert blobs[entry['id']] == (png(77) if index <= 12 else png(index - 13))
            assert entry['sha256'] == hashlib.sha256(blobs[entry['id']]).hexdigest()


@pytest.mark.parametrize('kw', [{}, {'large_prd': False}, {'large_prd': 'yes'}, {'large_prd': 1}])
def test_partial_truth_or_default_does_not_expand_access(monkeypatch, kw):
    document(monkeypatch, 13)
    with pytest.raises(ValueError, match='prd_document_size_limit'):
        wiki.read_wiki_material('approved', **kw)


def test_opt_in_does_not_change_existing_material_fingerprint(monkeypatch, store):
    document(monkeypatch, 12)
    old = wiki.read_wiki_material('approved')
    new = wiki.read_wiki_material('approved', large_prd=True)
    assert old == new and store(old.images) == store(new.images)


def test_sheet_limit_is_not_the_image_limit(monkeypatch):
    assert wiki.MAX_EMBEDDED == 12
    document(monkeypatch, 0, sheets=13)
    with pytest.raises(ValueError, match='prd_document_size_limit'):
        wiki.read_wiki_material('approved', large_prd=True)


def test_large_image_limits_and_no_fallback_to_truncated_data(monkeypatch, store):
    assert wiki.MAX_PRD_IMAGES == 120 and model.MAX_SOURCE_PROTOTYPES == 168
    calls = document(monkeypatch, 121)
    with pytest.raises(ValueError, match='prd_document_size_limit'):
        wiki.read_wiki_material('approved', large_prd=True)
    assert not calls
    document(monkeypatch, 91, tables=1)
    full = wiki.read_wiki_material('approved', large_prd=True)
    assert len(full.images) == 91 and store(full.images, 12)
    document(monkeypatch, 120)
    images = wiki.read_wiki_material('approved', large_prd=True).images
    assert store(images, 12, refreshed=True)
    with pytest.raises(ValueError, match='figma_frame_count_invalid'):
        store(images, 13)
    with pytest.raises(ValueError, match='prd_document_size_limit'):
        store(images + images[:1])


def test_aggregate_limit_is_checked_at_read_and_including_figma(monkeypatch, store):
    assert wiki.MAX_PRD_IMAGE_BYTES == 48 * 1024 * 1024
    document(monkeypatch, 14)
    monkeypatch.setattr(wiki, 'MAX_PRD_IMAGE_BYTES', sum(len(png(i)) for i in range(13)))
    with pytest.raises(ValueError, match='prd_document_size_limit'):
        wiki.read_wiki_material('approved', large_prd=True)
    document(monkeypatch, 13)
    images = wiki.read_wiki_material('approved', large_prd=True).images
    with pytest.raises(ValueError, match='prd_document_size_limit'):
        store(images, 1)
    with design._db() as db:
        assert db.execute('SELECT count(*) FROM images').fetchone()[0] == 0
        assert db.execute('SELECT count(*) FROM sources').fetchone()[0] == 0


@pytest.mark.parametrize('reason', ['untrusted', 'invalid_story', 'wrong_project', 'wrong_app', 'old_model', 'large_image'])
def test_untrusted_or_incompatible_snapshot_is_not_persisted(monkeypatch, store, reason):
    images = [wiki.DocumentImage('引用图', png(2)) for _ in range(13)]
    e = event()
    if reason == 'untrusted':
        e['source'] = 'manual'
    if reason == 'wrong_project':
        e['source'] = 'feishu-project:another'
    if reason == 'wrong_app':
        e['app_id'] = 'another'
    if reason == 'invalid_story':
        e['requirement_id'] = 'invalid'
    if reason == 'old_model':
        monkeypatch.delattr(model, 'MAX_SOURCE_PROTOTYPES')
    if reason == 'large_image':
        images[-1] = wiki.DocumentImage('超限', b'A' * (design.MAX_IMAGE + 1))
    with pytest.raises(ValueError, match='prd_document_'):
        store(images, data=e)
    with design._db() as db:
        assert db.execute('SELECT count(*) FROM sources').fetchone()[0] == 0


@pytest.mark.parametrize('change', ['missing_image', 'extra_image', 'changed_digest', 'swapped_id', 'wrong_file'])
def test_bad_manifest_cannot_overwrite_or_split_an_existing_snapshot(monkeypatch, store, change):
    images = [wiki.DocumentImage(f'图{i}', png(i)) for i in range(13)]
    sid = store(images)
    with design._db() as db:
        _, saved = design._source(db, 'owner', sid)
        saved.pop('id')
        blobs = dict(db.execute('SELECT id,image FROM images WHERE owner=? AND source=?', ('owner', sid)))
    altered = deepcopy(saved)
    if change == 'missing_image':
        blobs.pop('V13')
    if change == 'extra_image':
        blobs['V14'] = blobs['V13']
    if change == 'changed_digest':
        blobs['V12'] = png(18)
    if change == 'swapped_id':
        altered['prototypes'][-1]['id'] = 'V1'
    if change == 'wrong_file':
        altered['prototypes'][-1]['file'] = '../outside.png'
    with pytest.raises(ValueError, match='prd_document_'):
        design._store('owner', altered, blobs)
    with design._db() as db:
        assert db.execute('SELECT count(*) FROM sources').fetchone()[0] == 1
        assert db.execute("SELECT image FROM images WHERE id='V12'").fetchone()[0] == png(11)


@pytest.mark.parametrize('count', [12, 13])
def test_only_expanded_table_captions_bind_real_row_and_column(monkeypatch, count):
    blocks = [dict(block_id=f'i{i}', block_type=27, image=dict(token=f'A{i}')) for i in range(count)]
    table = dict(block_id='t', block_type=31, children=['a','b','c','d'], table=dict(property=dict(column_size=2)))
    root = dict(block_id='root', block_type=1, children=['h','t'] + [f'i{i}' for i in range(1, count)])
    header = dict(block_id='h', block_type=3, heading1=dict(elements=[dict(text_run=dict(content='页面'))]))
    blocks.extend([root, table, header])
    for name in table['children']:
        blocks.append(dict(block_id=name, block_type=32, children=['p'] if name == 'd' else []))
    blocks.append(dict(block_id='p', block_type=2, children=['i0']))

    def get(path):
        if path.endswith('raw_content'):
            return dict(data=dict(content='页面'))
        return dict(data=dict(items=blocks))
    monkeypatch.setattr(wiki, '_document', lambda link: ('Doc', get, lambda token: png(1)))
    material = wiki.read_wiki_material('approved', large_prd=True)
    caption = 'PRD 内嵌图片 1 · 页面'
    if count == 13:
        caption += ' · 文档表格第 2 行第 2 列'
    assert material.images[0].caption == caption
    assert material.images[1].caption == 'PRD 内嵌图片 2 · 页面'


def test_bounded_source_error_codes_and_pointer_markers():
    from task_server.services import requirement_coverage as coverage
    lines = ['【app+pad】设备装饰', '版本管理', '版本', '日期', '修改人', '修改内容',
             'V1.0', '2026.11.24', '@张三', '初版', '原型体验', *(['image.png'] * 84), '确认业务结果']
    clauses = [dict(id=f'P{i}', text=t) for i, t in enumerate(wiki._clauses('\n'.join(lines)), 1)]
    images = [dict(id=f'V{i+49}', kind='prd_image', sha256=f'{i+1:064x}',
                   caption=f'PRD 内嵌图片 {i+1} · 原型体验') for i in range(84)]
    assert len(coverage._archived_picture_lines(clauses, 84, images)) == 84
    assert generation.design_failure_code('prd_inventory_missing_v60') == 'prd_inventory_missing_v60'
    assert generation.design_failure_code('prd_inventory_missing_v96') == 'prd_inventory_missing_v96'
    assert generation.design_failure_code('prd_inventory_missing_v132') == 'prd_inventory_missing_v132'
    assert generation.design_failure_code('prd_inventory_missing_v168') == 'prd_inventory_missing_v168'
    assert not generation.design_failure_code('prd_inventory_missing_v169')
    shifted = [dict(entry, id=f'V{i+50}') for i, entry in enumerate(images)]
    assert not coverage._archived_picture_lines(clauses, 84, shifted)
    images[-1]['id'] = 'V131'
    assert not coverage._archived_picture_lines(clauses, 84, images)


@pytest.fixture
def registered_story(monkeypatch):
    monkeypatch.setenv('MIDSCENE_FEISHU_DOCS_HOST', 'example.feishu.cn')
    monkeypatch.setenv('MIDSCENE_FEISHU_DOCS_IDENTITY', 'user')
    monkeypatch.setenv('MIDSCENE_FEISHU_DOCS_USER_DOCUMENTS', 'docx/Approved')
    cfg = dict(project_key='project', work_item_type_key='story', mode='development_design',
               app_id='app', user_id='owner', acceptance_field='wiki')
    item = dict(project_key='project', work_item_type_key='story', id=123, fields=[
        dict(field_key='wiki', field_value='https://example.feishu.cn/docx/Approved')])
    # Mock only the remote responses. Exercise the real tenant and document checks.
    original = wiki._document
    calls = document(monkeypatch, 74, tables=10)
    _, get, media = wiki._document('fixture')
    monkeypatch.setattr(wiki, '_document', original)
    monkeypatch.setattr(wiki, '_personal_get', get)
    monkeypatch.setattr(wiki, '_personal_image', media)
    return cfg, item, calls


def test_registered_story_auto_reads_whole_material_and_freezes_in_order(registered_story, store, tmp_path):
    cfg, item, calls = registered_story
    material = materials.document_material(cfg, item, {})
    assert calls == [f'Image{i}' for i in range(74)]
    assert all(f'table{i}a ｜ table{i}b' in '\n'.join(material.clauses) for i in range(10))
    sid = store(material.images, 12, dict(event(), acceptance_criteria=material.clauses))
    with design._db() as db:
        _, source = design._source(db, 'owner', sid)
        blobs = dict(db.execute('SELECT id,image FROM images WHERE source=?', (sid,)))
    assert len(source['prototypes']) == len(blobs) == 86
    for entry in source['prototypes']:
        (tmp_path / entry['file']).write_bytes(blobs[entry['id']])
    _, manifest, _ = model._input(source, tmp_path)
    assert [manifest[f'V{i+13}']['sha256'] for i in range(74)] == [
        hashlib.sha256(png(i)).hexdigest() for i in range(74)]


@pytest.mark.parametrize('policy', [
    {'large_prd': False}, {'large_prd': 1}, {'large_prd': None}, {'large_prd': 'yes'},
    {'additional_prd_links': ['https://example.feishu.cn/docx/Other']},
])
def test_no_implicit_expansion_for_explicit_flags_or_linked_documents(registered_story, policy):
    cfg, item, calls = registered_story
    with pytest.raises(ValueError, match='prd_document_size_limit'):
        materials.document_material(cfg, item, policy)
    assert not calls


def test_auto_material_rejects_unregistered_links_and_cross_tenant(registered_story):
    cfg, item, calls = registered_story
    for url, code in [('https://example.feishu.cn/docx/Different', 'prd_document_out_of_scope'),
                      ('https://different.feishu.cn/docx/Approved', 'prd_document_scope_host_mismatch')]:
        item['fields'][0]['field_value'] = url
        with pytest.raises(ValueError, match=code):
            materials.document_material(cfg, item)
    assert not calls


def test_auto_material_keeps_project_scope(registered_story):
    cfg, item, calls = registered_story
    with pytest.raises(ValueError, match='item_scope_mismatch'):
        materials.document_material(cfg, dict(item, project_key='another'))
    with pytest.raises(ValueError, match='invalid_item_id'):
        materials.document_material(cfg, dict(item, id='manual'))
    for key, value in [('mode', 'ready_smoke'), ('work_item_type_key', 'bug'), ('app_id', '')]:
        with pytest.raises(ValueError, match='prd_document_size_limit'):
            materials.document_material(dict(cfg, **{key: value}), item)
    assert not calls
