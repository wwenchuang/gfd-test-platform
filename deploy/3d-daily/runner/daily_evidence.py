"""Check independent assertion frames. The model alone cannot confirm history restoration."""
from datetime import datetime
import json
import re
import subprocess

DEVICE = 'EP3-9888E0094F2A'
STAMP = re.compile(r'20\d\d-\d\d-\d\d\s*\d\d:\d\d:\d\d')
NUMBER = re.compile(r'打印编号\s*[:：]\s*([0-9]{19})(?![0-9])')


class Inconclusive(ValueError):
    pass


def records(rows):
    headers = [r['text'].strip().rstrip('~～∨⌄、 ').strip() for r in rows
               if .11 < r['y'] < .18 and '-' in r['text']]
    # Only the full label may have a joined lower-case disclosure glyph.
    if headers == [DEVICE + 'v'] and any(
            .11 < r['y'] < .18 and r['x'] < .65 and r['text'].strip() == DEVICE + 'v' for r in rows):
        headers = [DEVICE]
    if headers != [DEVICE]:
        raise Inconclusive('device')
    times = sorted((r['y'], r['text'].strip()) for r in rows
                   if r['y'] >= .18 and STAMP.fullmatch(r['text'].strip()))
    ids = [(r['y'], NUMBER.search(r['text'])) for r in rows if '打印编号' in r['text']]
    if not ids or not times or len(ids) > len(times):
        raise Inconclusive('unreadable')
    observed = {}
    for index,(y,raw) in enumerate(times):
        if y > .84 and index == len(ids):
            break  # next card cut off below the viewport
        names = [re.sub(r'^[•·●\s]+','',r['text']).strip() for r in rows
                 if .025 < r['y']-y < .09 and r['x'] < .55]
        numbers = [m[1] for pos,m in ids if .13 < pos-y < .207 and m]
        if len(numbers)!=1 or len(names)!=1 or not names[0]:
            raise Inconclusive('unreadable')
        if numbers[0] in observed:
            raise Inconclusive('duplicate')
        try:
            stamp = datetime.strptime(''.join(raw.split()),'%Y-%m-%d%H:%M:%S')
        except ValueError:
            raise Inconclusive('unreadable') from None
        observed[numbers[0]]=(names[0], stamp)
    if not observed or len(observed)!=len(ids):
        raise Inconclusive('unreadable')
    dates = [v[1] for v in observed.values()]
    if dates != sorted(dates,reverse=True):
        raise Inconclusive('order')
    return observed


def compare(frames, owner):
    try:
        if len(frames)!=3 or not owner:
            raise Inconclusive('unreadable')
        before, mine, restored = [records(frame) for frame in frames]
        others={i for i,(name,_) in before.items() if name!=owner}
        if not others:
            raise Inconclusive('sample')
        if (others.intersection(mine) or any(name!=owner for name,_ in mine.values())
                or any(mine.get(i)!=row for i,row in before.items() if row[0]==owner)):
            raise Inconclusive('membership')
        if list(restored.items())!=list(before.items()):
            raise Inconclusive('reset')
        return dict(passed=True, reason='ok', counts=list(map(len,(before,mine,restored))))
    except Inconclusive as error:
        return dict(passed=False, reason=str(error))


def check_report(report, ocr, owner):
    raw=report.read_text()
    mark,=re.finditer(r'<script type="midscene_web_dump"\s+[^>]*>', raw)
    group=json.loads(raw[mark.end():raw.index('</script>',mark.end())])
    refs=[]
    for step in group['executions']:
        if '打印编号' not in step['name']:
            continue
        for task in step['tasks']:
            if task['subType']!='Assert':
                continue
            ref=next(r['screenshot']['id'] for r in task['recorder'] if r['type']=='screenshot')
            if not re.fullmatch(r'[a-zA-Z0-9_-]+',ref):
                raise Inconclusive('unreadable')
            path,=(report.parent/'screenshots').glob(ref+'.*')
            refs.append(path)
    if len(refs)!=3 or len(set(refs))!=3:
        raise Inconclusive('unreadable')
    screens=[json.loads(subprocess.check_output([str(ocr),str(path)],timeout=12)) for path in refs]
    return dict(compare(screens,owner), frames=[path.name for path in refs])
