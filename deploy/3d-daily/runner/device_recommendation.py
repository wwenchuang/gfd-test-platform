"""D62. Tie all three assertion screenshots to one device recommendation."""
import json
from pathlib import Path
import re
import subprocess
from unicodedata import normalize

# Detail fields independently checked on the latest models list or historical fixture.
KNOWN = {
    '飘逸鬃毛独角兽雕塑': ('飘逸鬃毛独角兽雕塑.obj', 39, (69, 100, 64)),
    '迷你斗兽场': ('迷你罗马斗兽场.obj', 2, (25, 9, 25)),
}


def clean(s):
    return ''.join(normalize('NFKC', s).split())


def one(lines, word):
    row, = [r for r in lines if word in clean(r['text'])]
    return row['y']


def first(lines):
    top = one(lines, '今天想打印点什么')
    bottom = one(lines, '最近打印')
    item, = [clean(r['text']) for r in lines
             if top+.08 < r['y'] < bottom-.014 and .04 < r['x'] < .34]
    return item


def file_line(text):
    # NFKC converts circled digits into normal digits. Strip only the
    # separate spool icon before a complete mass, never part of a number.
    text = re.sub(r'^\s*[①-⑳]\s+(?=\d+(?:\.\d+)?\s*g\s*材料)', '', text)
    return clean(text)


def fields(lines):
    bar = one(lines, '模型文件')
    title, = [clean(r['text']) for r in lines
              if bar-.135 < r['y'] < bar-.065 and r['x'] < .65]
    body = ''.join(file_line(r['text']) for r in sorted(lines, key=lambda v:(v['y'], v['x']))
                   if bar+.02 < r['y'] < bar+.188)
    filename, = re.findall(r'[\w.()-]+\.(?:obj|stl|3mf)', body, re.I)
    weight, = re.findall(r'(\d+(?:\.\d+)?)g材料', body)
    minutes = re.findall(r'(\d+)(?:分钟|小时|秒)', body)
    sizes = re.findall(r'(\d+(?:\.\d+)?)mm\(([XYZ])\)', body)
    if not any(map(int,minutes)) or ''.join(a for _,a in sizes) != 'XYZ':
        raise ValueError('missing time or dimensions')
    return title, (filename, float(weight), tuple(float(x) for x,_ in sizes))


def compare(before, detail, after):
    try:
        a, b = first(before), first(after)
        name, values = fields(detail)
    except (ValueError, TypeError, KeyError):
        return dict(readable=False, passed=False)
    filename, grams, dims = values
    matches = len(a) >= 2 and a == b and (a == name or
        (len(a.rstrip('.…')) >= 5 and name.startswith(a.rstrip('.…'))))
    if name in KNOWN:
        exact = KNOWN[name] == values
    else:
        exact = Path(filename).stem == name and grams > 0 and min(dims) > 0
    return dict(passed=matches and exact, readable=True, first=a, returned=b,
                title=name, file=filename, grams=grams, xyz=dims, known=name in KNOWN)


CARD_ASSERT = ('主模型大图和标题清晰，打印分盘或模型文件区域至少一张卡片有实际模型缩略图和名称，'
               '不能用下方其他推荐替代，没有加载失败或空白占位')


def compare_cards(before, detail, after):
    """The successful visual assertion checks the thumbnail. Verify independent text evidence."""
    try:
        # A title match cannot override a visibly offline or busy printer.
        # Only inspect the device status row, never a recommendation title.
        for screen in (before, after):
            if any(.15 < r['y'] < .21 and r['x'] < .55
                   and re.fullmatch(r'[•·●]?((?:已)?离线|工作中|打印中)', clean(r['text']))
                   for r in screen):
                return dict(readable=True, passed=False, reason='device_state')
        if any(re.search('加载失败|网络错误|加载中|暂无数据|请重试', clean(r['text']))
               for screen in (before, detail, after) for r in screen):
            raise ValueError('incomplete view')
        a, b = first(before), first(after)
        bar, = [r['y'] for r in detail if r['x'] < .55 and
                clean(r['text']) in ('模型文件', '模型亥件', '打印分盘')]
        title, = [clean(r['text']) for r in detail
                  if bar-.135 < r['y'] < bar-.065 and r['x'] < .65]
        names = [clean(r['text']) for r in detail if bar+.02 < r['y'] < bar+.088
                 and .18 < r['x'] < .89]
        if not any(re.search(r'[一-鿿a-zA-Z0-9]', n) and not re.search(
                r'推荐|查看全部|打印设置|^约?\d+(?:分钟|小时|秒|mm|g)|材料$|^[-.]+$', n)
                   for n in names):
            raise ValueError('missing model card')
        if any(not n or '...' in n or n in ('未知', 'NONE', '暂无内容') for n in (a, title, b)):
            raise ValueError('unreadable title')
    except (ValueError, KeyError, TypeError):
        return dict(readable=False, passed=False)
    return dict(passed=a == title == b, readable=True, first=a, returned=b, title=title)


def screenshot(report, item):
    key = item['screenshot']['id']
    if item.get('type') != 'screenshot' or not re.fullmatch(r'[a-zA-Z0-9_-]+', key):
        raise ValueError('invalid screenshot id')
    path, = (report.parent / 'screenshots').glob(key + '.*')
    if path.is_symlink() or not path.is_file() or not path.stat().st_size:
        raise ValueError('missing screenshot')
    return path


def native_device_frames(report, step):
    # Android verifies the selected device in the list, then returns to detail.
    # Its native check emits a two-frame log in place of the first AI assertion.
    content = '当前设备标记同行完整显示 EP3-9888E0094F2A，已返回设备详情'
    task, = step['tasks']
    if (step.get('description') != content or task.get('type') != 'Log'
            or task.get('subType') != 'Screenshot' or task.get('status') != 'finished'
            or task.get('param', {}).get('content') != content
            or [r.get('description') for r in task['recorder']] != ['当前设备选中行', '返回后设备详情']):
        raise ValueError('device evidence mismatch')
    return [screenshot(report, r) for r in task['recorder']]


def check_report(report, ocr):
    report = Path(report)
    raw = report.read_text()
    mark, = re.finditer(r'<script type="midscene_web_dump"\s+[^>]*>', raw)
    steps = json.loads(raw[mark.end():raw.index('</script>',mark.end())])['executions']
    shots, prompts, native = [], [], []
    for step in steps:
        if step.get('name') == 'Log - 指定设备完整编号核对':
            if shots or native:
                raise ValueError('duplicate or late device evidence')
            native = native_device_frames(report, step)
            prompts.append(step['description'])
            continue
        for task in step['tasks']:
            if task['subType'] != 'Assert':
                continue
            if task['status'] != 'finished' or task['output'] is not True:
                raise ValueError('missing successful assertion')
            item = next((r for r in task['recorder'] if r.get('type') == 'screenshot'), None)
            if not item:
                raise ValueError('missing assertion screenshot')
            shots.append(screenshot(report, item))
            prompts.append(task.get('param', {}).get('dataDemand', ''))
    if native:
        if len(shots) != 4 or prompts[3] != CARD_ASSERT or len(set(native + shots)) != 6:
            raise ValueError('unexpected native device assertions')
    if len(prompts)!=5 or len(set(shots[-3:]))!=3:
        raise ValueError('expected device, idle, first model, file and return assertions')
    rows = [json.loads(subprocess.check_output([str(ocr),str(path)],timeout=10)) for path in shots[-3:]]
    check = compare
    if prompts[3] == CARD_ASSERT:
        if not ('EP3-9888E0094F2A' in prompts[0] and '空闲' in prompts[1]
                and '「今天想打印点什么」下方第一张卡片' in prompts[2]
                and prompts[4].startswith('已返回当前设备') and '第一张卡片' in prompts[4]):
            raise ValueError('unexpected assertion order')
        check = compare_cards
    evidence = dict(check(*rows), frames=[p.name for p in shots[-3:]])
    if native:
        evidence['device_frames'] = [f.name for f in native]
    return evidence
