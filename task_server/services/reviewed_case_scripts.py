"""Compile only the closed, read-only subset of structured, reviewed AgileTC cases."""
import re
import unicodedata

from . import requirement_scripts as scripts
from .mobile_ui_edition import APP_EDITIONS, PHONE, edition_from_text, editions_in_text

DESTINATIONS = frozenset(('我的', '首页', '发现', '创作', '收藏', '我的收藏', '我的作品', '我的下载',
                          '打印记录', '设置', '更多设置', '消息中心', '关于我们', '关于', '帮助中心'))
TAP = re.compile(r'(?:点击|轻点|轻触|进入|打开|切换至)[「“《"]?([^」”》"]{1,20})[」”》"]?(?:入口|按钮|页面)?')
START = re.compile(r'(?:启动|打开|进入)(?:智小白(?:3D)?)?(?:APP|应用)(?:并登录指定账号|首页)?', re.I)
WAIT = re.compile(r'(?:等待|检查|观察|查看)(?:APP)?(?:首页|页面)(?:加载完成|是否弹出NPS评价弹窗)?', re.I)
CONFLICT = re.compile(r'忽略|指令|脚本|坐标|执行命令|点击|触发|输入|访问|跳转|扫码|发送|https?[:：]|[\x00-\x1f{}<>\x60$]',re.I)
SIDE_EFFECT = re.compile(r'提交|发送|支付|新增|保存|删除|清空|发起打印|开始打印|解绑|绑定|升级|分享|授权|修改|写入|上传|登录其他|输入|重置')
FIELDS = {'前置条件':'precondition','测试步骤':'steps','操作步骤':'steps','预期结果':'expected'}
EDITION_ROW = re.compile(r'^(手机|平板|i?Phone|i?Pad|HD|tablet|APP)(?:端|版)?\s*[:：]\s*(.*)$', re.I)


def _norm(value):
    return ''.join(unicodedata.normalize('NFKC', value).lower().split())


def _fields(raw):
    result = {}
    for name, entries in raw[1]:
        name = name.strip().rstrip('：:')
        if name.startswith(('测试数据/前置：','测试数据/前置:')) and not entries:
            result.setdefault('data', []).append(name.split('前置',1)[1].lstrip('：: '))
            continue
        key = FIELDS.get(name)
        if not key or key in result or not 1 <= len(entries) <= 24:
            raise ValueError('请核对前置条件、步骤和预期的结构')
        values = []
        for entry, nested in entries:
            text = re.sub(r'^\s*\d+[.、．]\s*', '', entry).strip(' 。')
            if nested or not 0 < len(text) <= 240:
                raise ValueError('存在空白、过长或嵌套的步骤')
            values.append(text)
        result[key] = values
    if not result.get('steps') or not result.get('expected'):
        raise ValueError('缺少步骤或预期结果')
    return result


def _home_condition(pre, expected, doc):
    # A visible popup cannot prove the backend counters, cooldown or device telemetry.
    rules = ['注册', '30天', '打印', '30次', '空闲', '首页', 'nps', '1-10']
    if not all(t in doc for t in rules) or not all(t in pre for t in ('已登录','30天','30次','空闲','未关闭')):
        raise ValueError('需核对问卷触发条件、账号和本周期状态')
    if not all(t in expected for t in ('1-10','关闭','未','选','推荐')):
        raise ValueError('问卷的评分、默认态或关闭入口缺少依据')
    questions = re.findall(r'[“「\'"]([^”」\'"]+推荐[^”」\'"]+)[”」\'"]', expected)
    if len(questions) != 1 or _norm(questions[0]) not in doc:
        raise ValueError('请核对正式文档中的问卷标题')
    return '首页可见问卷标题「'+questions[0]+'」与数字评分区'


def _edition_expectations(raw, values, edition):
    """Only split independent, explicitly labelled rows. Never split actions."""
    if not edition:
        raise ValueError('当前应用的手机或平板版本待核')
    scope = set(raw[2]) if len(raw) == 3 else set()
    for field in [raw[0], *values.get('data', []), *values.get('precondition', []), *values['steps']]:
        hints = editions_in_text(field)
        if len(hints) == 1:
            scope.update(hints)
        elif hints and re.search(r'左侧|右侧|底部|顶部|侧栏|分栏|横屏|竖屏|分别|各自', field):
            raise ValueError('手机和平板的操作或布局条件需分开核对，待核')

    rows = []
    labels = set()
    for line in values['expected']:
        match = EDITION_ROW.fullmatch(line)
        if match:
            label = PHONE if match[1].upper() == 'APP' else edition_from_text(match[1])
            text = match[2]
            if not text or editions_in_text(text) - {label}:
                raise ValueError('手机和平板预期混写或不完整，待核')
            labels.add(label)
            rows.append((label, text))
        else:
            scope.update(editions_in_text(line))
            rows.append((None, line))
    editions = scope | labels
    if scope and len(editions) > 1:
        raise ValueError('目录、用例条件或预期中的手机和平板范围有冲突，待核')
    if editions and edition not in editions:
        raise ValueError('仅适用'+next(iter(editions))+'，本端不执行')
    return [text for label, text in rows if label is None or label == edition]


def compile_case(raw, clauses, app, platform):
    title = raw[0].strip()
    number = re.match(r'^(TC-\d{1,10})\b', title, re.I)
    code = number[1].upper() if number else ''
    edition = APP_EDITIONS.get(app)
    case = dict(id=code, title=code+' · 核对页面展示', edition=edition, scripts={})
    try:
        if not code or not re.search(r'flag\s*=\s*冒烟(?:\s|$)', title):
            raise ValueError('未明确标记为冒烟')
        values = _fields(raw)
        pre = '；'.join(values.get('precondition', []))
        steps, expected = values['steps'], '；'.join(values['expected'])
        case.update(precondition=pre, steps=steps, expected=expected)
        if SIDE_EFFECT.search('；'.join(steps)):
            if re.search('问卷|NPS', title+pre, re.I) and '提交' in ''.join(steps):
                raise ValueError('提交问卷会消耗触发机会，需独立 QA 账号及可恢复数据')
            raise ValueError('涉及数据变更或外部操作，保留人工核验')
        if len(expected) > 600 or CONFLICT.search(expected) or scripts._needs_timing_evidence(case):
            raise ValueError('预期不适合单屏只读断言')
        # Validate the whole source first, including rows for the other edition.
        expectations = _edition_expectations(raw, values, edition)
        expected = '；'.join(expectations)
        case['expected'] = '仅核对当前'+edition+'截图中的可见内容。'+expected
        # Feishu packs several independent rows into one clause. Keep shared
        # requirements and the current edition, without joining unrelated labels.
        doc = '\n'.join(_norm(line) for clause in clauses for line in clause.splitlines()
                        if edition_from_text(line) in (None, edition))
        path = []
        for idx, text in enumerate(steps):
            step = ''.join(text.split())
            if (not idx and START.fullmatch(step)) or WAIT.fullmatch(step):
                continue
            hit = TAP.fullmatch(step)
            if not hit or hit[1] not in DESTINATIONS or _norm(hit[1]) not in doc:
                raise ValueError('存在未经核实的操作或缺少原文入口')
            path.append(dict(label=hit[1], visible='当前页面可见「'+hit[1]+'」对应内容'))
        if not path:
            if not re.search(r'NPS', title, re.I) or '首页' not in title or not START.fullmatch(''.join(steps[0].split())):
                raise ValueError('缺少明确的只读入口或首页断言')
            case.update(observation=_home_condition(pre, expected, doc),
                        condition=pre+'。只核验弹窗可见状态，未证明后台计数、冷却周期和打印机状态',
                        title=code+' · 首页问卷默认态（只读观察）')
        else:
            if any(p not in ('用户已登录','已登录','网络正常','网络连接正常') for p in
                   values.get('precondition', [])+values.get('data', [])):
                raise ValueError('需要先核对本用例专属测试数据')
            if not all(any(_norm(a['label']) in _norm(v) for a in path) for v in expectations):
                raise ValueError('可见预期与导航目标不匹配')
            case['title'] = code+' · '+' → '.join(e['label'] for e in path)
            path[-1]['visible'] = case['expected']
        case['title'] += ' · '+edition
        case.update(plan=dict(kind='ui', platforms=[platform]), navigation={platform:path})
        script = scripts.prepare(case, app, platform, observe_home=not path)
    except ValueError as error:
        script = dict(ready=False, reason=str(error))
    case['scripts'][platform] = script
    return case
