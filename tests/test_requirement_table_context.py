"""Structured evidence must not change the source or promote a case."""
from copy import deepcopy

import pytest

from task_server.services.requirement_table_context import review_table_context


def row(index, *fields):
    return f'【PRD 文档表格 · 分级总表 第 {index} 行】' + ' ｜ '.join(fields)


HEAD = ('一级异常（红框）', '二级异常（蓝框）', '研发上报原文／判断条件', '研发文档文字描述', '解决方式 @研发', '是否可自行解决')
A = ('文件异常', '保存失败', 'save failed', '保存未完成', '重新提交', '')
B = ('', '读取失败', 'read failed', '文件不可读', '检查文件 更换文件', '')
C = ('准备异常', '准备中断', 'interrupted', '准备未完成', '', '')
RULE = '总表按一级合并单元格：相同一级纵向合并，组内按研发文档顺序排列'


def sample():
    return [dict(id='P1', text=RULE),
            dict(id='P2', text='\n'.join([row(1, *HEAD), row(2, *A)])),
            dict(id='P3', text='\n'.join([row(3, *B), row(4, *C)]))]


def test_cross_paragraph_merge_preserves_column_and_explicit_origin():
    clauses = sample()
    untouched = deepcopy(clauses)
    table, = review_table_context(clauses, {'P3'})
    assert clauses == untouched
    assert table['header_source'] == 'P2' and table['merge_sources'] == ['P1']
    b, c = table['rows']
    assert (b['row'], b['source'], b['level1_row'], b['level1_source']) == (3, 'P3', 2, 'P2')
    assert (b['level1'], b['level2'], b['condition'], b['advice']) == ('文件异常', B[1], B[2], B[4])
    assert c['level1'] == '准备异常' and c['level1_row'] == 4 and c['advice'] == ''
    assert not review_table_context(clauses, {'V1'})


def test_raw_body_anchor_split_across_clauses_without_column_shift():
    clauses = sample()
    raw = '\n'.join(x for fields in (HEAD, A, B, C) for x in fields if x)
    before, after = raw.replace('检查文件 更换文件', '检查文件\n@某某更换文件').split('read failed')
    clauses[0]['text'] += '\n分级总表\n' + before + 'read failed'
    clauses.insert(1, dict(id='P9', text=after))
    table, = review_table_context(clauses, ['P9'])
    b, c = table['rows']
    assert b['body_sources'] == ['P1', 'P9'] and c['body_sources'] == ['P9']
    assert b['advice'] == B[4]
    clauses[1]['text'] = after.replace('更换文件', '不能更换文件')
    assert not review_table_context(clauses)


@pytest.mark.parametrize('changed', [
    '一级对象按章节合并', '一级不纵向合并', '相同一级纵向合并？',
    '取消相同一级纵向合并', RULE + '\n新版取消一级合并单元格。', '空白为无对应分类',
])
def test_no_inference_from_ambiguous_or_revoked_prose(changed):
    clauses = sample()
    clauses[0]['text'] = changed
    assert not review_table_context(clauses)


@pytest.mark.parametrize('changed', [
    row(4, *B), row(3, *B[1:]), row(3, *B) + ' ｜ 多一列', row(3, '', '', *B[2:]),
    row(3, '', B[1], '', *B[3:]), row(3, '其他', A[1], *B[2:]),
    row(3, *B).replace('读取失败', '读取｜失败'), row(3, *B).replace('分级总表', '另一表'),
])
def test_malformed_row_gap_or_ambiguous_parent_never_repaired(changed):
    clauses = sample()
    clauses[2]['text'] = changed + '\n' + row(4, *C)
    assert not review_table_context(clauses)


def test_multiple_tables_with_same_columns_or_no_parent_do_not_inherit():
    clauses = sample()
    assert not review_table_context(clauses + [dict(id='P4', text=row(1, *HEAD).replace('分级总表', '另一表'))])
    clauses[1]['text'] = row(1, *HEAD) + '\n' + row(2, *B)
    assert not review_table_context(clauses)


def test_plain_non_document_input_returns_no_context():
    for bad in ([], None, [1], [{}], sample() * 2, [dict(id='P1', text='一级 ｜ 二级 ｜ 解决方式')]):
        assert review_table_context(bad) == []
