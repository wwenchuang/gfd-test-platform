"""Only complete, uniquely aligned plain paragraphs can reuse a table as evidence."""
from copy import deepcopy
import pytest

from task_server.services import requirement_coverage as coverage


def cells(count=6):
    return [[f'异常{n:02d}', f'当设备{n}持续离线时，提示“连接已断开”。',
             '', f'等待{n}秒，点击重新连接，不得自动跳转。'] for n in range(1, count + 1)]


def rows(data, offset=1):
    return '\n'.join(f'【PRD 文档表格 · 异常处理 第 {n} 行】' + ' ｜ '.join(row)
                     for n, row in enumerate(data, offset))


def plain(data):
    return '\n'.join(cell for row in data for cell in row if cell)


def doc(*parts):
    # Retain ordinary prose and enough clauses to exercise only the large-document path.
    return [{'id': f'P{n}', 'text': value} for n, value in enumerate(
        [*parts, *[f'非表格的普通规则，第{n}项。' for n in range(20)]], 1)]


def test_ordered_nonempty_cells_with_ordinary_whitespace_keep_explicit_sources():
    data = cells()
    original = plain(data).replace('\n', '  \r\n\r\n  ')
    clauses = doc(original, rows(data[:3]), rows(data[3:], 4))
    before = deepcopy(clauses)
    result = coverage.prd_duplicate_plain_refs(clauses)
    assert list(result) == ['P1'] and 'P2' in result['P1'] and 'P3' in result['P1']
    assert clauses == before


def test_900_char_boundary_between_cells_must_be_supported_by_adjacent_plain_sources():
    data = cells(15)
    items = plain(data).splitlines()
    chunks = ['\n'.join(items[:22]), '\n'.join(items[22:])]
    clauses = doc(*chunks, rows(data[:8]), rows(data[8:], 9))
    result = coverage.prd_duplicate_plain_refs(clauses)
    assert list(result) == ['P1', 'P2']
    assert 'P3' in result['P1'] and 'P3' in result['P2'] and 'P4' in result['P2']
    assert not coverage.prd_duplicate_plain_refs(doc(chunks[0], rows(data)))
    assert not coverage.prd_duplicate_plain_refs(doc(chunks[1], rows(data)))


@pytest.mark.parametrize('change', [
    lambda lines: lines + ['支付后才能兑换。'],
    lambda lines: ['请注意：'] + lines,
    lambda lines: lines[:-1],
    lambda lines: lines[:6] + lines[7:],
    lambda lines: lines[:6] + [lines[6].replace('03', '33')] + lines[7:],
    lambda lines: [s.replace('不得', '允许') for s in lines],
    lambda lines: [s.replace('。', '!') for s in lines],
    lambda lines: list(reversed(lines)),
    lambda lines: [lines[0] + lines[1]] + lines[2:],
])
def test_partial_reordered_changed_or_joined_cells_are_never_credited(change):
    data = cells()
    changed = '\n'.join(change(plain(data).splitlines()))
    assert coverage.prd_duplicate_plain_refs(doc(changed, rows(data))) == {}


def test_short_material_and_unstructured_evidence_do_not_qualify():
    data = cells()
    assert not coverage.prd_duplicate_plain_refs(doc(plain(data), rows(data))[:2])
    assert not coverage.prd_duplicate_plain_refs(doc(plain(data[:1]), rows(data)))
    assert not coverage.prd_duplicate_plain_refs(doc(plain(data).replace('\n', ''), rows(data)))
    assert not coverage.prd_duplicate_plain_refs(doc(plain(data), rows(data).replace('文档表格', '内嵌电子表格')))
    assert not coverage.prd_duplicate_plain_refs(doc(plain(data), rows(data).replace('第 3 行', '第 9 行')))
    assert not coverage.prd_duplicate_plain_refs(doc(plain(data), rows(data).replace('第 3 行', '第 2 行')))
    assert not coverage.prd_duplicate_plain_refs(doc(plain(data), rows(data).replace(' ｜ ', ' | ')))


def test_one_table_span_cannot_justify_two_paragraphs_or_an_ambiguous_match():
    data = cells()
    assert not coverage.prd_duplicate_plain_refs(doc(plain(data), plain(data), rows(data)))
    assert not coverage.prd_duplicate_plain_refs(doc(plain(data), rows(data), rows(data)))
    assert not coverage.prd_duplicate_plain_refs(doc(plain(data[:4]), plain(data[2:]), rows(data)))
    assert not coverage.prd_duplicate_plain_refs(doc(plain(data), rows(data[:3]), '插入说明', rows(data[3:], 4)))


def test_repeated_text_inside_one_valid_rule_does_not_mask_a_missing_copy():
    data = cells()
    data[2] = data[1]
    assert list(coverage.prd_duplicate_plain_refs(doc(plain(data), rows(data)))) == ['P1']
    assert not coverage.prd_duplicate_plain_refs(doc(plain(data[:2] + data[3:]), rows(data)))


def test_invalid_ids_and_mixed_table_text_are_not_automatically_accepted():
    data = cells()
    clauses = doc(plain(data), rows(data))
    clauses[1]['id'] = clauses[0]['id']
    assert not coverage.prd_duplicate_plain_refs(clauses)
    assert not coverage.prd_duplicate_plain_refs(doc(plain(data), rows(data) + '\n另有说明。'))
