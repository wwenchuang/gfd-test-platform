"""Read-only evidence adapter. URLs, filenames and HTML scripts are never followed or run."""
import base64
from collections import Counter
from contextlib import closing, contextmanager
from functools import lru_cache
import hashlib
from io import BytesIO
import json
import re
import sqlite3
import time

try:
    from PIL import Image, ImageChops, ImageDraw
except ImportError:  # A missing optional image codec must not stop the rest of the platform from booting.
    Image = None
from . import ui_execution_store
from .ui_business_outcome import is_preflight_blocked
from .ui_report_replay import ReportData
from .ui_report_storage import unpack_html
from .ui_screenshot_replay_names import action_labels

BASE = '/api/visual-regression'
MAX_IMAGE = 5 * 1024 * 1024
MAX_REPLAY = 24 * 1024 * 1024
MAX_PIXELS = 6_000_000
MAX_STEPS = 60
CHANNEL_DELTA = 24


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def url(kind, key):
    return f'{BASE}/image?kind={kind}&id={key}'


@contextmanager
def source():
    path = ui_execution_store.default_db_path()
    if not path.is_file() or path.is_symlink():
        raise FileNotFoundError()
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=1)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA query_only=ON')
        # Exclude skipped attempts before LIMIT, including legacy Runner receipts.
        db.create_function('is_guard', 1, lambda message: int(is_preflight_blocked(
            {'block_message': message})), deterministic=True)
        yield db


def attempts(owner, *, app='', platform='', batch='', attempt='', case='', offset=0, limit=12,
             allowed='*', since=0):
    clauses = ['b.owner_user_id=?', 'c.finished_ns>=?', 'b.execution_settled=1', "b.report_status='ready'",
               "c.platform IN ('android','ios')", "c.status IN ('passed','failed')",
               "c.job_id<>''", "c.runner_id<>''", "c.device_id<>''", "c.finished_ns>0",
               "COALESCE(c.block_code,'')<>'fixture_preflight'",
               "is_guard(c.block_message)=0",
               "CASE WHEN COALESCE(c.result_json,'')='' THEN 1 WHEN json_valid(c.result_json) "
               "THEN COALESCE(json_extract(c.result_json,'$.business_executed'),1)<>0 "
               "AND is_guard(json_extract(c.result_json,'$.stderr'))=0 ELSE 0 END"]
    params = [owner, since]
    for column, value in (('b.app_id', app), ('c.platform', platform), ('b.ui_batch_id', batch),
                          ('c.attempt_id', attempt), ('c.case_id', case)):
        if value:
            clauses.append(column + '=?')
            params.append(value)
    if allowed != '*':
        if not allowed:
            return []
        clauses.append('b.app_id IN (' + ','.join('?' for _ in allowed) + ')')
        params.extend(allowed)
    # Keep dashboard pagination on the creation-time index. The worker instead needs
    # retries in older batches, so seek by owner/app, then batch/case, and only order
    # matching attempts in the requested finish-time window. No execution DB migrations.
    source_tables = 'batches b JOIN case_attempts c USING(ui_batch_id)'
    ordering = 'b.created_ns DESC,b.ui_batch_id,c.attempt_no DESC,c.attempt_id'
    if since and app and case:
        source_tables = ('batches b INDEXED BY batches_actor_app_time CROSS JOIN '
                         'case_attempts c INDEXED BY attempts_batch_case_device USING(ui_batch_id)')
        ordering = 'c.finished_ns DESC,c.attempt_id'
    query = '''SELECT b.app_id,b.created_ns,b.ui_batch_id batch_id,c.attempt_id,c.case_id,c.case_revision,
        c.platform,c.status,c.finished_ns,c.attempt_no,s.metadata_json,b.owner_user_id
        FROM ''' + source_tables + '''
        JOIN snapshots s ON s.snapshot_id=c.snapshot_id AND s.ui_batch_id=b.ui_batch_id AND s.case_id=c.case_id
            AND s.case_revision=c.case_revision
        WHERE ''' + ' AND '.join(clauses) + '''
        ORDER BY ''' + ordering + ' LIMIT ? OFFSET ?'
    with source() as db:
        if since:
            deadline = time.monotonic() + 1.5
            db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 10000)
        rows = [dict(row) for row in db.execute(query, (*params, limit, offset))]
        # The scanner can retry a prior evidence gap after a new archive is published.
        # Older deployments may not yet have report heads. Do not migrate the UI store.
        if since and rows and db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ui_report_heads'").fetchone():
            ids = list({row['batch_id'] for row in rows})
            revisions = dict(db.execute('SELECT ui_batch_id, report_revision FROM ui_report_heads '
                                        'WHERE ui_batch_id IN (' + ','.join('?' for _ in ids) + ')', ids))
            for row in rows:
                revision = revisions.get(row['batch_id'])
                if revision:
                    row['archive_key'] = digest(revision)
        return rows


def _image(blob):
    if not blob or len(blob) > MAX_IMAGE:
        raise ValueError()
    with Image.open(BytesIO(blob), formats=['PNG', 'JPEG', 'WEBP']) as im:
        if im.width * im.height > MAX_PIXELS or max(im.size) > 5000 or getattr(im, 'is_animated', False):
            raise ValueError()
        if im.mode in ('RGBA', 'LA') or 'transparency' in im.info:
            rgba = im.convert('RGBA')
            im = Image.alpha_composite(Image.new('RGBA', im.size, 'white'), rgba)
        out = im.convert('RGB')
        out.info.clear()
        return out


def preview(blob):
    buf = BytesIO()
    _image(blob).save(buf, 'PNG', compress_level=2)
    return buf.getvalue()


def visible_area(size, masks):
    visible = Image.new('L', size, 255)
    draw = ImageDraw.Draw(visible)
    for rect in masks:
        x, y = rect['x'], rect['y']
        draw.rectangle((x, y, x + rect['width'] - 1, y + rect['height'] - 1), fill=0)
    count = visible.histogram()[255]
    if count * 10 < size[0] * size[1] * 7:
        raise ValueError('忽略区域不得超过画面的 30%')
    return visible, count


def compare(reference, current, masks, percent):
    old, new = _image(reference), _image(current)
    if old.size != new.size:
        return 'incomparable', None, None
    red, green, blue = ImageChops.difference(old, new).split()
    delta = ImageChops.lighter(red, ImageChops.lighter(green, blue))
    visible, count = visible_area(old.size, masks)
    changed = ImageChops.darker(delta, visible).point(lambda value: 255 if value > CHANNEL_DELTA else 0)
    ratio = changed.histogram()[255] * 100 / count
    output = new.convert('L').point(lambda p: 130 + p * 0.45).convert('RGB')
    output.paste('#d32040', mask=changed)
    output.paste('#92a5bf', mask=ImageChops.invert(visible))
    buf = BytesIO()
    output.save(buf, 'PNG', compress_level=2)
    return ('changed' if ratio > percent else 'matched'), round(ratio, 6), buf.getvalue()


@lru_cache(maxsize=1)
def _replay(content):
    # Reuse the existing allow-listed, input-redacted labels. No renderer or URL handling.
    parser = ReportData()
    parser.feed(content.decode('utf-8'))
    parser.close()
    labels, blobs = {}, {}
    for attrs, raw in parser.blocks:
        if attrs['type'] == 'midscene_web_dump':
            if len(raw) > 4 * 1024 * 1024:
                raise ValueError()
            for key, rank, step in action_labels(json.loads(raw)):
                if rank > labels.get(key, (0, ''))[0]:
                    labels[key] = rank, step
                elif labels[key] != (rank, step) and labels[key][0] == rank:
                    labels[key] = rank, ''
        elif attrs['type'] == 'midscene-image':
            key = attrs.get('data-id')
            if key in blobs:
                raise ValueError()
            header, _, text = raw.strip().partition(',')
            if header in {'data:image/png;base64', 'data:image/jpeg;base64', 'data:image/webp;base64'}:
                if len(text) <= MAX_IMAGE * 4 // 3 + 8:
                    blobs[key] = base64.b64decode(''.join(text.split()), validate=True)
    # Repeated actions need an occurrence within the frozen step list.
    steps = [(step, blobs[key]) for key, (_, step) in labels.items() if step and key in blobs]
    if len(steps) > MAX_STEPS:
        raise ValueError()
    counts, index = Counter(label for label, _ in steps), Counter()
    frames = []
    for label, blob in steps:
        index[label] += 1
        suffix = f' · {index[label]}/{counts[label]}' if counts[label] > 1 else ''
        frames.append((label + suffix, blob))
    return frames


def scope(row):
    fields = ('batch_id', 'attempt_id', 'app_id', 'platform', 'case_id', 'case_revision', 'attempt_no', 'status')
    try:
        meta = json.loads(row['metadata_json'])
    except (TypeError, ValueError, RecursionError):
        meta = {}
    if not isinstance(meta, dict):
        meta = {}
    if row.get('archive_key'):
        fields += ('archive_key',)
    return {**{k: row[k] for k in fields}, 'case_name': str(meta.get('task_name') or row['case_id'])[:128],
            'created_ms': row['finished_ns'] // 1_000_000, 'finished_ns': str(row['finished_ns'])}


def _original(kind, stored, artifact_id, limit):
    """Replay IDs cover the original HTML, regardless of its at-rest encoding."""
    if len(stored) > limit:
        return None
    raw = unpack_html(stored, artifact_id, limit=limit) if kind == 'html' else stored
    if raw is not None:
        checksum = hashlib.sha256(kind.encode() + b'\0')
        checksum.update(raw)
        if checksum.hexdigest() != artifact_id:
            raise ValueError('artifact_corrupt')
    return raw


def frames(row, warnings, budget):
    info = scope(row)
    result, labels = {}, {}
    with source() as db:
        artifacts = db.execute('''SELECT a.artifact_id,a.kind,length(a.content) AS size,n.caption
            FROM ui_report_evidence e JOIN ui_report_artifacts a USING(ui_batch_id,artifact_id)
            LEFT JOIN ui_screenshot_names n USING(attempt_id,artifact_id)
            WHERE e.ui_batch_id=? AND e.attempt_id=?
            AND (a.kind='html' OR (a.kind IN ('png','jpg') AND trim(n.caption)<>''))
            ORDER BY a.kind='html' DESC, e.created_ns DESC LIMIT ?''',
            (row['batch_id'], row['attempt_id'], MAX_STEPS + 2)).fetchall()
        # Never resolve a label from a truncated subset. A later attachment could
        # contradict an apparently unique screenshot from the same attempt.
        if len(artifacts) > MAX_STEPS + 1 or sum(item['size'] for item in artifacts) > budget[0]:
            warnings.add('该次尝试的可用附件超过读取上限，无法确认步骤截图唯一。请按批次核对。')
            return []
        seen = set()
        for entry in artifacts:
            kind, aid, size = entry['kind'], entry['artifact_id'], entry['size']
            limit = min(budget[0], MAX_REPLAY if kind == 'html' else MAX_IMAGE)
            if size > limit:
                warnings.add('部分回放或截图超出本次读取上限，请按批次筛选。')
                return []
            item = db.execute('SELECT content FROM ui_report_artifacts WHERE ui_batch_id=? AND artifact_id=?',
                              (row['batch_id'], aid)).fetchone()
            if not item:
                warnings.add('原始附件已变化，请刷新后重新查看。')
                return []
            try:
                raw = _original(kind, item[0], aid, limit)
            except ValueError:
                warnings.add('原图或回放校验失败，已跳过。')
                return []
            if raw is None:
                warnings.add('回放解压后超出本次读取上限，请按批次筛选。')
                return []
            budget[0] -= len(raw)
            try:
                shots = _replay(raw) if kind == 'html' else [(entry['caption'], raw)]
                for name, blob in shots:
                    name = ' '.join(name.split())[:120]
                    if not name:
                        continue
                    signature = digest(row['owner_user_id'], row['app_id'], row['platform'], row['case_id'],
                                       row['case_revision'], name)
                    key = digest(signature, row['batch_id'], row['attempt_id'], hashlib.sha256(blob).hexdigest())
                    if key in seen:
                        continue
                    seen.add(key)
                    if len(seen) > MAX_STEPS:
                        warnings.add('该次尝试的步骤数量超过读取上限，请在原始报告中核对。')
                        return []
                    if signature in labels:
                        result.pop(labels[signature], None)
                        warnings.add('同一步骤存在多张不同截图，无法确认对应关系。')
                        continue
                    labels[signature] = key
                    with Image.open(BytesIO(blob), formats=['JPEG', 'PNG', 'WEBP']) as im:
                        width, height = im.size
                        if (len(blob) > MAX_IMAGE or width*height > MAX_PIXELS or max(im.size) > 5000
                                or getattr(im, 'is_animated', False)):
                            raise ValueError()
                        im.verify()
                    result[key] = (dict(info, id=key, match_key=signature, step=name, width=width, height=height,
                                        can_approve=row['status'] == 'passed', preview_url=url('candidate', key)), blob)
            except (ValueError, OSError, AttributeError, TypeError, KeyError, AssertionError,
                    RecursionError, Image.DecompressionBombError):
                warnings.add('部分步骤截图损坏或无法安全读取。')
                return []
    if not result:
        warnings.add('部分尝试没有可准确定位的步骤原图。')
    return list(result.values())
