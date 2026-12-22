"""Only an exact structured mirror can join a heading with the next clause."""
from copy import deepcopy
import json

import pytest

from task_server.services import requirement_design_model as model
from task_server.services import requirement_focused_retry as focus


def data():
    lines = ['相同一级纵向合并，按序排列', '一级分类\n二级分类\n上报原文/判断条件\n处理建议\n订单问题\n状态异常',
             'Order state mismatch\n核对订单\n收件人缺失', 'Address missing\n编辑地址',
             '【PRD 文档表格 · 汇总 第 1 行】一级分类 ｜ 二级分类 ｜ 上报原文/判断条件 ｜ 处理建议',
             '【PRD 文档表格 · 汇总 第 2 行】订单问题 ｜ 状态异常 ｜ Order state mismatch ｜ 核对订单',
             '【PRD 文档表格 · 汇总 第 3 行】 ｜ 收件人缺失 ｜ Address missing ｜ 编辑地址']
    return [dict(id=f'P{i}', text=t) for i, t in enumerate(lines, 1)]


def test_split_locations_follow_the_table_not_the_nearest_row():
    clauses = data()
    frozen = deepcopy(clauses)
    got = focus.mapping_context({'clauses': clauses}, {'P3'})
    assert [(r['row'], r['title_source'], r['condition_source'], r['table_source'])
            for r in got['split_rows']] == [(2, 'P2', 'P3', 'P6'), (3, 'P3', 'P4', 'P7')]
    assert got['split_rows'][1]['title'] == '收件人缺失'
    assert got['split_rows'][1]['condition'] == 'Address missing'
    assert clauses == frozen
    assert 'split_rows' not in focus.mapping_context({'clauses': clauses}, {'P1'})


@pytest.mark.parametrize('change', ['fragment', 'wrong', 'order', 'gap', 'different', 'missing', 'header'])
def test_no_cross_reference_for_ambiguous_or_unverified_lines(change):
    clauses = data()
    if change == 'fragment':
        clauses[1]['text'] += '\nOrder'
        clauses[2]['text'] = clauses[2]['text'].removeprefix('Order ')
    elif change == 'wrong':
        clauses[2]['text'] = clauses[2]['text'].replace('mismatch', 'unknown')
    elif change == 'order':
        clauses[1], clauses[2] = clauses[2], clauses[1]
    elif change == 'gap':
        clauses[2]['id'] = 'P30'
    elif change == 'different':
        clauses[-1]['text'] += '错误'
    elif change == 'missing':
        clauses.pop(5)
    else:
        clauses[0]['text'] = '按序排列'
    assert 'split_rows' not in focus.mapping_context({'clauses': clauses}, {'P2'})


def test_inventory_page_and_retry_get_locators_without_new_source_ids(monkeypatch):
    doc = dict(title='检查', app='demo', version='1', clauses=data())
    manifest = {r['id']:dict(kind='clause') for r in doc['clauses']}
    requests = []
    def call(engine, blocks, *, system_prompt):
        req = json.loads(blocks[0]['text'])
        requests.append(req)
        if any(c['id']=='P2' for c in req['clauses']):
            assert req['split_rows'][0]['table_source']=='P6'
            assert 'split_rows' in system_prompt
        return dict(sources=[dict(id=c['id'],kind='text',rules=['按原文复核'])
                             for c in req['clauses'] if c['id']!='P2' or len(requests)>1]), {}, 'offline'
    monkeypatch.setattr(model, '_call', call)
    original = deepcopy(doc)
    result, refs = model._inventory_pages('offline', [dict(type='text',text=json.dumps(doc))], manifest, '')
    assert doc == original and {r['source'] for r in result+refs} == set(manifest)
    assert any([c['id'] for c in q['clauses']]==['P2'] for q in requests)
