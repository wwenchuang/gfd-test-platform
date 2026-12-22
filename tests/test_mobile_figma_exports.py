"""Offline Figma transport and persistence checks for a verified mobile section."""
from collections import Counter
import hashlib
import io

import pytest
from PIL import Image

from task_server.services import feishu_development_design as gen, feishu_wiki_acceptance as wiki
from task_server.services import requirement_design as design, workbench_design_materials as wm


def png(index, mode='RGB'):
    stream = io.BytesIO()
    Image.new(mode, (8, 8), (index, 1, 2)).save(stream, format='PNG')
    return stream.getvalue()


@pytest.fixture
def section(tmp_path, monkeypatch):
    monkeypatch.setattr(design, '_root', lambda: tmp_path)
    nodes = [f'2:{n}' for n in range(48)]
    links = [wm._url('Mobile', n) for n in nodes]
    event = dict(source='feishu-project:project', app_id='app', requirement_id='123', revision='R',
                 title='手机端', acceptance_criteria=['验收依据'])
    cfg = dict(user_id='owner', project_key='project', app_id='app', figma_files=['Mobile'],
               mode='development_design', work_item_type_key='story', figma_field='design',
               prd_images=[wiki.DocumentImage(f'PRD 内嵌图片 {n+1}', png(100+n)) for n in range(74)],
               verified_figma_section=dict(canvas='1:2', frames=nodes, version='v', file_key='Mobile'))
    calls = []
    downloads = Counter()

    def request(path, query):
        ids = query['ids'].split(',')
        assert 1 <= len(ids) <= 12 and len(set(ids)) == len(ids)
        calls.append((path, ids, query.get('scale')))
        if path == '/files/Mobile/nodes':
            assert query == dict(ids=','.join(ids), depth=1)
            return dict(version='v', nodes={n: dict(document=dict(id=n, type='FRAME')) for n in ids})
        assert path == '/images/Mobile'
        assert query['version'] == 'v' and query['format'] == 'png'
        # Figma's map order need not match selection order.
        return dict(images={n: 'https://example.com/' + n for n in reversed(ids)})

    def download(url, **kwargs):
        assert kwargs['max_bytes'] == design.MAX_IMAGE and kwargs['retries'] == 1
        node = url.split('/')[-1]
        downloads[node] += 1
        return png(int(node.split(':')[1]))

    monkeypatch.setattr(gen.knowledge_service, 'figma_api_json', request)
    monkeypatch.setattr(gen.knowledge_service, '_urlopen_bytes', download)
    return cfg, event, links, calls, downloads


def test_all_48_frames_and_74_prd_images_are_persisted_in_order(section):
    cfg, event, links, calls, downloads = section
    sid = gen.store_source(cfg, event, links)
    assert Counter(p for p, _, _ in calls) == {'/files/Mobile/nodes': 4, '/images/Mobile': 4}
    assert downloads == Counter(cfg['verified_figma_section']['frames'])
    with design._db() as db:
        _, meta = design._source(db, cfg['user_id'], sid)
        data = dict(db.execute('SELECT id,image FROM images WHERE source=?', (sid,)))
    assert meta['figma_section'] == cfg['verified_figma_section']
    assert len(meta['prototypes']) == len(data) == 122
    assert meta['figma_refs'] == [dict(node_id=f'2:{i}', file_key='Mobile', version='v') for i in range(48)]
    for i, entry in enumerate(meta['prototypes']):
        assert entry['id'] == f'V{i+1}'
        assert data[entry['id']] == (png(i, 'RGBA') if i < 48 else png(i + 52))
        assert entry['sha256'] == hashlib.sha256(data[entry['id']]).hexdigest()


@pytest.mark.parametrize('issue', ['unverified', 'manual', 'app', 'project', 'prd_only', 'desktop', 'legacy',
                                   'field', 'files', 'version', 'foreign', 'malformed', 'canvas', 'order', 'repeat', 'too_many'])
def test_must_only_expand_for_a_verified_mobile_story(section, issue):
    cfg, event, links, calls, downloads = section
    sel = cfg['verified_figma_section']
    if issue == 'unverified':
        cfg.pop('verified_figma_section')
        links = links[:13]
    elif issue == 'manual':
        event['source'] = 'manual'
    elif issue == 'app':
        event['app_id'] = 'wrong'
    elif issue == 'project':
        event['source'] = 'feishu-project:wrong'
    elif issue == 'prd_only':
        cfg['material_scope'] = 'prd_only'
    elif issue == 'desktop':
        cfg['design_target'] = 'desktop_client'
    elif issue == 'legacy':
        cfg['figma_canvas_frame'] = {}
    elif issue == 'field':
        cfg.pop('figma_field')
    elif issue == 'files':
        cfg['figma_files'].append('Other')
    elif issue == 'version':
        sel['version'] = '  '
    elif issue == 'malformed':
        links[0] = 'https://www.figma.com/?node-id=2-0'
    elif issue == 'foreign':
        links[-1] = wm._url('Other', '2:47')
    elif issue == 'canvas':
        sel['canvas'] = sel['frames'][1]
    elif issue == 'order':
        links.reverse()
    elif issue == 'repeat':
        sel['frames'][-1] = sel['frames'][0]
        links[-1] = links[0]
    elif issue == 'too_many':
        sel['frames'].append('2:48')
        links.append(wm._url('Mobile', '2:48'))
    with pytest.raises(ValueError, match='^(figma_|prd_document_)'):
        gen.store_source(cfg, event, links)
    assert not calls and not downloads


@pytest.mark.parametrize('issue', ['version', 'missing', 'moved', 'hidden', 'wrong_type', 'export_missing',
                                   'export_unavailable', 'export_version', 'insecure', 'decode', 'download_timeout', 'budget'])
def test_invalid_last_batch_cannot_leave_a_partial_snapshot(section, monkeypatch, issue):
    cfg, event, links, calls, downloads = section
    request = gen.knowledge_service.figma_api_json
    download = gen.knowledge_service._urlopen_bytes
    last = '2:47'

    def changed(path, query):
        data = request(path, query)
        if last in data.get('nodes', {}):
            doc = data['nodes'][last]['document']
            if issue == 'version':
                data['version'] = 'next'
            if issue == 'missing':
                data['nodes'].pop(last)
            if issue == 'moved':
                doc['id'] = '1:5'
            if issue == 'hidden':
                doc['visible'] = False
            if issue == 'wrong_type':
                doc['type'] = 'GROUP'
        if last in data.get('images', {}):
            if issue == 'export_missing':
                data['images'].pop(last)
            if issue == 'export_version':
                data['version'] = 'next'
            if issue == 'export_unavailable':
                data['images'][last] = None
            if issue == 'insecure':
                data['images'][last] = 'http://example.com/insecure'
        return data

    def fail(url, **kwargs):
        if url.endswith(last):
            if issue == 'decode':
                return b'invalid'
            if issue == 'download_timeout':
                raise TimeoutError()
        return download(url, **kwargs)

    if issue == 'budget':
        size = sum(len(im.png) for im in cfg['prd_images']) + sum(len(png(n, 'RGBA')) for n in range(48))
        monkeypatch.setattr(wiki, 'MAX_PRD_IMAGE_BYTES', size - 1)
    monkeypatch.setattr(gen.knowledge_service, 'figma_api_json', changed)
    monkeypatch.setattr(gen.knowledge_service, '_urlopen_bytes', fail)
    with pytest.raises(ValueError, match='^(figma_|prd_document_)'):
        gen.store_source(cfg, event, links)
    with design._db() as db:
        assert db.execute('SELECT count(*) FROM sources').fetchone()[0] == 0
        assert db.execute('SELECT count(*) FROM images').fetchone()[0] == 0


def test_only_oversized_frame_is_retried_and_scale_groups_preserve_order(section, monkeypatch):
    cfg, _, links, calls, downloads = section
    cfg['verified_figma_section']['frames'] = cfg['verified_figma_section']['frames'][:13]
    request = gen.knowledge_service.figma_api_json
    download = gen.knowledge_service._urlopen_bytes

    def mixed(path, query):
        data = request(path, query)
        if '2:0' in data.get('nodes', {}):
            data['nodes']['2:0']['document']['absoluteBoundingBox'] = dict(width=700, height=8000)
        return data

    def resize(url, **kwargs):
        data = download(url, **kwargs)
        if url.endswith('2:12') and downloads['2:12'] == 1:
            raise ValueError('图片过大')
        return data

    monkeypatch.setattr(gen.knowledge_service, 'figma_api_json', mixed)
    monkeypatch.setattr(gen.knowledge_service, '_urlopen_bytes', resize)
    result = gen._section_exports(cfg, links[:13])
    assert downloads == Counter([f'2:{i}' for i in range(13)] + ['2:12'])
    assert [ref['node_id'] for ref, _ in result] == [f'2:{i}' for i in range(13)]
    assert [image for _, image in result] == [png(i, 'RGBA') for i in range(13)]
    assert any(scale and nodes == ['2:0'] and float(scale) == .5 for _, nodes, scale in calls)
    assert any(scale and nodes == ['2:12'] and float(scale) == .65 for _, nodes, scale in calls)


def test_recheck_reuses_batch_reader_without_needing_storage_or_prior_case_data(section):
    cfg, _, links, calls, downloads = section
    scope = {name: cfg[name] for name in ('verified_figma_section', 'figma_files')}
    rendered = gen._section_exports(scope, links)
    assert [ref for ref, _ in rendered] == [
        dict(file_key='Mobile', version='v', node_id=node)
        for node in scope['verified_figma_section']['frames']]
    assert [image for _, image in rendered] == [png(n, 'RGBA') for n in range(48)]
    assert len(downloads) == 48 and len(calls) == 8


def test_text_only_prd_and_large_frame_group_still_requires_inventory_review(section,monkeypatch):
    cfg, event, links, _, _=section
    cfg.pop('prd_images')
    cfg['username']='tester'
    requested=[]
    monkeypatch.setattr(gen, '_next_design_request',
                        lambda db, cfg, sid, embedded: requested.append(embedded) or 'req')
    monkeypatch.setattr(design, 'start',lambda *a,**kw: dict(id='id',status='completed',result={}))
    monkeypatch.setattr(gen.requirement_coverage,'audit_complete',lambda result:False)
    saved=gen.create_design(cfg,event,links)
    assert requested==[True]
    assert saved['status']=='design_failed' and saved['reason']=='prd_audit_incomplete'


def _subset(section, count):
    cfg, event, links, calls, downloads = section
    del cfg['verified_figma_section']['frames'][count:]
    return cfg, event, links[:count], calls, downloads


@pytest.mark.parametrize('count', [13, 24, 48])
def test_exact_private_section_reuses_only_matching_png_set(section, count):
    cfg, event, links, calls, downloads = _subset(section, count)
    first = gen.store_source(cfg, event, links)
    calls.clear()
    downloads.clear()
    assert gen.store_source(cfg, event, links) == first
    refreshed = gen.store_source(cfg, event, links, refreshed=True)
    assert refreshed != first
    assert gen.store_source(cfg, event, links, refreshed=True) == refreshed
    assert not calls and not downloads
    with design._db() as db:
        _, original = design._source(db, 'owner', first)
        _, fresh = design._source(db, 'owner', refreshed)
    assert fresh['material_scope'] == 'refreshed'
    assert original['prototypes'] == fresh['prototypes']
    # Explicit verification always queries Figma, with no stale snapshot fallback.
    gen._section_exports(cfg, links)
    assert len(downloads) == count


@pytest.mark.parametrize('change', ['owner', 'project', 'app', 'story', 'revision', 'title', 'body',
                                    'caption', 'image', 'version', 'canvas', 'order', 'criteria'])
def test_changed_material_or_scope_requires_fresh_export(section, change, monkeypatch):
    cfg, event, links, calls, downloads = _subset(section, 24)
    first = gen.store_source(cfg, event, links)
    calls.clear()
    downloads.clear()
    sel = cfg['verified_figma_section']
    if change == 'owner':
        cfg['user_id'] = 'someone'
    elif change == 'project':
        cfg['project_key'], event['source'] = 'other', 'feishu-project:other'
    elif change == 'app':
        cfg['app_id'] = event['app_id'] = 'other'
    elif change == 'story':
        event['requirement_id'] = '124'
    elif change == 'revision':
        event['revision'] = 'updated'
    elif change == 'title':
        event['title'] += '更新'
    elif change == 'body':
        event['acceptance_criteria'].append('新增要求')
    elif change == 'caption':
        current = cfg['prd_images'][-1]
        cfg['prd_images'][-1] = wiki.DocumentImage('新位置', current.png)
    elif change == 'image':
        cfg['prd_images'][-1] = wiki.DocumentImage(cfg['prd_images'][-1].caption, png(210))
    elif change == 'version':
        sel['version'] = 'v2'
        request = gen.knowledge_service.figma_api_json

        def latest(path, query):
            if path.startswith('/images/'):
                assert query['version'] == 'v2'
                return request(path, dict(query, version='v'))
            return dict(request(path, query), version='v2')

        monkeypatch.setattr(gen.knowledge_service, 'figma_api_json', latest)
    elif change == 'canvas':
        sel['canvas'] = '4:1'
    elif change == 'order':
        sel['frames'].reverse()
        links.reverse()
    elif change == 'criteria':
        cfg['design_clarifications'] = ['添加确认条件']
    second = gen.store_source(cfg, event, links)
    assert len(downloads) == 24 and len(calls) == 4
    assert first != second or change == 'owner'


@pytest.mark.parametrize('change', ['last_frame', 'missing', 'last_document', 'extra', 'ref', 'tamper',
                                    'config', 'missing_file', 'reversed', 'smaller_budget', 'tamper_document'])
def test_reuse_never_masks_incomplete_archives_or_relaxes_references(section, change, monkeypatch):
    cfg, event, links, calls, downloads = _subset(section, 24)
    sid = gen.store_source(cfg, event, links)
    calls.clear()
    downloads.clear()
    with design._db() as db:
        if change in ('last_frame', 'last_document'):
            db.execute('UPDATE images SET image=? WHERE source=? AND id=?',
                       (png(201), sid, 'V24' if change == 'last_frame' else 'V98'))
        elif change == 'missing':
            db.execute('DELETE FROM images WHERE source=? AND id=?', (sid, 'V24'))
        elif change == 'extra':
            db.execute('INSERT INTO images VALUES(?,?,?,?)', ('owner', sid, 'V999', png(0)))
        elif change in ('ref', 'tamper', 'tamper_document'):
            path = dict(ref='$.figma_refs[23].version', tamper='$.prototypes[0].sha256',
                        tamper_document='$.prototypes[97].sha256')[change]
            db.execute("UPDATE sources SET meta=json_set(meta,?,?) WHERE id=?", (path, 'other', sid))
        elif change == 'config':
            cfg['figma_files'] = ['Another']
        elif change == 'missing_file':
            links.pop()
        elif change == 'reversed':
            links.reverse()
        elif change == 'smaller_budget':
            monkeypatch.setattr(wiki, 'MAX_PRD_IMAGE_BYTES', sum(len(im.png) for im in cfg['prd_images']) + 1)
    with pytest.raises(ValueError, match='^(figma_|prd_document_)'):
        gen.store_source(cfg, event, links, refreshed=True)
    assert not calls and not downloads
    with design._db() as db:
        assert db.execute('SELECT COUNT(*) FROM sources').fetchone()[0] == 1


@pytest.mark.parametrize('complete', [False, True])
def test_refresh_keeps_unreviewed_mobile_section_private(section, monkeypatch, complete):
    cfg, event, links, _, _ = _subset(section, 24)
    cfg['username'] = 'tester'
    cfg['prd_images'] = []
    draft = {'cases': [{'id': 'case'}]}
    monkeypatch.setattr(design, 'start', lambda *a, **kw: dict(id='run', status='completed', result=draft))
    if complete:
        monkeypatch.setattr(gen.requirement_coverage, 'audit_complete', lambda result: result is draft)
    receipt = gen.create_refresh_design(cfg, event, links, 'fresh')
    assert receipt['status'] == ('design_completed' if complete else 'design_failed')
    assert receipt['design_id'] == 'run' and receipt['source_id']
    assert receipt.get('reason') == (None if complete else 'prd_audit_incomplete')
