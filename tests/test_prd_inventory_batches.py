"""The model must account for all sources, including when one answer omits a source."""
import json
import pytest

from task_server.services import requirement_design_model as m

HEADER = '【PRD 文档表格 · 七、需求详情 第 1 行】模块 ｜ 需求详情 ｜ 图示'


def material(texts, pictures=0):
    clauses = [dict(id=f'P{i}', text=t) for i, t in enumerate(texts, 1)]
    content = [{'type':'text', 'text':json.dumps(dict(clauses=clauses, title='需求', version='2', app='app'))}]
    manifest = {c['id']: dict(kind='clause') for c in clauses}
    for i in range(1, pictures+1):
        vid = f'V{i}'
        manifest[vid] = dict(kind='prototype')
        content += [dict(type='text', text=json.dumps(dict(id=vid,kind='prd_image',caption='说明'))),
                    dict(type='image_url', image_url={'url':vid})]
    return content, manifest


def responses(monkeypatch, change=lambda n, rows: rows):
    calls = []
    def fake(model, content, *, system_prompt):
        doc = json.loads(content[0]['text'])
        ids = [c['id'] for c in doc['clauses']]
        for lab, pix in zip(content[1::2], content[2::2]):
            item = json.loads(lab['text'])
            assert item['id'] == pix['image_url']['url']
            assert 'kind' not in item
            ids.append(item['id'])
        assert all(i in system_prompt for i in ids)
        calls.append(ids)
        rows = [dict(id=i, kind='text' if i[0]=='P' else 'ui', rules=['规则'+i]) for i in ids]
        return dict(sources=change(len(calls), rows)), {}, 'r'
    monkeypatch.setattr(m, '_call', fake)
    return calls


def extract(texts, n=0):
    return m._inventory_embedded_prd('offline', *material(texts, n))


def test_exact_header_is_a_reference_open_question_keeps_its_id(monkeypatch):
    calls = responses(monkeypatch)
    rules, refs = extract([HEADER, '是否只推送给 EPONE 和 EP7？', '成功满 5 款发放'], 10)
    assert [r['source'] for r in refs] == ['P1'] and '表头' in refs[0]['text']
    expected = ['P2','P3'] + [f'V{i}' for i in range(1,11)]
    assert [r['source'] for r in rules] == expected
    assert sum(calls, []) == expected
    assert max(sum(s.startswith('V') for s in turn) for turn in calls) <= 4


def test_long_text_is_bounded_no_source_lost(monkeypatch):
    calls = responses(monkeypatch)
    rules, refs = extract(['完整业务'+str(i)+'甲'*810 for i in range(37)], 12)
    assert len(rules) == len(set(r['source'] for r in rules)) == 49 and not refs
    assert len(calls)>3 and max(len(c) for c in calls)<=8


def test_retry_only_missing_material_keeps_order(monkeypatch):
    calls = responses(monkeypatch, lambda n,r: r[1:] if n==1 else r)
    rules, _ = extract(['一','二','三'], 1)
    assert calls == [['P1','P2','P3','V1'], ['P1']]
    assert [r['source'] for r in rules] == calls[0]


def test_repeated_unreadable_and_unexpected_answer_still_block(monkeypatch):
    for answer in (lambda n, r: [], lambda n,r: [dict(id='P7',kind='text',rules=['无关'])]):
        calls = responses(monkeypatch, answer)
        with pytest.raises(ValueError, match='inventory'):
            extract(['五款解锁'])
        assert len(calls)<=2


def test_cross_source_or_duplicate_cannot_be_silently_accepted(monkeypatch):
    calls = responses(monkeypatch, lambda n,r:r+[r[0]])
    with pytest.raises(ValueError):
        extract(['五款解锁'])
    assert len(calls)<=2
