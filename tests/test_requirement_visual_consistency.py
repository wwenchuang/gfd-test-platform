"""Offline same-picture extraction and evidence checks. No gateway or device."""
import base64
from copy import deepcopy
import hashlib
import json

import pytest

from task_server.services import requirement_visual_consistency as visual


def block(value):
    return dict(type='text', text=json.dumps(value, ensure_ascii=False))


def material(*values):
    content = [block(dict(title='速度', clauses=[
        dict(id='P1', text='【PRD 文档表格 · 手动 第 2 行】低速 ｜ 每次 0.1 mm'),
        dict(id='P2', text='【PRD 文档表格 · 自动 第 5 行】默认 ｜ 10.01 mm，版本 2.0.01'),
    ]))]
    manifest = {ref: dict(kind='clause') for ref in ('P1', 'P2')}
    captions = ['概览', '手动 · 文档表格第 2 行第 3 列', '其他', '自动 · 文档表格第 5 行第 2 列']
    images = {}
    for i, value in enumerate(values or (1, 2, 3, 2), 1):
        ref = f'V{i}'
        caption = f'PRD 内嵌图片 {i} · {captions[(i-1)%4]}'
        data = b'\x89PNG\r\n\x1a\n' + bytes([value])
        manifest[ref] = dict(kind='prototype', sha256=hashlib.sha256(data).hexdigest())
        url = 'data:image/png;base64,' + base64.b64encode(data).decode()
        pixels = dict(type='image_url', image_url={'url': url})
        content.extend([block(dict(id=ref, kind='prd_image', caption=caption)), pixels])
        images[ref] = (block(dict(id=ref, origin='prd_image', caption=caption)), pixels)
    return content, images, manifest


def rule(source, text, i=1, domain='app'):
    return dict(id=f'{source}-{i}', source=source, text=text, kind='ui', domain=domain)


def test_share_pixels_without_overwriting_independent_table_captions():
    _, images, manifest = material()
    alias = visual.inventory_aliases(images, manifest)
    assert alias == {'V4': 'V2'}
    assert visual.inventory_context(images, alias, ['P1', 'V1']) == {}
    payload = visual.inventory_context(images, alias, ['V2'])['visual_consistency']
    group, = payload['groups']
    assert [p['id'] for p in group['positions']] == ['V2', 'V4']
    assert '手动' in group['positions'][0]['caption'] and '自动' in group['positions'][1]['caption']
    assert 'image_url' not in str(payload) and 'base64' not in str(payload)
    original = {'V2': [rule('V2', '蓝色开关'), rule('V2', '操作记录', 2, 'operations')]}
    rows = visual.expand_inventory(original, alias)
    assert rows == {'V4': [rule('V4', '蓝色开关'), rule('V4', '操作记录', 2, 'operations')]}
    rows['V4'][0]['text'] = '改动'
    assert original['V2'][0]['text'] == '蓝色开关'


def test_three_occurrences_in_manifest_order():
    _, images, manifest = material(1, 2, 1, 1)
    assert visual.inventory_aliases(dict(reversed(list(images.items()))), manifest) == {'V3': 'V1', 'V4': 'V1'}


@pytest.mark.parametrize('change', ['foreign', 'absent', 'blank', 'short', 'damaged', 'bad_hash', 'other_id', 'wrong_type'])
def test_no_reuse_without_verified_prd_pixels(change):
    content, images, manifest = material()
    if change == 'foreign':
        images['V4'][0]['text'] = json.dumps(dict(id='V4', caption='Figma'))
    elif change == 'absent':
        manifest['V2'].pop('sha256')
    elif change in ('blank', 'short'):
        manifest['V4']['sha256'] = manifest['V2']['sha256'] = '' if change == 'blank' else 'abc'
    elif change == 'damaged':
        images['V4'][1]['image_url']['url'] = images['V3'][1]['image_url']['url']
    elif change == 'bad_hash':
        manifest['V4']['sha256'] = manifest['V2']['sha256'] = 'a'*64
    elif change == 'wrong_type':
        manifest['V2']['kind'] = 'clause'
    else:
        images['V2'][0]['text'] = json.dumps(dict(id='V5', origin='prd_image'))
    assert visual.inventory_aliases(images, manifest) == {}


def test_unique_material_returns_unchanged():
    content, images, manifest = material(1, 2, 3)
    assert not visual.inventory_aliases(images, manifest)
    assert not visual.inventory_context(images, {}, list(images))
    assert not visual.expand_inventory({}, {})
    assert visual.with_evidence(content, manifest, []) is content
    assert not visual.evidence_for({}, ['V1'])


@pytest.mark.parametrize('rows', [
    [], [dict(source='V2', domain='reference', text='示意图')],
    [rule('V2', '见图 V2 的第一行')], [rule('V2', '由 P1-3 决定反馈')],
    [rule('V2', '仅适用于本行的示意')], [rule('V2', '普通值'), rule('V2', '见 V2', 2)],
    [rule('V3', '按钮可见')], [rule('V2', '按钮可见', 2)],
])
def test_never_copy_partial_contextual_or_malformed_rows(rows):
    assert not visual.expand_inventory({'V2': rows}, {'V4': 'V2'})


def test_never_overwrite_historical_inventory():
    old = {'V2': [rule('V2', '取值甲')], 'V4': [rule('V4', '取值乙')]}
    assert not visual.expand_inventory(old, {'V4': 'V2'})


def test_retry_preserves_number_conflict_and_checks_only_exact_literals():
    content, _, manifest = material()
    content.append(block(dict(note='保留附加说明')))
    rules = [rule('V2', '第三档 0.1'), rule('V4', '第三档 0.01（图中第三个按钮显示为 0.1）'),
             rule('V1', '其他页面 0.01')]
    frozen = deepcopy((content, rules, manifest))
    enriched = visual.with_evidence(content, manifest, rules)
    assert (content, rules, manifest) == frozen
    assert enriched[1:] == content[1:]
    doc = json.loads(enriched[0]['text'])
    assert dict(json.loads(content[0]['text']), visual_consistency=doc['visual_consistency']) == doc
    assert not visual.evidence_for(doc, ['V1', 'P1'])
    view = visual.evidence_for(doc, ['V4'])['visual_consistency']
    group, = view['groups']
    assert [x['id'] for x in group['positions']] == ['V2', 'V4']
    assert group['literals']['0.01'] == dict(rules=['V4-1'], clauses=[])
    assert group['literals']['0.1'] == dict(rules=['V2-1', 'V4-1'], clauses=['P1'])
    assert '图中第三个按钮' in str(group) and 'V1-1' not in str(group)
    assert all(t in view['guidance'] for t in ('原图', '正文', '逐项', '待确认'))
    assert 'image_url' not in str(view) and 'base64' not in str(view)


def test_equal_caption_is_not_an_image_key_and_groups_are_disjoint():
    content, _, manifest = material(1, 2, 1, 2)
    rows = [rule('V1', '仅蓝色'), rule('V3', '仅绿色'), rule('V4', '另一组')]
    doc = json.loads(visual.with_evidence(content, manifest, rows)[0]['text'])
    view = visual.evidence_for(doc, ['V3'])
    assert '仅蓝色' in str(view) and '仅绿色' in str(view) and '另一组' not in str(view)
    assert len(visual.evidence_for(doc, ['V1','V2'])['visual_consistency']['groups']) == 2


def test_same_readings_still_have_independent_positions():
    content, _, manifest = material()
    rules = [rule('V2', '提示后返回'), rule('V4', '提示后返回')]
    doc = json.loads(visual.with_evidence(content, manifest, rules)[0]['text'])
    g, = doc['visual_consistency']['groups']
    assert len(g['positions']) == 2
    assert 'V2-1' in str(g) and 'V4-1' in str(g)
    assert not g.get('literals')


def test_no_duplicate_does_not_even_parse_image_blocks():
    content = [block({}), dict(type='text', text='irrelevant'), {}]
    one = {'V1': dict(kind='prototype', sha256='a'*64)}
    assert visual.with_evidence(content, one, []) is content
    assert visual.inventory_aliases({'V1': content[1:]}, one) == {}


def test_same_table_heading_keeps_ambiguous_rows_and_excludes_confirmation_from_original():
    content, _, manifest = material()
    doc = json.loads(content[0]['text'])
    doc['clauses'].extend([dict(id='P3', text='【PRD 文档表格 · 手动 第 2 行】另一表 ｜ 0.11'),
                           dict(id='P4', text='【补充确认】0.01'),
                           dict(id='P5', text='文档 P1.01，订正为 -0.01')])
    content[0] = block(doc)
    rules = [rule('V2', '数值 0.01'), rule('V4', '数值 -0.01')]
    value = visual.with_evidence(content, manifest, rules)
    view, = json.loads(value[0]['text'])['visual_consistency']['groups']
    assert [p['table_candidates'] for p in view['positions']] == [['P1', 'P3'], ['P2']]
    assert view['literals']['0.01']['clauses'] == []
    assert view['literals']['-0.01']['clauses'] == ['P5']


def test_mixed_figma_and_embedded_uses_only_prd_inputs():
    content, images, manifest = material(7, 7, 7)
    content[1] = block(dict(id='V1', caption='画板'))
    images['V1'] = (content[1], content[2])
    assert visual.inventory_aliases(images, manifest) == {'V3': 'V2'}
    doc = json.loads(visual.with_evidence(content, manifest, [rule('V1','画板说明')])[0]['text'])
    assert '画板' not in str(doc['visual_consistency'])


def test_real_platform_input_reuses_identical_file_bytes(tmp_path):
    from task_server.services import requirement_design_model as model
    png = b'\x89PNG\r\n\x1a\nexample'
    source = dict(title='设备操作', app='demo', version='next', clauses=[], prototypes=[])
    for n in (1,2):
        path = tmp_path / f'pic-{n}.png'
        path.write_bytes(png)
        source['prototypes'].append(dict(id=f'V{n}',file=path.name,sha256=hashlib.sha256(png).hexdigest(),
                                         kind='prd_image', caption=f'位置{n}'))
    content, manifest, original_hash = model._input(source, tmp_path)
    rows = [rule('V1', '一级提示'), rule('V2', '二级提示')]
    doc = json.loads(visual.with_evidence(content, manifest, rows)[0]['text'])
    assert doc['visual_consistency']['groups'][0]['positions'] == [
        dict(id='V1',caption='位置1'), dict(id='V2',caption='位置2')]
    assert model._input(source, tmp_path) == (content, manifest, original_hash)


@pytest.mark.parametrize('primary', ['visible', 'reference', 'context'])
def test_real_inventory_path_preserves_each_source_and_rereads_nonportable_observations(monkeypatch, primary):
    from task_server.services import requirement_design_model as model

    content, _, manifest = material()
    reads = []

    def inventory(engine, blocks, *, system_prompt):
        doc = json.loads(blocks[0]['text'])
        outputs = [dict(id=c['id'], kind='text', rules=[c['text']]) for c in doc['clauses']]
        for label in blocks[1::2]:
            ref = json.loads(label['text'])['id']
            reads.append(ref)
            if ref == 'V2':
                group, = doc['visual_consistency']['groups']
                assert [p['id'] for p in group['positions']] == ['V2', 'V4']
                if primary == 'reference':
                    outputs.append(dict(id=ref, kind='reference', rules=[], reference_note='仅原型参考'))
                    continue
                if primary == 'context':
                    outputs.append(dict(id=ref, kind='ui', rules=['见 V2 上的表格']))
                    continue
            outputs.append(dict(id=ref, kind='ui', rules=['每次 0.1 mm']))
        return dict(sources=outputs), {}, 'offline-inventory'

    monkeypatch.setattr(model, '_request_model', inventory)
    rules, refs = model._inventory_embedded_prd('offline', content, manifest)
    assert reads == (['V1', 'V2', 'V3'] if primary == 'visible' else ['V1', 'V2', 'V3', 'V4'])
    assert {row['source'] for row in rules+refs} == set(manifest)
    assert [(r['id'], r['text']) for r in rules if r['source'] == 'V4'] == [('V4-1', '每次 0.1 mm')]
    if primary == 'reference':
        assert 'V2' in {r['source'] for r in refs}


def test_real_audit_gets_image_context_without_rewriting_its_inventory(monkeypatch):
    from task_server.services import requirement_design_model as model

    content, _, manifest = material()
    rules = [rule('V2', '按钮上标注 0.1'), rule('V4', '按钮上标注 0.01')]
    old = deepcopy(rules)
    read = visual.with_evidence(content, manifest, rules)
    cases = [dict(id='C1', title='查图', precondition='已打开', steps=['读数'], expected='待确认', source_refs=['V2'])]
    seen = []

    def audit(engine, blocks, *, system_prompt):
        group, = json.loads(blocks[0]['text'])['visual_consistency']['groups']
        assert set(group['literals']) == {'0.1', '0.01'}
        body = json.loads(blocks[-1]['text'])
        assert body['rules'] == old
        seen.extend(body['review_template']['coverage'])
        return dict(coverage={'V2-1': [], 'V4-1': []}, unsupported={}), {}, 'offline-review'

    monkeypatch.setattr(model, '_request_model', audit)
    matches, _, _ = model._review_rule_groups('offline', read, '核对', rules, cases, [])
    assert seen == ['V2-1', 'V4-1'] and matches == {'V2-1': [], 'V4-1': []}
    assert old == rules


@pytest.mark.parametrize('error',['none','identical_order','replay','other','unknown','too_few'])
def test_recheck_numbers_is_blind_and_never_infers_coverage(monkeypatch,error):
    from task_server.services import requirement_design_model as m
    content,_,manifest=material()
    rules=[rule('V2','步长(mm) 0.5/1/2'),rule('V4','步长(mm) 0.5/1/1，需核对')]
    original=visual.with_evidence(content,manifest,rules)
    calls=[]
    def fake(engine,blocks,system_prompt):
        assert '0.5' not in system_prompt+str(blocks[-1])
        calls.append(1)
        vals=['0.5','1','2'] if error!='other' else ['1','2','3']
        if len(calls)==2 and error!='identical_order':
            vals.reverse()
        if error=='unknown':
            return {},{},'r'
        return dict(field='步长',unit='mm',values=vals),{},('same' if error=='replay' else str(len(calls)))
    monkeypatch.setattr(m,'_call',fake)
    doc,log=visual.reread_conflicts('offline',original,manifest,1 if error=='too_few' else 2)
    visible=json.loads(doc[0]['text'])['visual_consistency']['groups'][0]
    assert ('checked_display' in visible)==(error=='none')
    assert len(calls)<=2
    assert 'checked_display' not in json.loads(original[0]['text'])['visual_consistency']['groups'][0]
    assert '需核对' in rules[1]['text']
