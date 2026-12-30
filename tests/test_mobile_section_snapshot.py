"""Mobile section storage and model input share the exact same source restrictions."""
from copy import deepcopy
import pytest

from task_server.services import requirement_design as design, requirement_design_model as model
from test_requirement_many_images import example


def bound(tmp_path, frames=13, embedded=1):
    src = example(tmp_path, frames, embedded)
    src['figma_section'] = dict(file_key='abc', canvas='1:1', version='2',
                                frames=[r['node_id'] for r in src['figma_refs']])
    images = {p['id']: (tmp_path/p['file']).read_bytes() for p in src['prototypes']}
    return src, images


@pytest.mark.parametrize('frames,images', [(13, 0), (48, 0), (48, 84), (48, 120)])
def test_store_and_reload_whole_section(monkeypatch, tmp_path, frames, images):
    monkeypatch.setattr(design, '_root', lambda: tmp_path)
    src, data = bound(tmp_path, frames, images)
    assert design._verified_section(src)
    assert model.MAX_PROTOTYPES == 12
    sid = design._store('u', src, data)
    with design._db() as db:
        _, stored = design._source(db, 'u', sid)
    _, manifest, _ = model._input(stored, tmp_path)
    assert len(manifest) == 1 + frames + images
    assert manifest['V' + str(frames + images)]['sha256'] == src['prototypes'][-1]['sha256']


@pytest.mark.parametrize('issue', ['unverified', 'manual', 'wrong_app', 'bad_ref', 'desktop', 'canvas',
                                   'version', 'count', 'file', 'missing', 'extra', 'order', 'repeat',
                                   'blank', 'malformed', 'wrong_order', 'unknown_kind', 'secret_extra',
                                   'invalid_type', 'too_few', 'too_many', 'too_many_images', 'bad_id',
                                   'bad_name', 'wrong_revision', 'unknown_mode'])
def test_reject_unbound_snapshot_before_storage_and_before_use(monkeypatch, tmp_path, issue):
    monkeypatch.setattr(design, '_root', lambda: tmp_path)
    frames = dict(too_few=12, too_many=49).get(issue, 13)
    src, images = bound(tmp_path, frames, 121 if issue == 'too_many_images' else 1)
    section, refs = src['figma_section'], src['figma_refs']
    if issue == 'unverified':
        src.pop('figma_section')
    if issue == 'manual':
        src['requirement_ref']['source'] = 'manual'
    if issue == 'wrong_app':
        src['app'] = 'another'
    if issue == 'bad_ref':
        src['requirement_ref']['requirement_id'] = 'abc'
    if issue == 'desktop':
        src['design_target'] = 'desktop_client'
    if issue == 'unknown_mode':
        src['material_scope'] = 'description_only'
    if issue == 'canvas':
        section['canvas'] = section['frames'][0]
    if issue == 'version':
        refs[-1]['version'] = 'older'
    if issue == 'count':
        refs.pop()
    if issue == 'file':
        refs[-1]['file_key'] = 'other'
    if issue == 'missing':
        section.pop('version')
    if issue == 'extra':
        section['another'] = 'yes'
    if issue == 'order':
        section['frames'].reverse()
    if issue == 'repeat':
        section['frames'][-1] = refs[-1]['node_id'] = refs[0]['node_id']
    if issue == 'blank':
        section['version'] = ' '
        for ref in refs:
            ref['version'] = ' '
    if issue == 'malformed':
        section['frames'][-1] = refs[-1]['node_id'] = 'extra'
    if issue == 'wrong_order':
        src['prototypes'].reverse()
    if issue == 'unknown_kind':
        src['prototypes'][0]['kind'] = 'other'
    if issue == 'secret_extra':
        refs[0]['extra'] = 'unknown'
    if issue == 'invalid_type':
        refs[0] = None
    if issue == 'bad_id':
        src['prototypes'][-1]['id'] = 'V31'
    if issue == 'bad_name':
        src['prototypes'][-1]['file'] = 'prototype-1.png'
    if issue == 'wrong_revision':
        src['requirement_ref']['revision'] = ''
    with pytest.raises(ValueError):
        design._store('owner', src, images)
    with pytest.raises(ValueError):
        model._input(src, tmp_path)
    with design._db() as db:
        assert not db.execute('SELECT 1 FROM sources').fetchone()


def test_same_payload_cannot_hide_changed_file_versions(tmp_path):
    src, _ = bound(tmp_path)
    original = design._source_id(src)
    altered = deepcopy(src)
    altered['figma_section']['version'] = '3'
    for ref in altered['figma_refs']:
        ref['version'] = '3'
    assert design._source_id(altered) != original
    with pytest.raises(ValueError):
        model._input(dict(altered, id=original), tmp_path)
