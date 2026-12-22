"""Only complete, same-owner, version-pinned desktop frame sets can be reused."""
import hashlib
import json
from copy import deepcopy

import pytest

from task_server.services import feishu_development_design as gen, requirement_design as design
from task_server.services import feishu_wiki_acceptance as wiki, workbench_design_materials as wm
from test_requirement_large_prd_images import png
from test_requirement_desktop_design import CFG,EVENT

FRAMES=[f'2:{n}' for n in range(1,13)]
SELECTION=dict(canvas='1:3',version='current',frames=FRAMES)
LINKS=[wm._url('Desk',node) for node in FRAMES]


@pytest.fixture
def desktop(tmp_path,monkeypatch):
    monkeypatch.setattr(design,'_root',lambda:tmp_path)
    calls=[]
    cfg=dict(CFG,figma_files=['Desk'],figma_field='figma',verified_figma_canvas=deepcopy(SELECTION),
             prd_images=[wiki.DocumentImage(f'PRD 内嵌图片 {n}',png(100+n)) for n in range(34)])
    def export(source_cfg,link):
        calls.append(link)
        key,node=gen.prototype_reference(source_cfg,link)
        return dict(file_key=key,node_id=node,version=source_cfg.get('verified_figma_canvas',SELECTION)['version']),png(int(node.split(':')[1]))
    monkeypatch.setattr(gen,'_prototype',export)
    return cfg,calls


def test_real_first_export_then_same_owner_can_reuse_even_across_refresh(desktop):
    cfg,calls=desktop
    first=gen.store_source(cfg,EVENT,LINKS,refreshed=True)
    assert calls==LINKS
    regular=gen.store_source(cfg,EVENT,LINKS)
    assert regular!=first and calls==LINKS
    assert gen.store_source(cfg,EVENT,LINKS,refreshed=True)==first and calls==LINKS
    with design._db() as db:
        for sid in (first,regular):
            _,src=design._source(db,cfg['user_id'],sid)
            assert [r['node_id'] for r in src['figma_refs']]==FRAMES
            assert {r['version'] for r in src['figma_refs']}=={'current'}
            assert len(src['prototypes'])==46
            assert src['prototypes'][-1]['sha256']==cfg['prd_images'][-1].sha256
            for i,photo in enumerate(src['prototypes'][:12],1):
                assert photo['sha256']==hashlib.sha256(png(i)).hexdigest()
                assert db.execute('select image from images where source=? and owner=? and id=?',
                                  (sid,cfg['user_id'],f'V{i}')).fetchone()[0]==png(i)


@pytest.mark.parametrize('change',['owner','requirement','revision','different_content','file','moved','order','version',
                                  'no_live_selection','not_desktop'])
def test_no_fallback_to_similar_archive(desktop,change):
    cfg,calls=desktop
    before=gen.store_source(cfg,EVENT,LINKS)
    now,links=deepcopy(EVENT),list(LINKS)
    if change=='owner':cfg['user_id']='other'
    if change=='requirement':now['requirement_id']='43'
    if change=='revision':now['revision']='other'
    if change=='different_content':now['acceptance_criteria']=['本版内容改变']
    if change=='file':
        cfg['figma_files']=['Other']
        links=[wm._url('Other',node)for node in FRAMES]
    if change=='moved':cfg['verified_figma_canvas']['canvas']='2:42'
    if change=='order':
        cfg['verified_figma_canvas']['frames'].reverse()
        links.reverse()
    if change=='version':cfg['verified_figma_canvas']['version']='next'
    if change=='no_live_selection':cfg.pop('verified_figma_canvas')
    if change=='not_desktop':cfg.pop('design_target')
    after=gen.store_source(cfg,now,links)
    assert calls==LINKS+links
    if change in ('version','moved','order','file'):assert before!=after


@pytest.mark.parametrize('field',['version','file_key','node_id'])
def test_must_pin_first_actual_export_before_archiving(monkeypatch,desktop,field):
    cfg,_=desktop
    real=gen._prototype
    def changed(cfg,link):
        ref,blob=real(cfg,link)
        if link==LINKS[-1]:ref[field]='drift'
        return ref,blob
    monkeypatch.setattr(gen,'_prototype',changed)
    with pytest.raises(ValueError,match='^figma_changed_during_snapshot$'):
        gen.store_source(cfg,EVENT,LINKS)
    with design._db() as db:assert db.execute('SELECT count(*) FROM sources').fetchone()[0]==0


@pytest.mark.parametrize('change',['missing','bad_digest','tampered_claim','changed_version','wrong_id'])
def test_never_mix_current_exports_with_corrupted_archives(desktop,change):
    cfg,calls=desktop
    sid=gen.store_source(cfg,EVENT,LINKS)
    with design._db() as db:
        if change=='missing':
            db.execute("DELETE FROM images WHERE source=? AND id='V12'",(sid,))
        elif change=='bad_digest':
            db.execute("UPDATE images SET image=? WHERE source=? AND id='V12'",(png(99),sid))
        else:
            m=json.loads(db.execute('SELECT meta FROM sources WHERE id=?',(sid,)).fetchone()[0])
            if change=='tampered_claim':m['prototypes'][0]['sha256']='a'*64
            if change=='wrong_id':m['prototypes'][-35]['id']='V1'
            if change=='changed_version':m['figma_refs'][-1]['version']='other'
            db.execute('UPDATE sources SET meta=? WHERE id=?',(json.dumps(m),sid))
    with pytest.raises(ValueError,match='^figma_'):
        gen.store_source(cfg,EVENT,LINKS,refreshed=True)
    assert calls==LINKS


@pytest.mark.parametrize('invalid',[dict(frames=FRAMES[::-1]),dict(frames=FRAMES[:1]),dict(version=''),dict(canvas='bad'),
                                    dict(path='/tmp/unverified.png')])
def test_selection_must_be_exact_and_never_a_local_file(desktop,invalid):
    cfg,calls=desktop
    cfg['verified_figma_canvas'].update(invalid)
    with pytest.raises(ValueError,match='^figma_'):
        gen.store_source(cfg,EVENT,LINKS)
    assert not calls


def test_large_image_validation_releases_snapshot_lock_before_decoding(desktop,monkeypatch,tmp_path):
    import sqlite3
    from contextlib import closing
    cfg,calls=desktop
    first=gen.store_source(cfg,EVENT,LINKS)
    clean=design.clean_prototype_png
    checked=[]
    def verify(encoded):
        with closing(sqlite3.connect(tmp_path/'requirement-design.sqlite3',timeout=0)) as writer:
            writer.execute('BEGIN EXCLUSIVE')
            writer.rollback()
        checked.append(True)
        return clean(encoded)
    monkeypatch.setattr(design,'clean_prototype_png',verify)
    assert gen.store_source(cfg,EVENT,LINKS)==first
    assert len(checked)==12 and calls==LINKS


def test_invalid_png_in_authoritative_snapshot_is_not_used_even_with_matching_digest(desktop,monkeypatch):
    cfg,calls=desktop
    real=gen._prototype
    def invalid(source_cfg,link):
        ref,data=real(source_cfg,link)
        return ref, b'not a valid png' if link==LINKS[-1] else data
    monkeypatch.setattr(gen,'_prototype',invalid)
    gen.store_source(cfg,EVENT,LINKS)
    with pytest.raises(ValueError,match='^figma_frame_unavailable$'):
        gen.store_source(cfg,EVENT,LINKS)
    assert calls==LINKS
