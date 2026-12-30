"""Offline checks for form-factor scope in requirement images and rule evidence."""
import hashlib
import json
from copy import deepcopy

from task_server.services import requirement_design_model as model
from task_server.services import requirement_visual_consistency as visual


def material(tmp_path, captions, files=(), title='NPS+问卷调研（APP、Pad）'):
    data = b'\x89PNG\r\n\x1a\nfixture'
    (tmp_path / 'demo.png').write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    refs = [dict(file_key=key, node_id=f'1:{i}', version='A') for i, key in enumerate(files, 1)]
    frames = [f"需求关联设计 {r['file_key']} 节点 {r['node_id']}" for r in refs]
    items = []
    for index, caption in enumerate(frames + captions, 1):
        entry = dict(id=f'V{index}', file='demo.png', caption=caption, sha256=digest)
        if index > len(refs):
            entry['kind'] = 'prd_image'
        items.append(entry)
    return dict(title=title, app='app', version='1', clauses=[], prototypes=items, figma_refs=refs)


def test_labels_reach_inventory_and_keep_evidence_identity(tmp_path, monkeypatch):
    files = ['2jTQVOVDORiU3yQlQQBsoJ', 'mTqhy1AQBFFZiELl01ww8b']
    captions = ['PRD 内嵌图片 1 · 手机版', 'PRD 内嵌图片 2 · HD 平板版', 'PRD 内嵌图片 3 · 问卷',
                'PRD 内嵌图片 4 · 手机版', 'PRD 内嵌图片 5 · 手机与平板']
    source = material(tmp_path, captions, files)
    original = deepcopy(source)
    content, manifest, identity = model._input(source, tmp_path)
    assert source == original
    snapshot = {k: source[k] for k in ('title', 'app', 'version', 'clauses')}
    snapshot['prototypes'] = [{k: v for k, v in p.items() if k != 'file'} for p in source['prototypes']]
    assert hashlib.sha256(model._json(snapshot).encode()).hexdigest() == identity
    assert all(set(m) == {'kind', 'sha256'} for m in manifest.values())
    labels = [json.loads(b['text']) for b in content[1::2]]
    assert [row['ui_edition'] for row in labels] == [
        '手机版', 'HD 平板版', '手机版', 'HD 平板版', '端待核', '手机版', '端待核']
    seen = {}

    def recognize(engine, blocks, *, system_prompt):
        sources = []
        for block in blocks[1::2]:
            row = json.loads(block['text'])
            seen[row['id']] = row['ui_edition']
            sources.append(dict(id=row['id'], kind='ui', rules=['评分按钮可见'], operations_rules=[]))
        return dict(sources=sources), {}, 'rid'

    monkeypatch.setattr(model, '_request_model', recognize)
    rules, _ = model._inventory_embedded_prd('offline', content, manifest)
    assert seen == {r['id']: r['ui_edition'] for r in labels if r['id'] != 'V6'}
    assert {row['source'] for row in rules} == set(manifest)
    compared = visual.with_evidence(content, manifest, rules)
    group, = json.loads(compared[0]['text'])['visual_consistency']['groups']
    assert [row['id'] for row in group['positions']] == ['V3', 'V6']


def test_ambiguous_mobile_title_is_not_a_picture_label(tmp_path):
    source = material(tmp_path, ['PRD 内嵌图片 1 · 问卷'])
    content, _, _ = model._input(source, tmp_path)
    assert json.loads(content[1]['text'])['ui_edition'] == '端待核'
    source['title'] = '库存周报'
    content, _, _ = model._input(source, tmp_path)
    assert 'ui_edition' not in json.loads(content[1]['text'])


def test_wrong_figma_binding_cannot_relabel_an_image_by_position(tmp_path):
    source = material(tmp_path, [], ['2jTQVOVDORiU3yQlQQBsoJ', 'mTqhy1AQBFFZiELl01ww8b'])
    source['figma_refs'].reverse()
    content, _, _ = model._input(source, tmp_path)
    assert [json.loads(b['text'])['ui_edition'] for b in content[1::2]] == ['端待核', '端待核']
    source['design_target'] = 'desktop_client'
    assert visual.image_editions(source, source['prototypes']) == {}


def test_legacy_prd_captions_and_suspended_links_do_not_cross_editions(tmp_path):
    source = material(tmp_path, ['手机版', '平板版', '手机与平板', '手机与平板'])
    content, manifest, _ = model._input(source, tmp_path)
    legacy = {}
    for block, pixels in zip(content[1::2], content[2::2]):
        label = json.loads(block['text'])
        label.pop('ui_edition')
        legacy[label['id']] = (dict(block, text=json.dumps(label)), pixels)
    assert not visual.inventory_aliases(legacy, manifest)
    rules = [dict(id='V1-1', source='V1', domain='app', kind='ui')]
    cases = {cid: dict(title=title, source_refs=['V1'])
             for cid, title in [('C1', '手机版'), ('C2', '平板版'), ('C3', 'Android')]}
    suspended = {'V1-1': list(cases)}
    visual.visual_links(content, rules, cases, {'V1-1': []}, suspended)
    assert suspended == {'V1-1': ['C1']}


def test_wrong_steps_expectations_or_only_another_edition_source_are_not_visual_proof(tmp_path):
    source = material(tmp_path, [], ['2jTQVOVDORiU3yQlQQBsoJ', 'mTqhy1AQBFFZiELl01ww8b'])
    content, _, _ = model._input(source, tmp_path)
    rules = [dict(id=f'V{i}-1', source=f'V{i}', domain='app', kind='ui') for i in (1, 2)]
    phone = dict(title='手机版问卷', steps=['打开问卷'], expected='顶部显示评分按钮', source_refs=['V1'])
    cases = {'wrong_step': dict(phone, steps=['打开 iPad 问卷']),
             'wrong_result': dict(phone, expected='平板显示评分按钮'),
             'wrong_ref': dict(phone, source_refs=['V2']),
             'corrected': dict(phone)}
    links = {rule['id']: list(cases) for rule in rules}
    pending = visual.visual_links(content, rules, cases, links, {})
    assert links == {'V1-1': ['corrected'], 'V2-1': []}
    assert set(pending) == {'V2-1'}


def test_audit_distinguishes_visual_and_common_flow(tmp_path, monkeypatch):
    source = material(tmp_path, ['PRD 内嵌图片 1 · 手机版', 'PRD 内嵌图片 2 · HD 平板版',
                                 'PRD 内嵌图片 3 · 问卷'])
    content, _, _ = model._input(source, tmp_path)
    rules = [dict(id=f'V{i}-1', source=f'V{i}', domain='app', kind='ui', text='顶部显示评分按钮')
             for i in range(1, 4)]
    rules.append(dict(id='V3-2', source='V3', domain='app', kind='flow', text='关闭后返回首页'))
    cases = [dict(id=cid, title=title, precondition='已登录', steps=['进入问卷'],
                  expected='顶部显示评分按钮，关闭后返回首页', source_refs=['V1', 'V2', 'V3'])
             for cid, title in [('C1', '手机版问卷'), ('C2', 'HD 平板版问卷'), ('C3', '问卷')]]
    result = dict(cases=cases, checks={}, coverage={'requirements': []})
    claims = {r['id']: ['C1', 'C2', 'C3'] for r in rules}
    monkeypatch.setattr(model, '_review_rule_groups', lambda *a, **k: (claims, {}, ['offline']))
    audit = model._audit_embedded_prd(result, rules, 'offline', content)
    rows = result['coverage']['requirements']
    assert [row['case_ids'] for row in rows] == [['C1'], ['C2'], [], ['C1', 'C2', 'C3']]
    assert '待核' in rows[2]['subject']
    assert audit['uncovered_rule_ids'] == ['V3-1'] and result['checks']['partial']


def test_generic_phone_project_is_not_evidence_of_picture_edition(tmp_path):
    source = material(tmp_path, ['PRD 内嵌图片 1 · 首页'])
    source.update(title='首页优化', app='com.kfb.model')
    assert visual.image_editions(source, source['prototypes']) == {'V1': '端待核'}
