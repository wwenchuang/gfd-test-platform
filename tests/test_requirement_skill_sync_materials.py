"""Poll the same approved PRD snapshot as the workbench, including embedded assets."""
import json

import pytest

from task_server.services import feishu_development_design as generation
from task_server.services import feishu_requirement_sync as poll
from task_server.services import feishu_wiki_acceptance as wiki
from task_server.services import requirement_coverage as coverage
from task_server.services import workbench_design_materials as materials
from test_requirement_skill_poll import api, cfg, detail, observed


DOC = 'https://tenant.feishu.cn/wiki/Sample'
FIGMA = 'https://www.figma.com/design/Mobile/Poster?node-id=1-2'
BODY = '分享海报'
TABLE = '【PRD 内嵌电子表格 · 操作反馈 第 2 行】保存 | 提示保存成功'
IMAGE = wiki.DocumentImage('海报文案', b'original image')


@pytest.fixture
def automatic(observed, monkeypatch):
    item = detail(19, fields=[{'field_key':'ac','field_value':DOC},
                              {'field_key':'description','field_value':'交互优化'},
                              {'field_key':'planning_version','field_value':[122]}])
    stages, reads = [], []
    monkeypatch.setattr(poll.requirement_intake, 'record_stage',
                        lambda e, stage, receipt: stages.append((e, stage, receipt)))
    monkeypatch.setattr(wiki, 'read_wiki_clauses', lambda url: reads.append('plain') or [BODY])
    monkeypatch.setattr(generation, 'create_design', lambda *a: pytest.fail('unexpected generation'))
    def run(snapshot, *, config=None, approved=None, links=()):
        def read(link):
            reads.append(link)
            if isinstance(snapshot, Exception):
                raise snapshot
            return snapshot
        monkeypatch.setattr(wiki, 'read_wiki_material', read)
        monkeypatch.setattr(materials, 'discover_figma', lambda *a: materials.FigmaDesign(links=list(links)))
        monkeypatch.setattr(materials, 'approved_prd_only', lambda owner, scope, key, rev:
                            (owner, key, rev) == ('owner', '19', approved))
        return poll.sync(config or cfg(mode='development_design'), post=api(observed, [item], None))
    return item, reads, stages, run


@pytest.mark.parametrize('change', ['image', 'caption', 'sheet'])
def test_approval_changes_with_the_same_link_or_caption(automatic, change):
    item, reads, stages, run = automatic
    config = cfg(mode='development_design')
    prior = materials.approval_revision(item, [BODY,TABLE], config, images=(IMAGE,))
    clauses = [BODY, TABLE.replace('保存成功','已存入相册') if change == 'sheet' else TABLE]
    image = wiki.DocumentImage('更新图注' if change == 'caption' else IMAGE.caption,
                               b'other image' if change == 'image' else IMAGE.png)
    result = run(wiki.DocumentMaterial(clauses, (image,)), approved=prior)
    assert result == {'counts':{'awaiting_design_confirmation':1}, 'errors':[]}
    assert reads == [DOC]
    receipt = stages[0][2]
    assert receipt['confirmation_revision'] == materials.approval_revision(item, clauses, config, images=(image,))
    assert receipt['confirmation_revision'] != prior and receipt['prd_image_count'] == 1


@pytest.mark.parametrize('mode,linked', [('development_design',False), ('development_design',True), ('qa_build_smoke',True)])
def test_verified_source_retains_fresh_table_image_and_figma(automatic, monkeypatch, mode, linked):
    item, reads, stages, run = automatic
    config = cfg(mode=mode)
    if mode == 'qa_build_smoke':
        config.update(qa_packages={'ios':'app.qa'}, build_source='packaging_hook')
    snapshot = wiki.DocumentMaterial([BODY,TABLE], (IMAGE,))
    approved = materials.approval_revision(item, snapshot.clauses, config, images=snapshot.images)
    stored = []
    monkeypatch.setattr(generation, '_prototype',
                        lambda *_: (dict(file_key='Mobile',version='V1',node_id='1:2'), b'figma'))
    monkeypatch.setattr(generation.requirement_design, '_store',
                        lambda owner, meta, images: stored.append((meta, images)) or 'sid')
    def generate(scope, event, links):
        sid = generation.store_source(scope, event, links)
        return dict(status='design_failed', source_id=sid, reason='prd_audit_incomplete')
    monkeypatch.setattr(generation, 'create_design', generate)
    outcome = run(snapshot, config=config, approved=None if linked else approved, links=[FIGMA] if linked else [])
    assert outcome == {'counts':{'design_failed':1}, 'errors':[]}
    assert reads == [DOC] and len(stages) == 1 and len(stored) == 1
    meta, images = stored[0]
    assert any(coverage.table_row(c['text']) and TABLE in c['text'] for c in meta['clauses'])
    assert list(images.values()) == ([b'figma', IMAGE.png] if linked else [IMAGE.png])
    assert meta['prototypes'][-1]['kind'] == 'prd_image'
    assert meta['prototypes'][-1]['sha256'] == IMAGE.sha256
    assert 'prd_images' not in config
    assert 'original image' not in json.dumps([outcome, stages])


def test_plain_approvals_stay_compatible(automatic, monkeypatch):
    item, reads, stages, run = automatic
    config = cfg(mode='development_design')
    approval = materials.approval_revision(item, [BODY], config)
    monkeypatch.setattr(generation, 'create_design', lambda scope, *_:
                        dict(status='design_completed', source_id='source') if not scope.get('prd_images')
                        else pytest.fail('unexpected image'))
    assert run(wiki.DocumentMaterial([BODY]), approved=approval)['counts'] == {'design_completed':1}
    assert reads == [DOC]


def test_unreadable_embedded_sheet_cannot_fall_back_to_an_old_text_approval(automatic, observed):
    item, reads, stages, run = automatic
    approval = materials.approval_revision(item, [BODY], cfg(mode='development_design'))
    outcome = run(ValueError('prd_document_access_denied'), approved=approval)
    assert outcome['errors'] == [{'item_id':'19','code':'prd_document_access_denied'}]
    assert reads == [DOC] and not stages and observed[2] == [('P','app','19')]


def test_table_only_document_uses_the_full_approval_revision(automatic, monkeypatch):
    item, reads, stages, run = automatic
    config = cfg(mode='development_design')
    approval = materials.approval_revision(item, [BODY,TABLE], config)
    def generate(scope, event, links):
        assert any(coverage.table_row(text) for text in event['acceptance_criteria'])
        return dict(status='design_completed', source_id='source')
    monkeypatch.setattr(generation, 'create_design', generate)
    assert run(wiki.DocumentMaterial([BODY,TABLE]), approved=approval)['counts'] == {'design_completed':1}
    assert reads == [DOC]
