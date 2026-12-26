"""Inventory explicit requirement scopes independently of the proposed test cases."""
import hashlib
import html
import json
import re


# Feishu's extractor labels each real row. A prose mention of a table is not a row.
_TABLE_ROW = re.compile(r'(?:【飞书需求文档】)?【PRD (?:内嵌电子表格|文档表格) · [^\n]+? 第 [1-9]\d* 行】')
_NEXT_TABLE_ROW = re.compile(r'\r?\n(?=[ \t]*' + _TABLE_ROW.pattern + r')')


def table_row(text):
    return bool(_TABLE_ROW.match(text.lstrip()))


_ROLE = r'(?:客服|售后|研发测试|研发|测试|技术支持|运营|运维|管理员|产品经理)(?:人员)?'
_SCOPE_ROLE = re.compile(r'目标用户\s*(?:为|[：:])\s*'
                         r'(?:使用[\w ]{1,24}进行(?:设备)?(?:调试|维护|测试)的)?'
                         rf'{_ROLE}(?:[、及和与/]{_ROLE})*')
_SCOPE_MODEL = re.compile(r'适用(?:设备|机器|机型)(?:系列)?\s*[：:]\s*'
                          r'(?![GMV]\d+(?:\s*系列)?$)[a-z][a-z0-9_-]{1,23}(?:\s*系列)?', re.I)
_SCOPE_PAGES = re.compile(r'(?:App|Pad|Web|PC|客户端)\s*(?:端)?\s*(?:涉及|[：:])\s*'
                          r'(?:「[\w ]{2,24}」[、及和与]?){1,8}(?:([两一二三四五六七八1-8])个)?页面', re.I)


_CLIENT = r'(?:App|Pad|Web|PC|Android|iOS|客户端|测试助手)'
_SCOPE_CLIENTS = re.compile(rf'适用终端\s*[：:]\s*{_CLIENT}(?:\s*[、及和与/]\s*{_CLIENT})*', re.I)
_SCOPE_NAMED_PAGES = re.compile(r'适用页面\s*[：:]\s*「[\w ]{2,24}」(?:\s*[、及和与/]?\s*「[\w ]{2,24}」)*')


def _premise(text):
    """Accept complete declarations only. Qualifications, actions and questions remain for audit."""
    if not isinstance(text, str) or len(text) > 240 or len(text.splitlines()) != 1:
        return ''
    marker = _TABLE_ROW.match(text)
    if marker:
        if not re.fullmatch(r'(?:[一二三四五六七八九十百0-9]+[、.．]\s*)?(?:需求|功能)范围 第 [1-9]\d* 行】',
                            marker.group().partition(' · ')[2]):
            return ''
        text = text[marker.end():].strip()
    elif '｜' in text or '|' in text:
        return ''
    value = re.sub(r'\s*[｜|]\s*', '：', text.removesuffix('。'))
    if re.search(r'仅|必须|禁止|不[可得能]|才可|是否|待确认|如果|默认|自动|支持|限制|[若需应须只禁]', value):
        return ''
    if _SCOPE_CLIENTS.fullmatch(value):
        return text
    if (_SCOPE_PAGES.fullmatch(value) or _SCOPE_NAMED_PAGES.fullmatch(value)) and re.search(
            r'点击|跳转|更新|新增|显示|隐藏|触发|执行|禁止|允许|成功后|失败后|登录后|首次|[GMV]\d+', value, re.I):
        return ''
    if _SCOPE_NAMED_PAGES.fullmatch(value) or _SCOPE_ROLE.fullmatch(value) or _SCOPE_MODEL.fullmatch(value):
        return text
    if match := _SCOPE_PAGES.fullmatch(value):
        count = value.count('「')
        if not match[1] or match[1].replace('两','二') in (str(count), '一二三四五六七八'[count-1]):
            return text
    return ''


def prd_scope_context(clauses):
    """Carry source wording into later batches without supplying a second rule or an extra allowed ID."""
    values = {}
    for clause in clauses:
        for line in clause['text'].splitlines():
            if text := _premise(line.strip().removeprefix('【飞书需求文档】').strip()):
                values[text] = None
    return list(values)


def _initial_summary(text, material):
    """Only a list of feature names qualifies. Free-form change descriptions still require review."""
    if not text.startswith('初版：新增'):
        return False
    labels = text.removeprefix('初版：新增').split('、')
    if not 2 <= len(labels) <= 10 or not material:
        return False
    # An initial feature list can be the only place a feature is required.
    # Never exempt such a list without separate, corroborating source wording.
    support = '\n'.join(re.sub(r'\s+', '', line) for line in material
                        if not re.search(r'版本管理|初版|修改内容|[?？]|是否|待确认|待定|不支持|取消|删除|暂不', line))
    return all(
        re.fullmatch(r'[a-zA-Z\u3400-\u9fff ]{1,30}(?:测试|当前值|记录|反馈|设置|配置|入口|列表|模块)', s)
        and not re.search(r'(?<!当)前|[若需应须仅只禁不后可时每才]|是否|待确认|默认|自动|限制|支持|失败|成功|触发|点击|保存|删除', s)
        and all(len(feature) >= 2 and feature in support
                for feature in re.split('[和与及]', re.sub(r'\s+', '', s)))
        for s in labels)


def prd_context_note(text, *, material=()):
    """Recognize verified layout, initial document registration and scope declarations."""
    from datetime import date

    if not isinstance(text, str) or len(text.splitlines()) != 1:
        return ''
    text = text.strip()
    if premise := _premise(text):
        return '测试范围与前置条件，保留原文供用例设计使用。' + premise
    marker = _TABLE_ROW.match(text)
    if not marker:
        return ''
    label = re.fullmatch(r'(?:[一二三四五六七八九十百0-9]+[、.．]\s*)?'
                         r'(正文|需求详情|需求范围|需求内容|功能范围|功能说明|版本管理) 第 ([1-9]\d*) 行】',
                         marker.group().split(' · ', 1)[1].strip())
    if not label:
        return ''
    cells = tuple(cell.strip() for cell in re.split(r'[｜|]', text[marker.end():]))
    if label.groups() == ('需求范围', '1') and cells == ('范围', '本期内容'):
        return '仅含表头列名，保留作后续行的说明'
    if label[2] == '1' and cells in {
        ('模块', '需求详情', '图示'), ('版本', '日期', '修改人', '修改内容'),
        ('范围', '说明'), ('模块', '需求内容', '页面'),
    }:
        return '仅含表头列名，保留作后续行的说明'
    if (label[1] == '版本管理' and label[2] == '2' and len(cells) == 4
            and re.fullmatch(r'V[0-9]+(?:\.[0-9]+){1,3}', cells[0])
            and re.fullmatch(r'[0-9]{4}\.[0-9]{1,2}\.[0-9]{1,2}', cells[1])
            and (cells[2:] == ('', '初版') or (
                re.fullmatch(r'(?:@[\u3400-\u9fff]{1,4})?', cells[2]) and _initial_summary(cells[3], material)))):
        try:
            date(*map(int, cells[1].split('.')))
        except ValueError:
            return ''
        if cells[3] != '初版':
            return '初版版本和改动摘要，具体要求另按正文及表格核对。' + cells[3]
        return '仅登记文档初版版本和日期'
    return ''


def prd_duplicate_plain_refs(clauses):
    """Identify only whole long paragraph copies of ordered, uniquely matched table cells."""
    from collections import Counter, defaultdict

    if not isinstance(clauses, (list, tuple)) or not 20 < len(clauses) <= 100:
        return {}
    row_header = re.compile(r'(?:【飞书需求文档】)?【PRD 文档表格 · (.+?) 第 ([1-9]\d{0,5}) 行】(.*)')
    seen = set()
    plain, paragraphs, cells, origins = [], [], [], []
    previous = None

    def normalize(text):
        return ' '.join(text.split())

    for clause in clauses:
        if not isinstance(clause, dict):
            return {}
        ref, text = clause.get('id'), clause.get('text')
        if (not isinstance(ref, str) or not re.fullmatch(r'P[1-9]\d*', ref) or ref in seen
                or not isinstance(text, str) or len(text) > 900):
            return {}
        seen.add(ref)
        text = text.removeprefix('【飞书需求文档】')
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if not any(_TABLE_ROW.match(line) for line in lines):
            previous = None
            lines = [normalize(line) for line in lines]
            if len(lines) >= 6 and sum(len(''.join(s.split())) for s in lines) >= 100:
                paragraphs.append((ref, len(plain), lines))
            plain.extend(lines or [None])
            continue
        plain.append(None)
        rows = [row_header.fullmatch(line) for line in lines]
        if not all(rows):
            previous = None
            continue
        for row in rows:
            heading, number, content = row.groups()
            fields = content.split('｜')
            values = [normalize(s) for s in fields if s.strip()]
            if len(fields) < 2 or not values or re.search(r'(?<=\S)｜|｜(?=\S)', content):
                previous = None
                continue
            if previous != (heading, int(number) - 1, len(fields)):
                cells.append(None)
                origins.append(None)
            previous = (heading, int(number), len(fields))
            start = len(cells)
            cells.extend(values)
            origins.extend([(ref, start, len(cells))] * len(values))

    positions = defaultdict(list)
    for i, cell in enumerate(cells):
        if cell:
            positions[cell].append(i)
    matches, claims = {}, Counter()
    for ref, offset, lines in paragraphs:
        hits = [i for i in positions[lines[0]] if cells[i:i + len(lines)] == lines]
        if len(hits) != 1:
            continue
        start = hits[0]
        end = start + len(lines)
        # A 900-character boundary can be between two cells in the same row.
        # Verify those cells too, using only the adjacent original paragraph text.
        left, right = origins[start][1], origins[end - 1][2]
        begin = offset - (start - left)
        if begin < 0 or plain[begin:begin + right - left] != cells[left:right]:
            continue
        full = {a for _, a, b in origins[start:end] if start <= a and b <= end}
        if len(full) < 2:
            continue
        claims.update(range(start, end))
        matches[ref] = (start, end)
    result = {}
    for ref, (start, end) in matches.items():
        if all(claims[i] == 1 for i in range(start, end)):
            sources = '、'.join(dict.fromkeys(src for src, _, _ in origins[start:end]))
            result[ref] = f'本段逐格对应文档表格 {sources}，按表格逐行核对'
    return result


def prd_plain_row_matches(clauses):
    """Map each duplicate raw line to one complete, anchored document-table row."""
    from collections import defaultdict

    if not isinstance(clauses, (list, tuple)) or not 1 <= len(clauses) <= 100:
        return {}
    header = re.compile(r'【PRD 文档表格 · [^\n】]+? 第 [1-9]\d{0,5} 行】')
    plain, keys, rows = [], [], []
    previous = 0
    for clause in clauses:
        if not isinstance(clause, dict):
            return {}
        ref, text = clause.get('id'), clause.get('text')
        if (not isinstance(ref, str) or not re.fullmatch(r'P[1-9][0-9]{0,18}', ref)
                or not isinstance(text, str) or len(text) > 900 or '\x00' in text):
            return {}
        number = int(ref[1:])
        if number <= previous:
            return {}
        if number != previous + 1 or not text.strip():
            plain.append('\x00')
            keys.append(None)
        previous = number
        for index, value in enumerate(text.splitlines(), 1):
            value = value.strip().removeprefix('【飞书需求文档】').strip()
            if not value or value.lower() == 'image.png':
                continue
            key = (ref, index)
            marker = header.match(value)
            if marker:
                data = value[marker.end():]
                if not re.search(r'(?<=\S)｜|｜(?=\S)', data):
                    cells = [' '.join(s.split()) for s in data.split('｜') if s.strip()]
                    if len(cells) >= 2:
                        rows.append((key, cells, len(plain)))
            if value.startswith(('【PRD ', '【飞书需求描述】', '【关联需求文档】')):
                # Structured sources and unrelated fields cannot bridge plain fragments.
                plain.append('\x00')
                keys.append(None)
            else:
                plain.append(' '.join(value.split()))
                keys.append(key)
    if not rows:
        return {}

    # A cell may cover several raw lines, but a line cannot contain parts of two cells.
    # The only valid starts and ends are the original, one-based source line boundaries.
    starts, by_word, offset = {}, defaultdict(list), 0
    for pos, line in enumerate(plain):
        starts[offset] = pos
        if keys[pos]:
            by_word[line.partition(' ')[0]].append(offset)
        offset += len(line) + 1
    starts[offset] = len(plain)
    raw = ' '.join(plain) + ' '
    budget = 4_000_000
    hits = []
    for key, cells, before in rows:
        pattern = ' '.join(cells) + ' '
        ends, length = [], 0
        for cell in cells:
            length += len(cell) + 1
            ends.append(length)
        found = []
        for start in by_word.get(cells[0].partition(' ')[0], ()):
            if starts[start] >= before:
                break
            budget -= len(pattern)
            if budget < 0:
                return {}
            if raw.startswith(pattern, start) and all(start + end in starts for end in ends):
                found.append((starts[start], starts[start + length]))
        if found:
            hits.append((key, found[0][0], found[-1][1], len(found) == 1))

    # Reject both sides of a crossing or overlapping claim, including repeated sources.
    following = [len(plain)] * (len(hits) + 1)
    for i in reversed(range(len(hits))):
        following[i] = min(following[i+1], hits[i][1])
    claimed, result = 0, {}
    for i, (key, start, end, unique) in enumerate(hits):
        if unique and claimed <= start and end <= following[i+1]:
            result.update((keys[k], key) for k in range(start, end))
        claimed = max(claimed, end)
    return result


_SECTION = re.compile(r'([一二三四五六七八九十百0-9]+[、.．]\s*)?'
                      r'(需求详情|需求背景|目标用户|用户场景|产品目标|需求范围|需求内容|活动玩法|'
                      r'活动目标|主线流程|活动准备|体验原型(?:d[ea]mo)?|原型体验|版本管理|产品原型|交互设计|UI设计)', re.I)


def _template_lines(lines):
    """Recognize locally anchored layout, never a date, @mention or field name on its own."""
    from datetime import date

    notes = {}
    sections = {i: match for i, line in enumerate(lines) if (match := _SECTION.fullmatch(line))}
    columns = {'需求范围': ['范围', '说明'], '需求详情': ['模块', '需求详情', '图示'],
               '需求内容': ['模块', '需求内容', '页面']}
    first_table = len(lines)
    for i, section in sections.items():
        name = section[2]
        if section[1]:
            notes[i] = '章节标题'
        if name in columns:
            header = columns[name]
            if lines[i+1:i+1+len(header)] == header:
                first_table = min(first_table, i)
                notes[i] = '章节标题'
                notes.update(dict.fromkeys(range(i+1, i+1+len(header)), '表头列名'))
        if name != '版本管理' or i > first_table:
            continue
        start = i + 1
        if lines[start:start+4] == ['版本', '日期', '修改人', '修改内容']:
            start += 4
        pos = start
        while pos + 3 < len(lines):
            version, day, author, change = lines[pos:pos+4]
            if (not re.fullmatch(r'V[0-9]+(?:\.[0-9]+){1,3}', version)
                    or not re.fullmatch(r'[0-9]{4}\.[0-9]{1,2}\.[0-9]{1,2}', day)
                    or not re.fullmatch(r'@(?:[\u3400-\u9fff]{1,4}|[A-Za-z][A-Za-z_.-]{0,39})', author)
                    or not change or pos + 3 in sections):
                break
            try:
                date(*map(int, day.split('.')))
            except ValueError:
                break
            notes[i] = '版本管理标题'
            notes.update(dict.fromkeys(range(i+1, start), '表头列名'))
            notes.update({pos: '文档版本号', pos+1: '版本登记日期', pos+2: '版本登记人'})
            if pos == start and change == '初版':
                notes[pos+3] = '仅登记文档初版'
            pos += 4
    # Bare field names can also be real UI labels. Only classify them in the
    # introduction of a verified template, never in the table's business cells.
    if first_table < len(lines) or '版本管理标题' in notes.values():
        for i in sections:
            if i < first_table:
                notes.setdefault(i, '章节标题')
    return notes


_SCOPE_BADGE = r'【app[+/]pad(?:[+/](?:测试助手|web|pc))?】'
_SCOPED_TITLE = re.compile(_SCOPE_BADGE + r'([a-z\u3400-\u9fff ]{2,40})', re.I)
_EXPORTED_IMAGE = re.compile(r'img_v3_[0-9]{5}_[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}g\.(?:png|jpg)')


def _picture_headings(picture_count, images):
    """Validate the complete PRD archive before associating any text with an image."""
    from .feishu_wiki_acceptance import MAX_PRD_IMAGES
    from .requirement_design_model import MAX_SECTION_FRAMES

    if (not isinstance(images, (list, tuple)) or type(picture_count) is not int
            or not 1 <= len(images) == picture_count <= MAX_PRD_IMAGES):
        return []
    headings, previous = [], None
    for index, image in enumerate(images, 1):
        if (not isinstance(image, dict) or image.get('kind') != 'prd_image'
                or not isinstance(image.get('sha256'), str) or not re.fullmatch('[a-f0-9]{64}', image['sha256'])
                or not isinstance(image.get('id'), str) or not re.fullmatch(r'V[1-9][0-9]{0,2}', image['id'])
                or not isinstance(image.get('caption'), str)):
            return []
        # Figma frames occupy the first V ids. The PRD caption restarts at 1.
        number = int(image['id'][1:])
        if number > MAX_PRD_IMAGES + MAX_SECTION_FRAMES or (index == 1 and number > MAX_SECTION_FRAMES + 1):
            return []
        prefix = f'PRD 内嵌图片 {index} · '
        heading = image['caption'].removeprefix(prefix)
        if ((previous is not None and number != previous + 1) or heading == image['caption']
                or not heading.strip() or heading == '正文' or len(heading) > 160):
            return []
        headings.append(heading)
        previous = number

    return headings


def _archived_picture_lines(clauses, picture_count, images):
    """Bind standalone export markers only when every image agrees with the document order."""
    headings = _picture_headings(picture_count, images)
    if not headings or not clauses:
        return {}
    located, names = {}, {}
    active = None
    for n, clause in enumerate(clauses, 1):
        text = clause['text']
        if clause['id'] != f'P{n}' or len(text) > 900 or '【关联需求文档】' in text:
            return {}
        if table_row(text) or text.startswith('【补充确认】'):
            continue
        lines = [line.strip().removeprefix('【飞书需求文档】').strip() for line in text.splitlines()]
        if n == 1:
            if (not lines or not _SCOPED_TITLE.fullmatch(lines[0])
                    or lines[1:6] != ['版本管理','版本','日期','修改人','修改内容']
                    or _template_lines(lines).get(1) != '版本管理标题'):
                return {}
        for index, value in enumerate(lines, 1):
            if value in headings or _SECTION.fullmatch(value):
                active = value
            elif value.lower().endswith(('.png','.jpg')):
                pos = len(located)
                if pos >= picture_count or active != headings[pos] or len(lines) == 1:
                    return {}
                if value != 'image.png' and not _EXPORTED_IMAGE.fullmatch(value):
                    if value.startswith('img_v3_') or not re.fullmatch(r'[a-z][a-z0-9]{0,30}(?:_[a-z][a-z0-9]{0,30}){1,3}\.png', value):
                        return {}
                    names.setdefault(value, set()).add(active)
                located[f'P{n}.{index}'] = images[pos]['id']
    # An ordinary filename could describe an upload test. Require an independent
    # occurrence in the prototype chapter and one in another archived section.
    if len(located) != picture_count or any(
            len(groups) < 2 or not groups.intersection({'原型体验','产品原型','体验原型'})
            for groups in names.values()):
        return {}
    return located


def _document_title(value, title, pictures):
    if re.match(_SCOPE_BADGE, value, re.I):
        match = _SCOPED_TITLE.fullmatch(value)
        if not pictures or not match:
            return False
        label = match[1].removesuffix('需求')
    elif value == title:
        label = value.removesuffix('需求')
    else:
        return False
    # Even an exact title can be a business condition or an unresolved question.
    return bool(re.search(r'[\u3400-\u9fff]{2}', label) and not re.search(
        r'[零一二三四五六七八九十百两不禁必须需应仅只可才后前时若每次秒天]|至少|最多|超过|'
        r'点击|打开|进入|登录|退出|支持|限制|自动|启用|开启|关闭|删除|隐藏|保存|是否|待定|待确认|[?？0-9]', label))


def _chapter_candidates(lines, rows):
    """Only suggest a repeated source citation in an independently numbered description column."""
    from collections import Counter, defaultdict

    labels, copies = defaultdict(dict), Counter()
    section, width, column, previous = None, 0, 0, 0
    for index, row in enumerate(rows):
        marker = re.fullmatch(r'【PRD 文档表格 · ([^】\n]{1,160}) 第 ([1-9]\d{0,4}) 行】(.*)', row)
        if not marker:
            section = None
            continue
        heading, number, content = marker.groups()
        cells = [s.strip() for s in content.split('｜')]
        number = int(number)
        if number == 1:
            start = index
            columns = [i for i, cell in enumerate(cells) if cell in
                       ('发生条件', '发生条件描述', '研发文档文字描述', '研发文档中的发生条件描述')]
            section = heading if len(columns) == 1 and len(cells) >= 3 else None
            column, width, previous = next(iter(columns), 0), len(cells), number
            continue
        if section != heading or number <= previous or len(cells) != width:
            section = None
            continue
        previous = number
        # The description itself and the rest of the row are always business material.
        parts = [v.strip() for v in re.split('[。；;]', cells[column]) if v.strip()]
        if len(parts) < 2 or not any(c for i, c in enumerate(cells) if i != column):
            continue
        label = parts[-1]
        if (re.fullmatch(r'来源[：:]\s*[1-9]\d{0,2}\.\s*[a-zA-Z\u3400-\u9fff 、-]{2,48}', label)
                and not re.search(r'[仅需应禁未须若否限]|必须|自动|默认|点击|显示|展示|隐藏|允许|支持|触发|按钮|文案', label)):
            labels[start, label][number] = parts[-2]
            copies[label, parts[-2]] += 1
    result, positions = {}, defaultdict(list)
    for i, (value, key, before) in enumerate(lines):
        if (value, before) in copies:
            positions[value, before].append((i, key))
    for (_, label), conditions in labels.items():
        # A shared heading alone does not identify a rule. Require two different
        # preceding descriptions in the same order as the flattened document.
        hits = [positions[label, before][0] for before in conditions.values()
                if copies[label, before] == len(positions[label, before]) == 1]
        if len(hits) >= 2 and hits == sorted(hits):
            for _, key in hits:
                result[key] = dict(reason='两条以上不同的发生条件与表格逐项吻合，仅复核其重复章节出处',
                                   sources=[key.partition('.')[0]])
    return result


def _picture_candidates(lines, images, verified_rows=()):
    """Match plain headings only. Row-specific captions require the stricter table locator."""
    if not isinstance(images, (tuple, list)) or not images:
        return {}
    headings = _picture_headings(len(images), images)
    if not headings:
        return {}
    raw = [line for line, _ in lines]
    if any(raw.count(name) != 1 for name in set(headings) if ' · ' not in name):
        return {}
    result, anchored, active, pos = {}, {}, None, 0
    action = re.compile(r'上传|下载|导入|文件名|附件|格式|选[择取]图片|添加图片|保存为|重命名|'
                        r'upload|download|import|export|attach|file\s*(?:name|type)', re.I)
    for index, (value, key) in enumerate(lines):
        if value in headings or _SECTION.fullmatch(value):
            active = value
        if not re.search(r'\.(?:png|jpe?g)', value, re.I):
            continue
        if pos < len(images) and ' · ' in headings[pos]:
            # Mixed archives must first pass the independent table row locator.
            if (key, images[pos]['id']) not in verified_rows:
                return {}
            pos += 1
            active = None
            continue
        if (pos >= len(images) or not key or active != headings[pos]
                or action.search(active) or any(action.search(s) for s in raw[max(0, index-2):index+3])):
            return {}
        if value != 'image.png' and not _EXPORTED_IMAGE.fullmatch(value):
            # Ordinary names are unsafe without an explicit numbered before/after caption.
            hit = re.fullmatch(r'(before|after)-0?([1-9]\d?)-[a-z]{2,24}\.png', value)
            if not hit or action.search(value):
                return {}
            prefix = '修改' + ('前' if hit[1] == 'before' else '后') + hit[2] + '：'
            identity = (value, images[pos]['sha256'])
            if any(s.startswith(prefix) and s[len(prefix):].strip()
                   for s in raw[max(0, index-1):index+2]):
                anchored[identity] = active
            elif identity not in anchored or anchored[identity] == active:
                # Reuse only the very same illustrated example in a different chapter.
                return {}
        result[key] = dict(reason='独立图片名与归档章节和顺序一致，图片内容及文字说明另行核对',
                           sources=[key.partition('.')[0], images[pos]['id']])
        pos += 1
    return result if pos == len(images) else {}


def _background_sentence_reason(value, section, illustrated):
    """A section must come from a whole original heading, never from a sibling sentence."""
    if section == '目标用户' and re.fullmatch(r'(?:终端用户|客户|用户)为间接受益者', value):
        return '受益人群说明，作为测试背景保留'
    if section == '需求背景':
        # A difficulty confirming a past effect is a description. Keep genuine
        # questions, commands, literal UI text and new conditions for review.
        description = re.sub(r'(难以确认[\w ]{0,16})是否((?:已)?生效)$', r'\1\2', value)
        if re.search(r'[?？;；]|//|是否|待确认|必须|禁止|不可|不得|只能|只允许|不允许|(?:应|需|须)(?!要重新)|'
                     r'将|希望|建议|点击|自动|[0-9]|提示|弹出|显示|文案|按钮|满足|触发|时|如果|若|才可|[「」]|'
                     r'新增|写入|上报|扣除|允许|更新|添加|生效后|登录后|提交后', description):
            return ''
        if re.fullmatch(r'(?:核心问题[：:])?(?:当前|现有|原有)?.{2,60}(?:成本高|不直观|不便|存在.{0,4}断点)', description):
            return '需求背景中的现状和改进动机'
        if (re.search(r'缺少|没有|无法|不能清楚', description)
                and re.search(r'操作步骤多|成本高|难以|不便', description)):
            return '旧流程的现状描述，需独立确认不含新行为'
    if section in ('原型体验','产品原型','体验原型','UI设计','交互设计') and illustrated:
        if re.fullmatch(r'以下为(?:用户提供的)?(?:页面)?(?:方案|原型|示意)图，用于确认(?:功能位置|字段|展示形式|[、和与])+', value):
            return '已归档原型的用途，图中的具体信息须独立核对'
        if re.fullmatch(r'最终(?:视觉)?样式以(?:正式)?设计稿为准', value):
            return '视觉验收依据的优先级，保留设计稿待核要求'
    return ''


def _background_candidates(lines, images, paragraphs):
    """Keep structural checks line-based. Each sentence still needs its own review decision."""
    notes, section = {}, ''
    values = [line for line, _ in lines]
    registration = _template_lines(values)
    illustrated = bool(images and _picture_headings(len(images), images))
    for i, (line, key) in enumerate(lines):
        if match := _SECTION.fullmatch(line):
            section = match[2]
        paragraph = paragraphs[i]
        depth, quoted = 0, False
        for j, (value, unit_key) in enumerate(paragraph):
            # A semicolon inside quoted UI copy cannot create a metadata label.
            if len(paragraph) > 1:
                was_quoted = quoted or depth
                depth += sum(value.count(a)-value.count(b) for a,b in ('“”','「」','‘’'))
                quoted ^= bool(value.count('"') % 2)
                if quoted or depth or was_quoted:
                    continue
            prior = paragraph[j-1][0] if j else values[i-1] if i else ''
            prior = prior.removesuffix('。')
            reason = _background_sentence_reason(value, section, illustrated)
            if not reason and _SCOPE_ROLE.fullmatch(prior) and _premise(prior):
                reason = _background_sentence_reason(value, '目标用户', illustrated)
            if key and i == 0 and illustrated and registration.get(1) == '版本管理标题' and _document_title(value, '', images):
                reason = '归档文档首行标题，适用平台信息保留'
            elif key and _premise(line):
                reason = '测试人群、页面或设备范围，作为前置资料保留'
            elif (key and section == '版本管理' and registration.get(i-1) == '版本登记人'
                  and _initial_summary(value, values[i+1:])):
                reason = '初版变更摘要，正文功能和行为逐条独立复核'
            if reason:
                notes[unit_key] = dict(reason=reason, sources=[unit_key.partition('.')[0]])
    return notes


def prd_review_candidates(clauses, reviewed, images):
    """Propose context for explicit review without removing a single line or marking it covered."""
    if not 1 <= len(clauses) <= 100 or len(clauses) != len(reviewed):
        return {}
    lines, rows, units, paragraphs = [], [], [], []
    for n, (original, visible) in enumerate(zip(clauses, reviewed), 1):
        ref = f'P{n}'
        raw, body = original['text'], visible['text']
        if (original['id'] != ref or visible['id'] != ref or len(raw) > 900
                or '【关联需求文档】' in raw or '【飞书需求描述】' in raw):
            return {}
        if raw.startswith('【补充确认】'):
            break
        if table_row(raw):
            if raw != body:
                return {}
            rows.extend(raw.strip().removeprefix('【飞书需求文档】').splitlines())
            continue
        if rows or len(raw.split('\n')) != len(body.split('\n')):
            return {}
        parts = source_units(body)
        offset, preceding = 0, None
        for line, value in zip(raw.split('\n'), body.split('\n')):
            if value.strip() and line != value:
                return {}
            text = line.strip().removeprefix('【飞书需求文档】').strip()
            if not text:
                preceding = None
                continue
            # Require a whole surviving line for pictures. A source citation can
            # follow a full sentence on the same line, but never replace it.
            pieces = source_units(value + '\n') if parts else []
            if pieces != parts[offset:offset+len(pieces)]:
                return {}
            key = f'{ref}.{offset+1}' if pieces == [text.removesuffix('。')] else None
            lines.append((text, key))
            paragraph = [(part, f'{ref}.{offset+j+1}') for j, part in enumerate(pieces)]
            paragraphs.append(paragraph)
            for j, (part, unit_key) in enumerate(paragraph):
                units.append((part, unit_key, pieces[j-1] if j else preceding))
            preceding = pieces[-1] if pieces else None
            offset += len(pieces)
        if offset != len(parts):
            return {}
    return {**_background_candidates(lines, images, paragraphs), **_chapter_candidates(units, rows),
            **_picture_candidates(lines, images)}


def prd_review_text(clauses, title, picture_count, prd_images=None):
    """Use full, numbered document rows for duplicates; keep an explicit line map for reviewers."""
    matched = prd_plain_row_matches(clauses)
    pictures = _archived_picture_lines(clauses, picture_count, prd_images)
    offset, trace, result = 0, {}, []
    for clause in clauses:
        ref, text = clause['id'], clause['text']
        if table_row(text) or '\n' not in text:
            result.append(clause)
            continue
        kept, notes = [], {}
        lines = text.splitlines()
        values = [line.strip().removeprefix('【飞书需求文档】').strip() for line in lines]
        layout = _template_lines(values)
        for index, line in enumerate(lines, 1):
            value = values[index-1]
            key = f'{ref}.{index}'
            if key in pictures:
                notes[key] = pictures[key]
            elif (ref, index) in matched:
                target, number = matched[ref, index]
                notes[key] = f'{target}.{number}'
            elif index == 1 and ref == 'P1' and value and _document_title(value, title, pictures):
                notes[key] = '文档标题'
            elif index-1 in layout:
                notes[key] = layout[index-1]
            elif prd_images is None and value.lower() == 'image.png' and offset < picture_count:
                # This marker has no caption. Image contents still get their own V audit.
                notes[key] = '图片占位'
                offset += 1
            # Keep the source line location even when a preceding field is metadata.
            kept.append('' if key in notes else line)
        if notes and any(line.strip() for line in kept):
            result.append(dict(clause, text='\n'.join(kept)))
            trace.update(notes)
        else:
            result.append(clause)
    return result, trace


def source_units(text):
    """Keep each condition and its consequence together. Never split on decimal points."""
    tabular = table_row(text)
    multiline = not tabular and '\n' in text
    if tabular and '\n' in text:
        rows = _NEXT_TABLE_ROW.split(text)
        if len(rows) > 1:
            # Each packed row gets its own Pn.i. Keep its heading and row number so
            # identical cells cannot silently match a rule from another section.
            return [row.strip().removeprefix('【飞书需求文档】') for row in rows]
    text = _TABLE_ROW.sub('', text.strip()).removeprefix('【飞书需求文档】').strip()
    if tabular and len([cell for cell in re.split(r'[｜|]', text) if cell.strip()]) > 2:
        return [text]
    units = [part.strip() for part in re.split(r'[；;。\n]+', text) if part.strip()]
    if tabular:
        units = [part for part in units if part.strip(' ｜|')]
    if multiline or len(units) > 1 or (units and re.search(r'，|,(?!\d)', units[0])):
        return units
    return []


# A model link is evidence of attribution, not proof that both sides of an
# explicit boundary were exercised. Skip ambiguous thresholds and examples.
_MINIMUM = re.compile(r'(?:不少于|不低于|至少|>=|≥)([1-9]\d{0,5})(次|张|字|秒)'
                      r'|(?<![\d.])([1-9]\d{0,5})(次|张|字|秒)(?:及)?以上')
_CALENDAR_UNIT = r'(?<!\d)(?:[1-9]\d{0,2}|[一二两三四五六七八九十])(?:个)?(?:自然|日历)?(?:月|年)'
_PERIOD = re.compile(rf'{_CALENDAR_UNIT}(?:及)?以上|(?:至少|不少于|不低于|>=|≥)(?:保留|公开|留存)?{_CALENDAR_UNIT}')
_BELOW = r'(?<!不)(?:不足|未满|未达|低于|小于|少于|不到|<)'
_NUMBER = re.compile(r'(?<![\d.])\d{1,8}(?:\.\d{1,6})?(?![\d.])')


def _measurements(text):
    # Include units written before the value, e.g. 次数≥7 and 字数分别为79、80.
    text = html.unescape(re.sub(r'[ \t]+', '', text))
    return re.sub(r'([次张字秒])数((?:分别|依次)?(?:为|设为|达到|至少|不少于|不低于|>=|≥|=|:|：)?'
                  r'\d{1,8}(?:[、，,/和与]\d{1,8})*)(?![\d.次张字秒])', r'\g<0>\1', text)


def _minimums(text):
    found, calendar = set(), False
    for clause in re.split(r'[。；;\n]', text):
        if re.search(r'例如|示例|建议|推荐|待定|待确认|最多|不(?:得)?超过|至多|上限|不要求|无需', clause):
            continue
        calendar |= bool(_PERIOD.search(clause))
        for match in _MINIMUM.finditer(clause):
            # Output quantities such as a number of vouchers are not input thresholds.
            if re.search(r'自动|刷新|获得|发放|赠送|返回|展示|等待|显示', clause[max(0, match.start()-8):match.start()]):
                continue
            size = int(match[1] or match[3])
            if size > 1:  # A one-off frequency instruction need not define a zero-input outcome.
                found.add((size, match[2] or match[4]))
    return found, calendar


def _missing_samples(minimum, unit, inputs):
    # Alternative units or written numbers can be legitimate data. Leave these
    # to the semantic reviewer rather than requiring any literal phrase.
    if re.search(r'[零一二两三四五六七八九十百千]' + unit, inputs) or (
            unit == '秒' and re.search(r'分钟|毫秒|\d{1,3}:\d', inputs)):
        return []
    below = equal = measured = False
    next_start = len(inputs)
    # Read lists like 6、7、8次 from the right. A strict comparison against
    # seven is not a sample equal to seven.
    for match in reversed(list(_NUMBER.finditer(inputs))):
        if not (inputs.startswith(unit, match.end()) or
                (match.end()+1 == next_start and inputs[match.end()] in '、,，/和与')):
            continue
        next_start = match.start()
        prefix = inputs[max(0, match.start()-5):match.start()]
        measured = True
        value = float(match[0])
        if re.search(_BELOW + '$', prefix):
            below |= value <= minimum
        elif not re.search(r'(?:超过|大于|高于|>)$', prefix):
            below |= value < minimum
            equal |= value == minimum
    if not measured:
        return []
    missing = []
    if not below and not re.search(r'未达(?:标|门槛|要求)|低于(?:门槛|阈值)|门槛下|临界值下', inputs):
        missing.append('低于')
    if not equal and not re.search(r'刚好|恰好|刚满|刚达|正好|等于|临界点|临界值', inputs):
        missing.append('等于')
    return missing


def boundary_gap(rule, original, linked):
    """Check an attributed set together. A gap calls for more examples, never case deletion."""
    source, text = _measurements(original), _measurements(rule['text'])
    extracted, extracted_period = _minimums(text)
    actual, actual_period = _minimums(source)
    limits = extracted & actual
    period = extracted_period and actual_period
    if not limits and not period:
        return None  # Distinguish an inapplicable check from one with no gaps.
    fragments = []
    for case in linked:
        for item in [case, *(s for s in case.get('api_scenarios', ()) if s.get('source_ref') == rule['source'])]:
            fragments.extend([item.get('precondition', ''), *item.get('steps', ()), item.get('expected', '')])
    inputs = _measurements('。'.join(fragments))
    gaps = []
    if (period and re.search(r'\d{1,6}(?:个自然日|自然日|天)', inputs)
            and not re.search(r'\d{1,6}(?:个自然日|自然日|天)', source)
            and not re.search(r'月|年|日历|到期日|临界日|\d{4}[-/.]\d{1,2}[-/.]\d{1,2}', inputs)):
        gaps.append('仅见固定天数，请按日历核对到期日及未满期限的样本')
    for minimum, unit in sorted(limits):
        # The below-threshold outcome may have its own rule and links.
        below = f'{_BELOW}{minimum}{unit}'
        if sum(u == unit for _, u in limits) != 1 or (re.search(below, source) and not re.search(below, text)):
            continue
        missing = _missing_samples(minimum, unit, inputs)
        if missing:
            gaps.append(f'请补充{"、".join(missing)}{minimum}{unit}的样本及对应结果')
    return '；'.join(gaps)


def placeholder_expected(case):
    # Exact boilerplate only. Do not require verbatim PRD words or a minimum length.
    text = case.get('expected')
    return isinstance(text, str) and re.sub(r'[。.!！\s]', '', text) in {
        '符合预期', '结果符合预期', '符合需求', '符合规则', '符合要求', '同上', '待确认', '待补充',
    }


def confirmed_rule_gaps(policy, result):
    """One prompt per decision. Keep raw credentials and URLs out of the workbench."""
    from .confirmed_design_rules import review
    gaps = {}
    for (_, _, idx), detail in review(policy, result):
        if idx in gaps:
            continue
        sentence = detail.get('sentence', '')
        if re.search(r'https?://|@|token|secret|bearer|password|密码|密钥|验证码|\d{7,}', sentence, re.I):
            sentence = '原句含敏感信息，请在用例中核对。'
        gaps[idx] = dict(detail, code='confirmed_rule_conflict', subject=policy.notes[idx],
                         sentence=sentence[:240])
    return list(gaps.values())


def confirmed_question_links(document, rules, cases, matches, disputed):
    """Trace an answered audience question back to both copies in a PRD.

    Only transfer a complete, independently audited set of receipt assertions.
    Never infer a delivery result from an entrance, a send log or a heading.
    A different kind of question stays with the normal source reviewer.
    """
    clauses = document.get('clauses', ())
    notes = document.get('confirmed_criteria', ())
    if not notes:
        return {}
    originals = {c['id']: c['text'] for c in clauses}
    prefix = '【补充确认】'
    if any(not n['text'].startswith(prefix) or originals.get(n['id']) != n['text'] for n in notes):
        return {}

    def clean(value):
        return re.sub(r'\s+', '', value).upper()

    # Match the full condition. Qualifiers on the channel, audience or time
    # cannot be silently discarded. Ambiguous or competing notes stay open.
    push_notes = [n for n in notes if '推送' in n['text']]
    if len(push_notes) != 1:
        return {}
    note = push_notes[0]
    answer, _, tail = clean(note['text'][len(prefix):]).partition('。')
    if re.search('除外|例外|仅限|不再|不接收|不含|不推送|不发|不收|不包括|(?:推送|收到).{0,8}(?:待确认|[?？])', tail):
        return {}
    message = re.fullmatch(r'([A-Z][A-Z0-9_-]*(?:[、和及][A-Z][A-Z0-9_-]*)*)[、和及]其他机型'
                           r'(?:的)?用户均(?:应|可|能|必须)?收到((?:活动|消息|通知)推送)', answer)
    if not message:
        return {}
    targets = re.split('[、和及]', message[1])
    action = message[2]
    receipt = '活动(?:推送|消息|通知)' if action == '活动推送' else action.removesuffix('推送')+'(?:推送)?'
    confirmed = [r['id'] for r in rules if r['source'] == note['id']
                 and clean(r['text']).rstrip('。') == answer]
    if len(confirmed) != 1 or not matches.get(confirmed[0]) or disputed.get(confirmed[0]):
        return {}
    rid = confirmed[0]
    if len(set(targets)) != len(targets):
        return {}
    named = set(targets) | {'其他机型'}
    links = {}
    for (ref, line), (table, _) in prd_plain_row_matches(clauses).items():
        question = clean(originals[ref].splitlines()[line-1])
        match = re.fullmatch(r'针对([A-Z][A-Z0-9_-]*(?:[、和及][A-Z][A-Z0-9_-]*)*)机型用户'
                             r'(?:进行|发送)?' + action + r'[？?]', question)
        if not match or re.split('[、和及]', match[1]) != targets:
            continue
        pair = [r for r in rules if r['source'] in (ref, table) and
                re.fullmatch(r'(?:人群规则)?(?:待确认)?[：:]?' + re.escape(question), clean(r['text']))]
        if (len(pair) != 2 or {r['source'] for r in pair} != {ref, table}
                or any(disputed.get(r['id']) for r in pair)):
            continue
        proof = {}
        for cid in matches[rid]:
            case = cases[cid]
            if not {ref, table, note['id']} <= set(case.get('source_refs', ())):
                continue
            steps = clean('。'.join(case.get('steps', ())))
            result = clean(case.get('expected', ''))
            if (not re.search('接收端|收到|通知栏|消息中心|收件箱', steps)
                    or not re.search('推送|通知|消息', steps)
                    or not re.search('(?:应能查到|(?:应|能|可|必须)收到)[^。；]{0,30}' + receipt, result)
                    or re.search('(?:不|未|不得|无法)(?:应能|应|能|可)?(?:收到|查到)|待确认|是否|'
                                 '入口.{0,10}(?:显示|可见|隐藏)|(?:看到|显示|隐藏).{0,8}入口', result)):
                continue
            name = result.partition('用户')[0]
            if name not in named or name not in clean(case.get('title', '')):
                continue
            pre = clean(case.get('precondition', ''))
            if name == '其他机型':
                in_fixture = name in pre or ('机型' in pre and all('非'+target in pre for target in targets))
            else:
                in_fixture = bool(re.search(r'(?<![非A-Z0-9_-])' + re.escape(name) + r'(?![A-Z0-9_-])', pre))
            if in_fixture:
                proof.setdefault(name, cid)
        if proof.keys() == named and len(set(proof.values())) == len(named):
            for rule in pair:
                if not matches[rule['id']]:
                    links[rule['id']] = (rid, [proof[name] for name in targets + ['其他机型']])
    return links


def inventory(source):
    rows = []
    for clause in source['clauses']:
        text = html.unescape(re.sub(r'<[^>]+>', '', clause['text'])).strip()
        # Explicit lists of affected features are common in Feishu acceptance criteria.
        match = re.search(r'(?:涉及|覆盖|适用|包含|包括)(?:的)?(?:页面|功能|入口|模块)[：:\s]*([^。；\n]+)', text)
        names = []
        if match:
            items = re.split(r'[、,，]', match[1].removesuffix('等').strip())
            if len(items) > 1 and all(0 < len(x.strip()) <= 40 for x in items):
                names = list(dict.fromkeys(x.strip() for x in items))
        for name in names or ['']:
            rows.append(dict(source=clause['id'], subject=name, text=name or text))
    return rows


def attach(result, source, rows):
    points = {p['id']: p for p in result['points']}
    refs_by_case = {}
    for case in result['cases']:
        refs = sorted({ref for pid in case['point_ids'] for ref in points[pid]['refs']})
        refs_by_case[case['id']] = refs
        case['source_refs'] = refs
    # Match longer page names first, so testing “我的设备” cannot also credit “我的”.
    patterns = {}
    for row in rows:
        if row['subject']:
            patterns.setdefault(row['source'], set()).add(row['subject'])
    matched = {}
    for ref, names in patterns.items():
        pattern = re.compile('|'.join(re.escape(n) for n in sorted(names, key=lambda n: (-len(n), n))))
        for case in result['cases']:
            text = case['title'] + '。' + case['expected']
            text = re.sub(r'从[^。；，]{1,24}?(?:进入|前往|打开|跳转至)', '', text)
            matched[ref, case['id']] = set(pattern.findall(text))
    matrix = []
    for row in rows:
        ref, subject = row['source'], row['subject']
        linked = [case['id'] for case in result['cases'] if ref in refs_by_case[case['id']]
                  and (not subject or subject in matched[ref, case['id']])]
        matrix.append(dict(row, case_ids=linked))
    frames = {}
    for image, ref in zip(source['prototypes'], source.get('figma_refs', [])):
        if (re.fullmatch(r'[A-Za-z0-9]+', str(ref.get('file_key',''))) and
                re.fullmatch(r'\d+:\d+', str(ref.get('node_id',''))) and ref.get('version')):
            frames[image['id']] = {k: ref[k] for k in ('file_key','node_id','version')}
    # Older readers expect this field. Design size follows the scenarios in the material.
    result['coverage'] = dict(requirements=matrix, figma=frames, case_limit=None)
    if any(not row['case_ids'] for row in matrix) or result['checks']['uncovered_point_ids']:
        result['checks']['partial'] = True


def expand_loading_pages(result, source, rows):
    """Instantiate a shared, explicit loading rule once per named page; preserve model scenarios."""
    existing = {v['id'] for v in result['cases'] + result['points']}
    matrix = {(r['source'], r['subject']): r for r in result['coverage']['requirements']}
    instances = []
    for clause in source['clauses']:
        text = html.unescape(re.sub(r'<[^>]+>', '', clause['text']))
        # Only inherit a rule which precedes its own page list in the same sentence.
        # “超过” defines the slow side only. No default expected result for equality.
        rule = re.search(r'([^。；\n]*?加载(?:时长|时间)(?:超过|大于)\s*(\d+(?:\.\d+)?)\s*(毫秒|ms|秒)'
                         r'[^。；\n]*?(?:展示|显示)([^。，,；\n]{0,24}加载动画))'
                         r'\s*[，,：:]?\s*(?:涉及|适用|覆盖|包含|包括)(?:的)?页面', text, re.I)
        if not rule:
            continue
        for row in rows:
            name = row['subject']
            if row['source'] != clause['id'] or not name:
                continue
            suffix = str(len(instances) + 1)
            cid, pid = 'Page' + suffix, 'PageRule' + suffix
            while cid in existing or pid in existing:
                cid += '_'
                pid += '_'
            existing.update((cid, pid))
            threshold = rule[2] + rule[3]
            target = '进入「' + name + '」'
            expected = target + '时，加载耗时超过' + threshold + '，页面展示' + rule[4] + '。'
            result['points'].append(dict(id=pid, title=name+'慢加载', expected=expected, refs=[clause['id']]))
            result['cases'].append(dict(id=cid, title=name+' · 超过'+threshold+'的加载反馈',
                precondition='能打开「'+name+'」，可控制该页响应耗时并同步记录页面跳转和首屏渲染。',
                steps=['开始带时间戳的连续采集，'+target+'并使该页加载耗时超过'+threshold+'。',
                       '核对跳转到内容就绪之间的时间差，在同一次记录中检查加载期间的画面。'],
                expected=expected, point_ids=[pid], source_refs=[clause['id']],
                plan=dict(kind='manual',platforms=['unknown'], evidence='同一次测试的页面跳转时间、首屏内容就绪时间和加载期间连续画面',
                          prerequisites=['可控慢响应和同步逐帧采集']), rule_instance=True))
            matrix[clause['id'], name]['case_ids'].append(cid)
            instances.append(cid)
    if instances:
        result['coverage']['page_case_ids'] = instances
        result['coverage']['page_batches'] = [instances[i:i+8] for i in range(0, len(instances), 8)]


def expand_coupon_tiers(result, source):
    """Expand each explicit PRD coupon tier into separate fixtures and assertions."""
    tiers = [
        (clause['id'], *match)
        for clause in source['clauses']
        for match in re.findall(r'(?m)^\s*(\d+)\s*积分兑换\s*(\d+)\s*[-－]\s*(\d+)\s*元优惠券', clause['text'])
    ]
    checkout = [clause['id'] for clause in source['clauses']
                if all(term in clause['text'] for term in ('兑好礼', '取消', '兑换成功', '积分不足'))]
    ledger = [clause['id'] for clause in source['clauses']
              if clause['text'].lstrip().startswith('积分明细') and '使用明细' in clause['text']]
    if len(tiers) != 3 or len({tier[1] for tier in tiers}) != 3 or len(checkout) != 1 or len(ledger) != 1:
        return
    ids = {entry['id'] for entry in result['cases'] + result['points']}
    matrix = {row['source']: row for row in result['coverage']['requirements'] if not row['subject']}
    fixture = '使用测试环境专用账号，可恢复积分、券库存及记录。先记录余额、流水和兑换记录。'
    reason = '需绑定此档可重置的 QA 账号和积分数据，验证兑换前后的余额、券和流水。'
    case_ids = []
    for rule_id, points, minimum, amount in tiers:
        label = f'{points} 积分兑换满 {minimum} 减 {amount} 元券'
        open_tier = f'进入「兑好礼」，找到「{label}」对应的卡片。'
        unchanged = '积分余额、积分流水和兑换记录保持原值。'
        variants = (
            ('Insufficient', '仅少 1 分', str(int(points) - 1),
             [open_tier, '查看对应券的兑换按钮和积分不足提示。', '回查余额、流水及兑换记录。'],
             '显示积分不足且不可兑换。' + unchanged, [rule_id, checkout[0]]),
            ('Cancelled', '达到门槛后取消', points,
             [open_tier, '点对应券的「兑换」，确认询问弹窗已出现，再点「取消」。', '回查余额、流水及兑换记录。'],
             '询问弹窗关闭。' + unchanged, [rule_id, checkout[0]]),
            ('Confirmed', '达到门槛后确认', points,
             [open_tier, '点「兑换」，在询问弹窗点「确认兑换」，查看结果后点「我知道了」。',
              '回查新余额、积分明细及兑换记录，复位专用账号数据。'],
             f'显示兑换成功。扣除 {points} 积分，恰好达门槛的余额变为 0。积分流水新增一条扣减，兑换记录恰好新增一张满 {minimum} 减 {amount} 元券。',
             [rule_id, checkout[0], ledger[0]]),
        )
        for key, state, balance, steps, expected, refs in variants:
            cid, pid = f'Coupon{points}{key}', f'CouponRule{points}{key}'
            if cid in ids or pid in ids:
                raise ValueError('duplicate_coupon_scenario')
            title = f'{label} · {state}'
            result['points'].append(dict(id=pid, title=title, expected=expected, refs=refs))
            result['cases'].append(dict(id=cid, title=title, precondition=f'账号初始余额为 {balance} 积分。{fixture}',
                steps=steps, expected=expected, point_ids=[pid], source_refs=refs,
                plan=dict(kind='ui', platforms=['android','ios'], evidence='兑换前后录屏及余额和流水', prerequisites=[fixture]),
                scripts={platform: dict(ready=False, reason=reason) for platform in ('android','ios')},
                rule_instance=True))
            for ref in refs:
                if ref in matrix:
                    matrix[ref]['case_ids'].append(cid)
            case_ids.append(cid)
    result['coverage']['coupon_case_ids'] = case_ids
    used_refs = {ref for point in result['points'] for ref in point['refs']}
    checks = result['checks']
    checks['unreferenced_source_ids'] = [ref for ref in checks['unreferenced_source_ids'] if ref not in used_refs]
    checks['partial'] = bool(checks['uncovered_point_ids'] or checks['unreferenced_source_ids']
                             or any(not row['case_ids'] for row in result['coverage']['requirements']))


def expand_medal_points(result, source):
    """Make separately observable cases for the documented rewards and task states."""
    from_rewards = (
        ('PrintReview', '打印评价奖励', r'打印评价奖励[+＋]([0-9]+)',
         '准备已完成且具备评价奖励资格、尚未评价的 QA 打印记录。',
         '对该 QA 打印记录提交有效评价，按规则完成审核。'),
        ('PrintCompensation', '打印失败耗材补偿', r'打印失败耗材补偿[+＋]([0-9]+)',
         '准备失败且可获得耗材补偿、尚未入账的 QA 打印记录。',
         '使用现有 QA 失败单据完成补偿触发并回读结果。'),
        ('NewMedal', '首次获得一枚勋章', r'一枚勋章[+＋]([0-9]+)',
         '准备一个尚未领取目标勋章及其积分的 QA 账号。',
         '通过指定课程或挑战的 QA 数据完成一枚新勋章。'),
    )
    work = []
    for key, title, pattern, precondition, action in from_rewards:
        matches = [(clause['id'], found[1]) for clause in source['clauses']
                   for found in re.finditer(pattern, clause['text'])]
        if len(matches) == 1:
            ref, delta = matches[0]
            work.append((key, title, ref, precondition,
                         ['记录测试账号的原余额和积分明细。', action, '回读余额和本次收入流水。'],
                         f'原余额增加 {delta} 积分，积分明细新增本笔 +{delta}，来源关联本次操作。',
                         '需绑定能恢复的 QA 单据与积分夹具，并核对对应操作及账务回读。'))
    tasks = [clause['id'] for clause in source['clauses']
             if all(term in clause['text'] for term in ('限时任务板块','活动上下线由后端控制','日常任务板块','积分说明板块'))]
    if len(tasks) == 1:
        for state, caption, expected in (
            ('Enabled', '活动上线', '限时任务显示本次活动，日常模型反馈任务和积分规则仍可见。'),
            ('Disabled', '活动下线', '下线活动从限时任务区撤下，日常模型反馈任务和积分规则仍可见。'),
        ):
            work.append(('Limited' + state, '赚积分 · ' + caption, tasks[0], f'QA 后端已配置本次{caption}。',
                         ['打开创造积分页并切到「赚积分」。', '检查限时任务、日常任务和积分规则入口。'],
                         expected, '需准备对应活动配置的可切换 QA 测试数据。'))

    case_ids = []
    for key, title, ref, precondition, steps, expected, gap in work:
        cid, pid = 'Medal' + key, 'MedalRule' + key
        if any(case['id'] == cid for case in result['cases']) or any(point['id'] == pid for point in result['points']):
            raise ValueError('duplicate_medal_scenario')
        result['points'].append(dict(id=pid, title=title, expected=expected, refs=[ref]))
        result['cases'].append(dict(id=cid, title=title, precondition=precondition, steps=steps, expected=expected,
            point_ids=[pid], source_refs=[ref], rule_instance=True,
            plan=dict(kind='ui', platforms=['android','ios'], evidence='操作前后页面和对应 QA 数据回执', prerequisites=[gap]),
            scripts={platform: dict(ready=False, reason=gap) for platform in ('android','ios')}))
        for row in result['coverage']['requirements']:
            if row['source'] == ref and not row['subject']:
                row['case_ids'].append(cid)
        case_ids.append(cid)
    result['coverage']['medal_point_case_ids'] = case_ids
    used_refs = {ref for point in result['points'] for ref in point['refs']}
    checks = result['checks']
    checks['unreferenced_source_ids'] = [ref for ref in checks['unreferenced_source_ids'] if ref not in used_refs]
    checks['partial'] = bool(checks['uncovered_point_ids'] or checks['unreferenced_source_ids']
                             or any(not row['case_ids'] for row in result['coverage']['requirements']))


def flag_open_expectations(result, source):
    if not result.get('coverage', {}).get('page_case_ids'):
        return
    clauses = ' '.join(html.unescape(re.sub('<[^>]+>', '', c['text'])) for c in source['clauses'])
    for case in result['cases']:
        if case.get('rule_instance'):
            continue
        claim = case['title'] + '。' + case['expected']
        note = None
        if re.search(r'非列举|未列举|范围外|列表外', claim) and '等' in clauses and not re.search(r'仅限|范围外|除外', clauses):
            note = '页面清单以“等”结尾。请确认其他页面是否适用，再据此判定缺陷。'
        elif (re.search(r'≤|小于等于|不超过|恰好|恰为|等于|快速加载', claim)
              and not re.search(r'≤|小于等于|不超过|恰好|等于|快速加载', clauses)):
            note = '条款只明确了超过阈值时的表现。请确认等于或低于阈值时的预期。'
        if note:
            case['review_note'] = note
            for platform in case.get('scripts', {}):
                case['scripts'][platform] = {'ready':False, 'reason':note}



AUDIT_REVISION = 'embedded-prd-coverage-review-13'


def audit_fingerprint(result):
    """Detect changes between the reviewed business facts and the draft read back later.

    Scripts and execution receipts can be added separately. They do not change
    which assertions the auditor saw or which clauses those assertions covered.
    """
    evidence = result['evidence']
    fields = ('id', 'title', 'precondition', 'steps', 'expected', 'point_ids', 'source_refs', 'plan', 'api_scenarios')
    facts = dict(source=evidence.get('source_manifest'), input=evidence.get('input_sha256'),
                 audit=evidence.get('embedded_prd_audit'), points=result.get('points'),
                 cases=[{k: case[k] for k in fields if k in case} for case in result['cases']],
                 questions=result.get('questions'), coverage=result.get('coverage'))
    encoded = json.dumps(facts, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(encoded.encode()).hexdigest()


def audit_complete(result, *, previous_snapshot=False):
    """An audit may finish with gaps. Missing responses and rules are not finished audits."""
    audit = (result.get('evidence') or {}).get('embedded_prd_audit')
    if not isinstance(audit, dict) or audit.get('completed') is not True:
        return False
    coverage = (result.get('coverage') or {}).get('requirements') or []
    ids = [row['audit_rule'] for row in coverage if row.get('audit_rule')]
    evidence = result['evidence']
    # Only historical reads and already-frozen plans may use the last QA revision.
    revision = audit.get('skill_revision')
    previous = previous_snapshot and revision == 'embedded-prd-coverage-review-12'
    if 'audit_sha256' in evidence or revision in (
            'embedded-prd-coverage-review-11', 'embedded-prd-coverage-review-12', AUDIT_REVISION):
        if (not previous and revision != AUDIT_REVISION) or evidence.get('audit_sha256') != audit_fingerprint(result):
            return False
    if previous or revision in ('embedded-prd-coverage-review-10', AUDIT_REVISION):
        review = audit.get('source_review')
        if not isinstance(review, dict) or review.get('completed') is not True or review.get('pending') != []:
            return False
        links = review.get('links')
        if (not isinstance(links, dict) or type(review.get('checked')) is not int
                or len(links) != review['checked'] or not isinstance(review.get('added'), list)):
            return False
        sources = {row['audit_rule']: row.get('source') for row in coverage if isinstance(row.get('audit_rule'), str)}
        for key, refs in links.items():
            if not isinstance(key, str) or not re.fullmatch(r'P[1-9]\d*\.[1-9]\d*', key):
                return False
            if refs != 'context' and (not isinstance(refs, list) or not refs or any(
                    not isinstance(rid, str) or sources.get(rid) != key.split('.')[0] for rid in refs)):
                return False
        if any(not isinstance(rid, str) or rid not in sources for rid in review['added']):
            return False
    return (bool(ids) and type(audit.get('rule_count')) is int
            and all(isinstance(key, str) for key in ids)
            and len(set(ids)) == len(ids) == audit['rule_count'])


def _supports(case, source):
    if not case or placeholder_expected(case):
        return False
    # Old plain-text snapshots predate source_refs. Never match P1 as a substring of P10.
    return ('source_refs' not in case or
            (isinstance(case['source_refs'], list) and source in case['source_refs']))


def review_gaps(result, required_platforms=()):
    """Return evidence gaps that must be cleared before automated approval."""
    checks = result.get('checks') or {}
    coverage = (result.get('coverage') or {}).get('requirements')
    gaps = []
    evidence = result.get('evidence') or {}
    audit = evidence.get('embedded_prd_audit')
    if isinstance(audit, dict) and audit.get('format_issues'):
        issues = audit['format_issues']
        if (isinstance(issues, list) and all(isinstance(msg, str) for msg in issues)
                and result.get('cases') and evidence.get('audit_sha256') == audit_fingerprint(result)):
            return [dict(code='design_incomplete', subject=msg) for msg in issues]
        return [dict(code='design_incomplete')]
    if not checks.get('draft_complete') or not coverage or not result.get('cases'):
        return [dict(code='design_incomplete')]
    cases = {case['id']: case for case in result['cases']}
    if len(cases) != len(result['cases']):
        return [dict(code='design_incomplete')]
    if {'embedded_prd_audit', 'audit_sha256'}.intersection(result.get('evidence') or {}) and not audit_complete(result):
        gaps.append(dict(code='design_incomplete'))
    for row in coverage:
        linked, ref = row.get('case_ids'), row.get('source', '')
        if not isinstance(linked, list) or not any(
                isinstance(cid, str) and _supports(cases.get(cid), ref) for cid in linked):
            gaps.append(dict(code='scope_uncovered', source=ref, subject=row.get('subject', '')))
    gaps.extend(dict(code='source_unused', source=ref) for ref in checks.get('unreferenced_source_ids', ()))
    gaps.extend(dict(code='point_uncovered', point=point) for point in checks.get('uncovered_point_ids', ()))
    if result.get('questions'):
        gaps.append(dict(code='expectations_unresolved', count=len(result['questions'])))
    if checks.get('partial') and not gaps:
        gaps.append(dict(code='design_incomplete'))
    admitted = set()
    for case in result['cases']:
        plan = case.get('plan') or {}
        platforms = plan.get('platforms') or []
        if plan.get('kind') != 'ui' or not platforms or case.get('review_note'):
            gaps.append(dict(code='case_not_automated', case=case['id']))
            continue
        for platform in platforms:
            if (case.get('scripts') or {}).get(platform, {}).get('ready') is True:
                admitted.add(platform)
            else:
                gaps.append(dict(code='script_not_ready', case=case['id'], platform=platform))
    gaps.extend(dict(code='platform_not_ready', platform=p) for p in sorted(set(required_platforms) - admitted))
    return gaps


# The command service stamps new design requests. A poll of an older command
# must not grant it new permission to write to AgileTC or Feishu.
DESIGN_SYNC_POLICY = 'audited_rules_95_v1'
DESIGN_SYNC_PERCENT = 95


def design_sync_coverage(result, prior, gaps, *, verified_materials=False, manual=False):
    """Measure rule coverage for design delivery only, never for review or execution.

    Recompute from the signed audit and same-source, concrete assertions. Source
    paragraphs, API diagnostics and case objections are not additional rules.
    Keep all original rows, questions and gaps for independent downstream checks.
    """
    evidence = result.get('evidence') or {}
    audit = evidence.get('embedded_prd_audit')
    if (not isinstance(audit, dict) or audit.get('skill_revision') != AUDIT_REVISION
            or audit.get('format_issues') or audit.get('reason') or audit.get('missing_rule_count') != 0
            or not audit_complete(result)):
        return {}
    cases = {case['id']: case for case in result['cases']}
    if len(cases) != len(result['cases']) or not cases:
        return {}
    held, missing = [], []
    for row in result['coverage']['requirements']:
        rule = row.get('audit_rule')
        if not rule:
            continue
        links = row.get('case_ids')
        if not isinstance(links, list) or any(not isinstance(cid, str) for cid in links) or len(set(links)) != len(links):
            return {}
        for cid in links:
            case = cases.get(cid)
            if (not case or not case.get('source_refs') or not _supports(case, row.get('source'))
                    or not case.get('steps') or not str(case.get('expected') or '').strip()):
                return {}
        if not links:
            missing.append(rule)
            held.append(dict(code='scope_uncovered', source=row['source'], subject=row.get('subject', '')))
    declared = audit.get('uncovered_rule_ids')
    if (not isinstance(declared, list) or not all(isinstance(r, str) for r in declared)
            or sorted(declared) != sorted(missing)):
        return {}
    total = audit['rule_count']
    # Never let repeated citations inflate delivery readiness. The inventory,
    # original receipts and every uncovered row stay intact. Reduce numerator
    # AND denominator only for the same independently approved proof.
    groups = audit.get('shared_proof_groups', [])
    if not isinstance(groups, list):
        return {}
    if groups:
        rows = {r['audit_rule']: r for r in result['coverage']['requirements'] if r.get('audit_rule')}
        seen = set()
        for group in groups:
            if (not isinstance(group, list) or len(group) < 2 or
                    any(not isinstance(k, str) or k not in rows or k in seen for k in group)):
                return {}
            first = rows[group[0]]
            if (not first['case_ids'] or not isinstance(first.get('text'), str)
                    or len(first['text'].strip()) < 12
                    or any(rows[k].get('text') != first['text'] or
                           sorted(rows[k]['case_ids']) != sorted(first['case_ids']) for k in group)
                    or len({rows[k]['source'] for k in group}) != len(group)):
                return {}
            seen.update(group)
            total -= len(group) - 1
    covered = total - len(missing)
    met = covered * 100 >= total * DESIGN_SYNC_PERCENT
    documented = audit.get('method') == 'documented_steps'
    revised = bool(evidence.get('revision') or prior.get('coverage_review'))
    origin = 'documented' if documented else 'revision' if revised else 'platform'
    # An ordinary gap in a rule is the only relaxation. A fully verified
    # documented review may also have questions tied to those exact materials.
    if documented and verified_materials and result.get('questions'):
        held.append(dict(code='expectations_unresolved', count=len(result['questions'])))
    remaining = [g for g in gaps if g['code'] not in
                 {'case_not_automated', 'script_not_ready', 'platform_not_ready'}]
    # This second calculation is only for offering the owner a design-only action.
    # Keep the real automatic result and percentage unchanged on the receipt.
    eligible = (((met and prior.get('design_sync_policy') == DESIGN_SYNC_POLICY)
                 or (not met and manual is True and covered > 0 and bool(missing)))
                and (verified_materials if documented else not audit.get('method'))
                and not any(audit.get(key) for key in ('unsupported_cases', 'boundary_gaps', 'pending_api_rules'))
                and not any(case.get('api_outcome_gaps') or case.get('unexpected_navigation') for case in cases.values())
                and not any(row.get('requires_correction') or row.get('audit_case') or row.get('api_case')
                            for row in result['coverage']['requirements'])
                and remaining == held)
    return dict(covered=covered, total=total, threshold=DESIGN_SYNC_PERCENT,
                met=met, eligible=eligible, missing=missing, origin=origin)
