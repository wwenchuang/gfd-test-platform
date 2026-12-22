"""Plain Feishu rows may refer to an exact, unique structured source. Nothing else is retired."""
from copy import deepcopy

import pytest

from task_server.services import requirement_coverage as coverage


def row(*cells, number=1):
    return f'【PRD 文档表格 · 需求内容 第 {number} 行】' + ' ｜ '.join(cells)


def doc(*parts):
    return [dict(id=f'P{index}', text=text) for index, text in enumerate(parts, 1)]


def match(*parts):
    return coverage.prd_plain_row_matches(doc(*parts))


def test_full_cells_cross_adjacent_clauses_and_preserve_line_numbers():
    clauses = doc('需求说明\n设备异常\n【飞书需求文档】设备异常\r\n  无法连接  ',
                  '【飞书需求文档】 请重试\nimage.png\n\n恢复\n其他说明',
                  '【飞书需求文档】' + row('状态', '动作') + '\n' +
                  row('设备异常', '', '无法连接  \t请重试', '恢复', '', number=2))
    before = deepcopy(clauses)
    assert coverage.prd_plain_row_matches(clauses) == {
        ('P1', 3): ('P3', 2), ('P1', 4): ('P3', 2), ('P2', 1): ('P3', 2), ('P2', 4): ('P3', 2)}
    assert clauses == before


def test_multiple_unique_rows_keep_only_whole_matches_and_leave_unrelated_lines():
    assert match('正文\n条件1\n操作\n条件2\n操作\n操作', row('条件1', '操作') + '\n' +
                 row('条件2', '操作', number=2)) == {
        ('P1', 2): ('P2', 1), ('P1', 3): ('P2', 1),
        ('P1', 4): ('P2', 2), ('P1', 5): ('P2', 2)}


@pytest.mark.parametrize('raw', ['断网', '断网 后重试', '断网\n后重试失败', '发生断网\n后重试',
                                  '后重试\n断网', '断网\n备注\n后重试', '断网\nimage.png 预览\n后重试',
                                  '断网\n其他.png\n后重试', '断网\n后重试。', '断网\n后重试\n断网\n后重试'])
def test_no_substrings_skipped_notes_joined_cells_or_duplicate_plain_rows(raw):
    assert not match(raw, row('断网', '后重试'))


@pytest.mark.parametrize('table', [row('A', 'B').replace('文档表格', '内嵌电子表格'),
                                  row('A', 'B').replace(' ｜ ', '｜'), row('A', 'B').replace('｜', '|'),
                                  row('A B', ''), row('', 'A B', ''), row('A', 'B', 'C'),
                                  row('A', 'B')+'\n'+row('A', 'B', number=2)])
def test_only_distinct_full_document_rows_with_two_nonempty_cells(table):
    assert not match('A\nB', table)


def test_cell_boundaries_and_ambiguity_are_strict():
    assert not match('A B\nC', row('A', 'B C'))
    assert not match('A\nB\nC', row('A B', 'C')+'\n'+row('A', 'B C', number=2))
    assert not match('A\nB\nC', row('A', 'B')+'\n'+row('B', 'C', number=2))
    assert not match('A\nB\nC\nD', row('C', 'D')+'\n'+row('A', 'B', number=2))
    assert not match('A\nB', row('A', 'B'), row('A', 'B'))
    assert not match('A', row('标记', '隔断'), 'B', row('A', 'B'))
    assert not match('A\nB', row('A', 'B', number=2)+'\n'+row('A', 'B', number=1))


@pytest.mark.parametrize('gap', ['P1', 'P3', 'P4', 'V2', None])
def test_invalid_or_discontinuous_plain_ids_cannot_bridge_sources(gap):
    clauses = doc('A', 'B', row('A', 'B'))
    clauses[1]['id'] = gap
    assert not coverage.prd_plain_row_matches(clauses)


def test_long_material_and_repeated_raw_tokens_do_not_overclaim():
    parts = ['A\n' * 449] * 50 + [row('A', 'A', 'A', 'A')] * 50
    assert not match(*parts)
    assert not match(*parts, row('A','B'))
