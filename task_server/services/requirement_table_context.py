"""Read-only evidence for explicitly merged, two-level PRD document tables."""
import re


_ROW = re.compile(r'【PRD 文档表格 · ([^】\n]+?) 第 ([1-9]\d{0,5}) 行】(.*)')
_MERGE = re.compile(r'(?:^|[，。；：:｜])\s*(?:相同|同一)一级(?:异常|分类|类别)?纵向合并(?=[，。；]|$)')
_REVOKED = re.compile(r'(?:取消|撤销|不再|不应|禁止|是否|暂不|不按|无需|不要|不得).{0,12}合并|合并.{0,8}[?？]|'
                      r'空白.{0,5}(?:无|不|独立)|(?:一级|单元格).{0,6}(?:拆分|取消合并)')
_TRIGGER = {'条件', '触发条件', '判断条件', '上报原文/判断条件', '研发上报原文/判断条件'}
_ADVICE = {'解决方式', '解决方案', '处理建议', '处理方式', '建议操作'}
_MENTION = re.compile(r'(?:@[\u4e00-\u9fff]{2,3}(?<![不能未无禁止非勿须应否仅可])){1,4}')


def _schema(fields):
    titles = [value.split(' @', 1)[0].strip().replace('／', '/') for value in fields]
    if (len(titles) < 4 or not all(titles) or len(set(titles)) != len(titles)
            or not titles[0].startswith('一级') or not titles[1].startswith('二级')):
        return None
    trigger = [i for i, name in enumerate(titles) if name in _TRIGGER]
    advice = [i for i, name in enumerate(titles) if name in _ADVICE]
    if len(trigger) == len(advice) == 1:
        return trigger[0], advice[0]
    return None


def _mirror(plain, records):
    """Trace a second, flattened copy only when every cell matches in order."""
    parts = [''.join(''.join(fields).split()) for _, _, fields in records]
    full = ''.join(parts)
    lines = [(ref, ''.join(text.split())) for ref, text in plain]
    body = ''.join(text for _, text in lines)
    if parts[0] not in body:
        # A partial header is not an independent copy with known column order.
        prefix = ''.join(''.join(records[0][2][:2]).split())
        return None if prefix in body else [[] for _ in records]
    if body.count(parts[0]) != 1:
        return None
    skip = body.index(parts[0])
    offset = 0
    spans = []
    for ref, text in lines:
        if skip:
            used = min(skip, len(text))
            skip -= used
            text = text[used:]
        if not text:
            continue
        # Lark text exports may prefix a line with mentions absent from the
        # cell export. Match a unique, nonempty remainder; never drop prose.
        if text.startswith('@') and not full.startswith(text, offset):
            suffixes = [text[i:] for i in range(3, min(21, len(text)))
                        if _MENTION.fullmatch(text[:i]) and full.startswith(text[i:], offset)]
            if len(suffixes) != 1:
                return None
            text = suffixes[0]
        if not full.startswith(text, offset):
            return None
        spans.append((offset, offset + len(text), ref))
        offset += len(text)
    if offset != len(full):
        return None
    links, pos = [], 0
    for part in parts:
        end = pos + len(part)
        links.append(list(dict.fromkeys(ref for a, b, ref in spans if a < end and b > pos)))
        pos = end
    return links


def review_table_context(clauses, source_ids=None):
    """Return additional row evidence, never mutate materials or decide coverage.

    Only the explicit first-level vertical merge can fill a blank first cell.
    Never carry over any other column, including advice. Ambiguities leave the
    original clauses as the only source. Filter after validating the whole table.
    """
    if not isinstance(clauses, (tuple, list)) or not 1 <= len(clauses) <= 100:
        return []
    seen, tables, plain, merges = set(), {}, [], []
    for clause in clauses:
        if not isinstance(clause, dict):
            return []
        ref, text = clause.get('id'), clause.get('text')
        if (not isinstance(ref, str) or not re.fullmatch(r'P[1-9]\d*', ref) or ref in seen
                or not isinstance(text, str) or len(text) > 16000):
            return []
        seen.add(ref)
        for raw in text.splitlines():
            line = raw.strip().removeprefix('【飞书需求文档】')
            if _REVOKED.search(line):
                return []
            match = _ROW.fullmatch(line)
            if (not match or match[1] in {'版本管理', '变更记录'}) and _MERGE.search(line) and ref not in merges:
                merges.append(ref)
            if not match:
                if '【PRD 文档表格' in line:
                    return []
                plain.append((ref, line))
                continue
            title, number, cells = match.groups()
            if re.search(r'(?<=\S)｜|｜(?=\S)', cells):
                return []
            values = [s.strip() for s in cells.split('｜')]
            tables.setdefault(title, []).append((ref, int(number), values))
    targets = [(name, rows) for name, rows in tables.items() if _schema(rows[0][2])]
    if len(targets) != 1 or not merges:
        return []
    name, records = targets[0]
    header_ref, _, columns = records[0]
    trigger, advice = _schema(columns)
    for index, (_, number, values) in enumerate(records, 1):
        if number != index or len(values) != len(columns):
            return []
    links = _mirror(plain, records)
    if links is None:
        return []
    rows, parents, owners = [], set(), {}
    parent = parent_ref = parent_row = None
    selected = None if source_ids is None else set(source_ids)
    for (ref, number, fields), body in zip(records[1:], links[1:]):
        if fields[0]:
            parent = fields[0]
            if parent in parents:
                return []
            parents.add(parent)
            parent_ref, parent_row = ref, number
        second = fields[1]
        if (not parent or not second or not fields[trigger]
                or owners.setdefault(second, parent) != parent):
            return []
        if selected is not None and ref not in selected and selected.isdisjoint(body):
            continue
        extra = {key: value for i, (key, value) in enumerate(zip(columns, fields))
                 if i not in (0, 1, trigger, advice) and value}
        rows.append(dict(row=number, source=ref, level1=parent, level1_row=parent_row,
                         level1_source=parent_ref, level2=second, condition=fields[trigger],
                         advice=fields[advice], body_sources=body, other_columns=extra))
    if not rows:
        return []
    return [dict(table=name, header_source=header_ref, columns=columns, merge_sources=merges, rows=rows)]
