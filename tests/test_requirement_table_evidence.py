"""Inputs to the live PRD audit must retain primary evidence and aligned table context."""
import json

from task_server.services import requirement_design_model as model


def test_real_audit_sends_aligned_rows_and_keeps_original_evidence(monkeypatch):
    sent = []
    clauses = [{'id': 'P11', 'text': '合并单元格，上级分类不跨表继承'}]
    original = [dict(type='text', text=json.dumps(dict(clauses=clauses))),
                dict(type='image_url', image_url={'url': 'example'})]
    rows = [dict(rows=[dict(row=3, source='P11', body_sources=[], level1='类别', level1_source='P10', level1_row=2, level2='标题', advice='')])]
    def context(source):
        assert source == clauses
        return rows
    def call(_, content, system_prompt):
        assert content[:-1] == original
        body = json.loads(content[-1]['text'])
        sent.append((body.get('table_context'),system_prompt))
        return {'coverage': dict.fromkeys(body['review_template']['coverage'], []), 'unsupported': {}}, {}, 'r'
    monkeypatch.setattr(model, '_call', call)
    monkeypatch.setattr(model, 'review_table_context', context)
    rules = [dict(id=f'{k}-{i}', source=k, text='核对实际处理') for k in ('P11','V2') for i in range(45)]
    cases = [dict(id='C1', source_refs=['P11', 'V2'])]
    links, _, _ = model._review_rule_groups('offline', original, '审计', rules, cases, [])
    assert len(sent) == 2 and sent[0][0] == rows and 'level1_source' in sent[0][1]
    assert sent[1][0] is None and 'level1_source' not in sent[1][1]
    assert len(links)==90 and not any(links.values())


def test_table_row_from_visible_case_needs_a_matching_source():
    raw = [dict(rows=[dict(row=i, source='P'+str(i), body_sources=[]) for i in (2,3,4,5,6)])]
    cases = [dict(steps=['核对总表第 3 行及第 4 行'], source_refs=['P3']),
             dict(steps=['确认第 5 行'], source_refs=['P4'])]
    view = model._table_review_slice(raw, {'P2'}, cases)
    assert [r['row'] for r in view[0]['rows']] == [2,3]
    assert len(raw[0]['rows']) == 5
    assert not model._table_review_slice(raw, {'V1'}, [])
