"""Keep real wording separately auditable without testing document layout as a feature."""
import json
from task_server.services import requirement_coverage as cover, requirement_design_model as model


def test_business_lines_stay_and_table_copy_has_an_explicit_destination():
    docs = [dict(id='P1', text='活动方案\n一、活动玩法\n成功 5 次后显示弹窗。\nimage.png\n展示\n只出现一次\n其他机型是否可见？'),
            dict(id='P2', text='【PRD 文档表格 · 需求内容 第 2 行】展示 ｜ 只出现一次 ｜ ')]
    data, trace = cover.prd_review_text(docs, '活动方案', 1)
    assert '其他机型是否可见？' in data[0]['text'] and '成功 5 次后显示弹窗' in data[0]['text']
    assert 'image.png' not in data[0]['text']
    assert '只出现一次' not in data[0]['text'] and data[1]==docs[1]
    assert trace['P1.5']==trace['P1.6']=='P2.1'
    assert 'image.png' in docs[0]['text']


def test_badge_names_and_other_prose_are_not_silently_dropped():
    text = '一、超过次数后禁止进入\n展示\n图片.jpg\nimage.png\n打开图后退出'
    data, notes = cover.prd_review_text([dict(id='P1', text=text)],'活动',0)
    assert data[0]['text']==text and not notes


def test_symbol_only_table_tail_is_not_a_new_rule():
    row = '【PRD 文档表格 · 需求详情 第 4 行】条件 ｜ 点击查看。再次点击退出。 ｜'
    assert cover.source_units(row) == ['条件 ｜ 点击查看', '再次点击退出']
    assert cover.source_units('A。｜') == ['A','｜']


def test_extract_keeps_material_scope_and_rereads_bad_empty_item(monkeypatch):
    from test_prd_inventory_batches import material
    content, manifest = material(['一', '二', '三'],1)
    extra = dict(type='text',text='已核实的范围说明')
    calls = []
    def answer(model, content, **kwargs):
        assert content[-1] == extra
        ids = [c['id'] for c in json.loads(content[0]['text'])['clauses']]
        if not calls:
            ids.append('V1')
        calls.append(ids)
        return dict(sources=[dict(id=i,kind='ui' if i=='V1' else 'text',
            rules=['  ' if i=='P2' and len(calls)==1 else '规则']) for i in ids]), {}, ''
    monkeypatch.setattr(model, '_call',answer)
    rules, _ = model._inventory_embedded_prd('offline',content+[extra],manifest)
    assert calls == [['P1','P2','P3','V1'],['P2']] and len(rules)==4
