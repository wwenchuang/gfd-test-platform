"""Large Feishu documents must be read completely or fail without a partial receipt."""
from urllib.parse import parse_qs, urlsplit

import pytest

from task_server.services import feishu_wiki_acceptance as wiki


def page_reader(blocks, requests):
    cursor = None

    def get(path):
        nonlocal cursor
        if path.endswith('raw_content'):
            return {'data': {'content': '设备异常\n保留正文与每个表格单元格'}}
        query = parse_qs(urlsplit(path).query, strict_parsing=True)
        assert query.get('page_token', [None]) == [cursor]
        size = int(query['page_size'][0])
        assert size <= 100
        offset = len(requests) * size
        requests.append(offset)
        items = blocks[offset:offset + size]
        more = offset + size < len(blocks)
        cursor = ('a+' + str(offset) + '&/=').ljust(275 if not offset else 298, 'u') if more else None
        return {'data': {'has_more': more, 'page_token': cursor, 'items': items}}
    return get


def large_document(rows=51):
    root = {'block_id': 'root', 'block_type': 1, 'children': []}
    blocks = [root]
    for index in range(4):
        table = {'block_id': f't{index}', 'block_type': 31,
                 'table': {'property': {'column_size': 3}}, 'children': []}
        root['children'].append(table['block_id'])
        blocks.append(table)
        for n in range(rows * 3):
            name = f'R{index}-{n:03d}'
            table['children'].append(name)
            blocks.append({'block_id': name, 'block_type': 32, 'children': [name + 'text']})
            blocks.append({'block_id': name + 'text', 'block_type': 2, 'text': {
                'elements': [{'text_run': {'content': name}}]}})
    for i in range(7):
        root['children'].append(f'image{i}')
        blocks.append({'block_id': f'image{i}', 'block_type': 27, 'image': {'token': f'Img{i}'}})
    while len(blocks) < 1446:
        name = f'p{len(blocks)}'
        root['children'].append(name)
        blocks.append({'block_id': name, 'block_type': 2})
    return blocks


def test_realistic_paging_and_four_tables_fit_without_dropping_cells(monkeypatch):
    calls = []
    blocks = large_document()
    assert len(blocks) == 1446
    monkeypatch.setattr(wiki, '_document', lambda link: ('Doc', page_reader(blocks, calls), str.encode))
    material = wiki.read_wiki_material('approved')
    assert calls == list(range(0, 1446, 100))
    assert material.clauses[0] == '设备异常\n保留正文与每个表格单元格'
    assert 1 < len(material.clauses) <= 20 and all(len(part) <= 900 for part in material.clauses)
    expected = [f'【PRD 文档表格 · 正文 第 {row + 1} 行】' + ' ｜ '.join(
        f'R{number}-{3 * row + col:03d}' for col in range(3)) for number in range(4) for row in range(51)]
    assert '\n'.join(material.clauses[1:]).splitlines() == expected
    assert [img.png for img in material.images] == [f'Img{n}'.encode() for n in range(7)]


def test_small_tables_keep_their_existing_fingerprints(monkeypatch):
    blocks = large_document(rows=1)
    monkeypatch.setattr(wiki, '_document', lambda link: ('Doc', page_reader(blocks[:1], []), str.encode))
    monkeypatch.setattr(wiki, '_blocks', lambda *args: {x['block_id']: x for x in blocks})
    assert len(wiki.read_wiki_material('approved').clauses) == 5


def test_oversized_material_is_blocked_without_slicing(monkeypatch):
    blocks = large_document()
    for block in blocks:
        if block.get('text'):
            block['text']['elements'][0]['text_run']['content'] += '禁止截断' * 45
    monkeypatch.setattr(wiki, '_document', lambda link: ('Doc', page_reader(blocks, []), str.encode))
    with pytest.raises(ValueError, match='^prd_document_size_limit$'):
        wiki.read_wiki_material('approved')


@pytest.mark.parametrize('token', [None, '', ' ', [], 'a\n', 'a\x00', 'a\x7f', 'a' * 4097])
def test_invalid_cursor_rejected_before_next_fetch(token):
    calls = []

    def get(path):
        calls.append(path)
        return {'data': {'items': [{'block_id': str(len(calls))}], 'has_more': True, 'page_token': token}}
    with pytest.raises(ValueError, match='^prd_document_blocks_invalid$'):
        wiki._blocks(get, 'Doc')
    assert len(calls) == 1


def test_distinct_cursors_at_limit_are_encoded_without_loss():
    token = 'x+&/=' + 'A' * 4091
    first = {'items': [{'block_id': 'a'}], 'has_more': True, 'page_token': token}

    def get(path):
        if 'page_token=' in path:
            assert parse_qs(urlsplit(path).query)['page_token'] == [token]
            return {'data': {'items': [{'block_id': 'b'}], 'has_more': False}}
        return {'data': first}
    assert list(wiki._blocks(get, 'Doc')) == ['a', 'b']


@pytest.mark.parametrize('repeated', ['cursor', 'block'])
def test_repeat_never_publishes_partial_document(repeated):
    pages = iter([
        {'items': [{'block_id': 'a'}], 'has_more': True, 'page_token': 'a' * 292},
        {'items': [{'block_id': 'a' if repeated == 'block' else 'b'}], 'has_more': True,
         'page_token': 'a' * 292 if repeated == 'cursor' else 'b'},
    ])
    with pytest.raises(ValueError, match='^prd_document_blocks_invalid$'):
        wiki._blocks(lambda path: {'data': next(pages)}, 'Doc')


def test_total_page_count_remains_bounded():
    calls = []
    with pytest.raises(ValueError, match='^prd_document_size_limit$'):
        wiki._blocks(page_reader([{'block_id': str(i)} for i in range(4001)], calls), 'Doc')
    assert len(calls) == 40


def test_total_bytes_remain_bounded_even_with_short_pages():
    calls = []

    def get(path):
        calls.append(path)
        index = str(len(calls))
        return {'data': {'items': [{'block_id': index, 'text': 'B' * 490000}],
                         'has_more': True, 'page_token': index}}
    with pytest.raises(ValueError, match='^prd_document_size_limit$'):
        wiki._blocks(get, 'Doc')
    assert len(calls) < 20


def test_long_raw_text_and_full_rows_survive_together(monkeypatch):
    blocks = large_document(rows=24)
    for block in blocks:
        if block.get('text'):
            block['text']['elements'][0]['text_run']['content'] += '消息内容' * 12
    raw = '\n'.join(f'需核对{n:04d}项' for n in range(1454))
    reader = page_reader(blocks, [])

    def get(path):
        if path.endswith('raw_content'):
            return {'data': {'content': raw}}
        return reader(path)
    monkeypatch.setattr(wiki, '_document', lambda link: ('Doc', get, str.encode))
    material = wiki.read_wiki_material('approved')
    assert 20 < len(material.clauses) <= 100 and all(len(x) <= 900 for x in material.clauses)
    assert '\n'.join(x for x in material.clauses if not x.startswith('【PRD')) == raw
    rows = '\n'.join(x for x in material.clauses if x.startswith('【PRD')).splitlines()
    assert len(rows) == 96 and all(row.count(' ｜ ') == 2 for row in rows)
    assert 'R3-071' in rows[-1]


def test_legacy_plain_text_reader_keeps_its_original_limit():
    with pytest.raises(ValueError, match='^prd_document_size_limit$'):
        wiki._clauses('长' * 18001)


def test_four_tables_of_different_widths_and_full_body_keep_all_rows(monkeypatch):
    # Same structure and sizes as the reported case. No real PRD content is needed.
    def lengths(total, count):
        return [total // count + int(i < total % count) for i in range(count)]

    body = '\n'.join(str(i).ljust(n, '文') for i, n in enumerate(lengths(14069 - 1453, 1454)))
    blocks = large_document()
    tables = [b for b in blocks if b['block_type'] == 31]
    cells = [b for b in blocks if b['block_type'] == 32]
    text = [b['text']['elements'][0]['text_run'] for b in blocks if b.get('text')]
    expected = []
    offset = 0
    for i, (cols, count, characters) in enumerate([(4, 5, 345), (2, 3, 114), (3, 4, 383), (7, 82, 14506)]):
        table = tables[i]
        table['table']['property']['column_size'] = cols
        table['children'] = [cell['block_id'] for cell in cells[offset:offset + count * cols]]
        row_lengths = lengths(characters, count) if i < 3 else [399] + lengths(characters - 399, count - 1)
        for number, width in enumerate(row_lengths, 1):
            row = []
            for length in lengths(width, cols):
                content = str(offset).ljust(length, '字')
                text[offset]['content'] = content
                row.append(content)
                offset += 1
            expected.append(f'【PRD 文档表格 · 正文 第 {number} 行】' + ' ｜ '.join(row))
    calls = []
    reader = page_reader(blocks, calls)

    def get(path):
        if path.endswith('raw_content'):
            return {'data': {'content': body}}
        return reader(path)

    monkeypatch.setattr(wiki, '_document', lambda link: ('Doc', get, str.encode))
    material = wiki.read_wiki_material('approved')
    assert len(body) == 14069 and offset == 612 and len(calls) == 15 and len(expected) == 94
    assert '\n'.join(material.clauses) == body + '\n' + '\n'.join(expected)
    assert all(len(part) <= 900 for part in material.clauses)
    assert 20 < len(material.clauses) <= 100 and len(material.images) == 7


@pytest.mark.parametrize('target', [900, 901])
def test_one_oversized_row_never_becomes_an_unlabelled_fragment(monkeypatch, target):
    blocks = large_document(rows=1)
    row = '【PRD 文档表格 · 正文 第 1 行】' + ' ｜ '.join(['R0-000', 'R0-001', 'R0-002'])
    first = next(block for block in blocks if block['block_id'] == 'R0-002text')
    first['text']['elements'][0]['text_run']['content'] += '字' * (target - len(row))
    monkeypatch.setattr(wiki, '_document', lambda link: ('Doc', page_reader(blocks, []), str.encode))
    if target > 900:
        with pytest.raises(ValueError, match='^prd_document_embedded_row_size_limit$'):
            wiki.read_wiki_material('approved')
    else:
        material = wiki.read_wiki_material('approved')
        assert len(material.clauses[1]) == 900 and material.clauses[1].startswith(row)
