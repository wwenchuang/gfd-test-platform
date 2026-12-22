"""Keep each packed Feishu row independently addressable in the source audit."""
import json

import pytest

from task_server.services import requirement_coverage as coverage, requirement_design_model as model


def row(index, body, section='正文', kind='文档表格'):
    return f'【PRD {kind} · {section} 第 {index} 行】{body}'


@pytest.mark.parametrize('prefix', ['', '【飞书需求文档】', '  '])
def test_packed_rows_preserve_each_label_blank_cells_and_multiline_content(prefix):
    rows = [
        row(2, '设备离线 ｜  ｜ 异常；不能操作。\n再次连接后恢复'),
        row(5, '缺料 ｜ 展示提示，检查版本 2.0.8', kind='内嵌电子表格'),
        row(1, '缺料 ｜ 展示提示，检查版本 2.0.8', section='其他机型'),
        row(2, '未分类'),
    ]
    text = prefix + '\r\n'.join(rows)
    assert coverage.source_units(text) == rows


def test_legacy_single_row_and_non_tabular_inventory_are_unchanged():
    assert coverage.source_units(row(1, '低温 ｜ 展示 ｜ 引导')) == ['低温 ｜ 展示 ｜ 引导']
    assert coverage.source_units(row(2, '低温 ｜ 展示')) == []
    assert coverage.source_units('型号 2.0.8；范围 0.5 至 1.5。') == ['型号 2.0.8', '范围 0.5 至 1.5']
    assert not coverage.table_row('需求中提到文档表格')


def test_distinct_rows_do_not_inherit_identical_body_or_cross_source_evidence(monkeypatch):
    body = '缺料 ｜ 告警 ｜ 执行暂停'
    rows = [row(3, body), row(4, body), row(3, body, section='其他机型')]
    clauses = [dict(id='P17', text='\n'.join(rows)), dict(id='P18', text='\n'.join(rows[:2]))]
    rules = [dict(id=ref+'-1', source=ref, text=body, kind='text', domain='app') for ref in ['P17', 'P18']]
    captured = []

    def review(_, content, **kwargs):
        captured.append(json.loads(content[0]['text']))
        return {'links': {'P17.1':['P17-1'], 'P17.2':['P18-1'], 'P17.3':'uncertain',
                          'P18.1':['P18-1'], 'P18.2':['P18-1']}}, {}, 'review'

    monkeypatch.setattr(model, '_call', review)
    _, receipt = model._reconcile_prd_sources('offline', clauses, rules)
    assert receipt['checked'] == 5 and receipt['completed'] is False
    assert receipt['pending'] == ['P17.2','P17.3']
    assert receipt['issues']['P17.2'] == 'invalid_reference'
    assert captured[0]['excerpts'] == dict(zip(['P17.1','P17.2','P17.3','P18.1','P18.2'], rows + rows[:2]))


def test_every_row_of_a_large_table_keeps_a_source_position_when_the_model_is_unavailable(monkeypatch):
    groups = []
    for size, cols in [(5,4),(3,2),(4,3),(82,7)]:
        for i in range(1, size+1):
            text = row(i, ' ｜ '.join([f'条件{i}'] + ['信息'*10]*(cols-1)))
            if groups and len(groups[-1]) + 1 + len(text) <= 900:
                groups[-1] += '\n' + text
            else:
                groups.append(text)
    clauses = [dict(id=f'P{n}', text=text) for n, text in enumerate(groups, 17)]
    rules = [dict(id=c['id']+'-1', source=c['id'], text='概述') for c in clauses]
    keys = [f"{c['id']}.{i}" for c in clauses for i in range(1, len(c['text'].splitlines())+1)]

    def unavailable(*args, **kwargs):
        raise TimeoutError

    monkeypatch.setattr(model, '_call', unavailable)
    _, receipt = model._reconcile_prd_sources('offline', clauses, rules)
    assert receipt['checked'] == 94 and receipt['pending'] == keys
    assert not receipt['completed']
