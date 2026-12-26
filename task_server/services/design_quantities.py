"""Evaluate only the reviewed Offset history rule. Inputs are normalized case fields."""
import re


_FIRST = r'(?:首[行条]|第[一1][行条]|置顶)'
_FACTORY = r'出厂(?:值|基准|行|记录)?'
_FIXED = re.compile(f'{_FIRST}[^,。；;]{{0,10}}{_FACTORY}|{_FACTORY}[^,。；;]{{0,10}}{_FIRST}')
_ABSENT = re.compile('无出厂|没有出厂|不存在出厂|未设置出厂|出厂值为空')
_BRANCH = re.compile(rf'[,。；;](?=(?:当|若|如果)?(?:{_ABSENT.pattern}|(?:存在|有)出厂))')
_ROWS = re.compile(r'(?<![第.\d一二三四五六七八九十百])([0-9]{1,6}|十一|十二|十|九|八)(?:行|条)')
_NUMBERS = {'十二': 12, '十一': 11, '十': 10, '九': 9, '八': 8}
_EXTRA = r'另(?:列|有|加|外|含|显示|展示)|额外|其余|其他|剩余|再加|\+'
_LIMIT = r'最多|上限|至多|最大|不能超过|不超过'
_NEW_HISTORY = re.compile(r'(?:新增|增加|写入|生成)(?:一条|1条)?(?:offset)?(?:历史|记录)')
_NEGATED = re.compile(r'(?:不|未|禁止|无需|不能|不得|不应|不会|不可|没有)(?:再|自动|立即|应该|允许|会|应当|应|能|出现|显示|展示)*$')
_ADJUSTMENT = re.compile(r'调整(?:了)?offset|offset调整')


def invalid_trigger(actions):
    """An unrelated, failed or explicitly skipped adjustment cannot justify an insertion."""
    for event in _NEW_HISTORY.finditer(actions):
        before = actions[:event.start()]
        if _NEGATED.search(before[-16:]):
            continue
        _, test, tail = before.rpartition('灵敏度测试')
        if not test:
            continue
        adjustment = list(_ADJUSTMENT.finditer(tail))
        if not adjustment:
            return True
        last = adjustment[-1]
        if (re.search(r'(?:未|没有|不|无需|未进行|跳过|不做|不执行|未执行)$', tail[:last.start()])
                or re.match(r'(?:操作)?(?:失败|不成功|未成功|超时|未完成|取消)', tail[last.end():])):
            return True
    return False


def offset_history(condition, expected, limit):
    """The no-factory branch is independent and cannot prove the inclusive cap."""
    result = ('insufficient', '未提供可核对的行数。')
    for branch in _BRANCH.split(expected):
        verdict, reason = _branch(condition, branch, limit)
        if verdict == 'conflict':
            return verdict, reason
        if result[0] != 'covered':
            result = verdict, reason
    return result


def _branch(condition, expected, limit):
    if _ABSENT.search(expected) or (_ABSENT.search(condition) and not expected.startswith('有出厂')):
        if re.search(r'不(?:再)?(?:展示|显示)|隐藏|不含', expected):
            return 'consistent', '无出厂值，不展示出厂行。'
        return 'insufficient', '无出厂值时不推断其余记录上限。'
    fixed = bool(_FIXED.search(expected))
    if re.search(r'不(?:包)?含(?:1行|一行)?出厂|不(?:显示|展示)出厂', expected):
        return 'conflict', '有出厂值时，首行出厂基准计入总行数。'
    proof = ''
    for row in _ROWS.finditer(expected):
        raw = row[1]
        count = int(raw) if raw.isdigit() else _NUMBERS[raw]
        before = expected[max(0, row.start()-15):row.start()]
        after = expected[row.end():row.end()+15]
        if _NEGATED.search(before) or re.search(r'(?:日志|通知|消息|告警|指令)[^,;。；]{0,5}$', before):
            continue
        additional = (re.search(f'({_EXTRA})(?:最近|最新|保留|显示|展示)*$', before)
                      or re.match(f'.{{0,6}}(?:{_EXTRA})(?:首行|一行|1行)?出厂', after)
                      or re.match(r'(?:最新|最近)?(?:成功)?(?:offset)?调整', after)
                      or re.search(r'(?:最近|最新)$', before))
        cap = bool(re.search(f'(?:{_LIMIT})(?:为|显示|展示|保留)?$', before))
        if additional and ('出厂' in expected or '出厂' in condition):
            total = 1 + count
            equation = f'1 + {count} = {total}'
            if total > limit or (cap and total != limit):
                return 'conflict', f'{equation}，含出厂行的上限为 {limit} 行。'
            if fixed and total == limit:
                proof = equation
        elif cap or re.search(r'(?:共|合计|总计|显示|展示|总数为)$', before) or fixed:
            if count > limit or (cap and count != limit):
                return 'conflict', f'总行数 {count} 与上限 {limit} 行不符。'
            if fixed and count == limit and not additional and not proof:
                proof = f'固定首行计入 {limit} 行。'
    if proof and not re.search('待确认|可能|是否|[?？]', expected):
        return 'covered', proof
    return 'insufficient', '需明确出厂基准固定首行，以及含首行的总数或剩余记录数。'
