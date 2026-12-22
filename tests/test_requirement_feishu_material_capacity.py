"""Feishu material and manual forms have different input contracts."""
import hashlib
import json

import pytest

from task_server.services import feishu_development_design as generation
from task_server.services import feishu_requirement_sync as sync
from task_server.services import feishu_wiki_acceptance as wiki
from task_server.services import requirement_design as design
from task_server.services import requirement_design_model as model
from task_server.services import requirement_intake as intake
from task_server.services import workbench_design_materials as materials

CFG = dict(project_key='project', app_id='app', acceptance_field='wiki', user_id='owner')
ITEM = dict(id=123, name='设备异常分级', fields=[
    dict(field_key='wiki', field_value={'link': 'https://example.feishu.cn/wiki/Test'})])


def event(clauses, item=ITEM):
    source, _ = sync._item(CFG, item, '123', document_clauses=clauses)
    return source


def test_long_tables_and_seven_images_reach_stored_source_and_model_in_order(tmp_path, monkeypatch):
    # Simulate the reader output without accessing any external PRD or AI backend.
    prose = '正文' * 7034 + '末'
    rows = []
    for index, count in enumerate((22, 23, 24, 25)):
        for row in range(count):
            label = f'【PRD 文档表格 · 表{index} 第 {row + 1} 行】等级 ｜ 建议操作 ｜ '
            rows.append(label.ljust(399 if len(rows) == 93 else 168, '测'))
    body = wiki._clauses(prose, limit=wiki.MAX_MATERIAL_CLAUSES)
    packed = wiki._clauses('\n'.join(rows), limit=wiki.MAX_MATERIAL_CLAUSES)
    assert 20 < len(body + packed) <= 100 and len(rows) == 94
    images = tuple(wiki.DocumentImage(f'图{i}', b'\x89PNG\r\n\x1a\n' + bytes([i])) for i in range(7))
    monkeypatch.setattr(wiki, 'read_wiki_material', lambda _: wiki.DocumentMaterial(body + packed, images))
    monkeypatch.setattr(design, '_root', lambda: tmp_path)
    material = materials.document_material(CFG, ITEM)
    source = intake._event(event(material.clauses))
    sid = generation.store_source(dict(CFG, prd_images=material.images), source, None)
    with design._db() as db:
        _, saved = design._source(db, CFG['user_id'], sid)
        blobs = dict(db.execute('SELECT id,image FROM images WHERE source=?', (sid,)))
    for entry in saved['prototypes']:
        (tmp_path / entry['file']).write_bytes(blobs[entry['id']])
    content, manifest, _ = model._input(saved, tmp_path)
    clauses = json.loads(content[0]['text'])['clauses']
    assert [r['id'] for r in clauses] == [f'P{i+1}' for i in range(len(body + packed))]
    assert ''.join(r['text'] for r in clauses[:len(body)]) == prose
    assert '\n'.join(r['text'] for r in clauses[len(body):]).splitlines() == rows
    assert len(manifest) == len(clauses) + len(images)
    assert [manifest[f'V{i+1}']['sha256'] for i in range(7)] == [image.sha256 for image in images]
    assert saved['prd_file_sha256'] == hashlib.sha256('\n'.join(body + packed).encode()).hexdigest()


def test_one_hundred_sections_survive_unchanged_and_extra_description_cannot_be_dropped(monkeypatch):
    clauses = [str(i).ljust(900, '测') for i in range(100)]
    monkeypatch.setattr(wiki, 'read_wiki_material', lambda _: wiki.DocumentMaterial(clauses))
    observed = materials.document_material(CFG, ITEM)
    assert intake._event(event(observed.clauses))['acceptance_criteria'] == clauses
    more = dict(ITEM, fields=[*ITEM['fields'], dict(field_key='description', field_value='新增说明')])
    with pytest.raises(ValueError, match='^prd_document_size_limit$'):
        intake._event(event(clauses, more))


def test_linked_documents_share_the_budget_including_the_section_label(monkeypatch):
    monkeypatch.setattr(wiki, 'read_wiki_material', lambda url: wiki.DocumentMaterial(
        ['附录'] if url.endswith('More') else ['正文'] * 98))
    policy = dict(additional_prd_links=['https://example.feishu.cn/wiki/More'])
    combined = materials.document_material(CFG, ITEM, policy)
    assert len(combined.clauses) == 100 and combined.clauses[-2:] == ['【关联需求文档】', '附录']
    policy['additional_prd_links'].append('https://example.feishu.cn/wiki/OtherMore')
    with pytest.raises(ValueError, match='^prd_document_size_limit$'):
        materials.document_material(CFG, ITEM, policy)


@pytest.mark.parametrize('bad', [' ', '字' * 901, None], ids=['blank', 'oversize', 'null'])
def test_feishu_still_validates_every_section_including_the_last(bad):
    raw = event(['合法'] * 100)
    raw['acceptance_criteria'][-1] = bad
    with pytest.raises(ValueError, match='文本为空或超出长度限制'):
        intake._event(raw)


def test_manual_and_unrelated_import_limits_stay_at_twenty():
    raw = event(['条件'] * 21)
    for source in ('manual', 'other', 'feishu-project:', 'feishu-project:x:y'):
        with pytest.raises(ValueError, match='1 至 20'):
            intake._event(dict(raw, source=source))
    with pytest.raises(ValueError, match='1 至 20'):
        intake.submit(dict(raw, source='manual'))
    with pytest.raises(ValueError, match='飞书项目来源由同步任务登记|1 至 20'):
        intake.submit(raw)
    with pytest.raises(ValueError, match='1 至 20'):
        design.import_source('owner', dict(title='产品', app='app', version='1',
                                            clauses=raw['acceptance_criteria'], image_base64='unused'))
    twenty = dict(raw, source='manual', acceptance_criteria=['条件'] * 20)
    assert intake._event(twenty) == twenty
