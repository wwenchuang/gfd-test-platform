"""Check D09 against its actual assertion screenshots, offline on the Runner Mac."""
from difflib import SequenceMatcher
from pathlib import Path
import json
import re
import subprocess


def phrases(screen):
    # Locate the recommendation area relative to its heading, excluding voice & input rows.
    headers = [v for v in screen if '点一个试试看' in ''.join(v['text'].split())]
    if len(headers) != 1:
        return []
    y = headers[0]['y']
    choices = []
    for line in sorted(screen, key=lambda item: item['y']):
        if not (0.027 < line['y'] - y < 0.245 and 0.1 < line['x'] < 0.85):
            continue
        text = re.sub(r'[^\u4e00-\u9fff0-9a-zA-Z]', '', line['text'])
        if len(text) >= 4:
            choices.append(text)
    return choices


def compare(before, after):
    a, b = phrases(before), phrases(after)
    enough = min(len(a), len(b)) >= 2
    unique = all(len(v) == len(set(v)) for v in (a, b))
    # A shuffle, punctuation or a single OCR slip must not count as a new recommendation.
    changed = any(all(SequenceMatcher(None, s, t).ratio() < 0.74 for t in a) for s in b)
    return dict(before=a, after=b, readable=enough, distinct=unique, changed=changed,
                passed=enough and unique and changed)


def read_frame(ocr, path):
    cmd = [str(ocr), str(path)]
    try:
        raw = subprocess.check_output(cmd, timeout=15)
    except subprocess.TimeoutExpired:
        # Same immutable assertion screenshot. Never trigger another refresh.
        raw = subprocess.check_output(cmd, timeout=15)
    return json.loads(raw)


def check_report(report, ocr):
    report = Path(report)
    raw = report.read_text()
    mark, = re.finditer(r'<script type="midscene_web_dump"\s+[^>]*>', raw)
    group = json.loads(raw[mark.end():raw.index('</script>', mark.end())])
    shots = []
    refresh = False
    for step in group['executions']:
        if step['name'].startswith('Tap') and '换一换' in step['name']:
            if refresh or len(shots) != 1:
                raise ValueError('unexpected refresh sequence')
            refresh = True
        for task in step['tasks']:
            if task['subType'] != 'Assert' or '换一换' not in step['name']:
                continue
            if task['status'] != 'finished' or task['output'] is not True:
                raise ValueError('assertion not confirmed')
            shot = next(v['screenshot']['id'] for v in task['recorder'] if v['type'] == 'screenshot')
            if not re.fullmatch('[a-zA-Z0-9_-]+', shot):
                raise ValueError('unexpected screenshot id')
            path, = (report.parent / 'screenshots').glob(shot + '.*')
            shots.append(path)
    if not (refresh and len(shots) == 2 and shots[0] != shots[1]):
        raise ValueError('two distinct assertion frames required')
    frames = [read_frame(ocr, f) for f in shots]
    return dict(compare(*frames), frames=[f.name for f in shots])


def certify(record, ocr):
    """Retain the unaltered Midscene result alongside the extra business verdict."""
    if record['id'] == 'D44' and record['status'] == 'passed':
        from print_filter import certify as certify_print_filter
        return certify_print_filter(record, ocr)
    if record['id'] != 'D09' or record['status'] != 'passed':
        return record
    path = Path(record['report_path'])
    dest = Path(record['attempt_root']) / 'recommendation.json'
    raw = json.loads(dest.read_text()) if dest.exists() else None
    if not raw or raw.get('report') != path.name:
        raw = dict(check_report(path, ocr), report=path.name)
        dest.write_text(json.dumps(raw, ensure_ascii=False, indent=2))
    if raw['passed']:
        return dict(record, comparison=raw)
    reason = '推荐词未更新或有重复' if raw['readable'] else '未取得两组可辨认的推荐词'
    return dict(record, comparison=raw, status='failed' if raw['readable'] else 'blocked', error=reason)
