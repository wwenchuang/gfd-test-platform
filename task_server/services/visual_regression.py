"""Owner-scoped visual reviews in a separate, size-bounded database.

This service never writes to the execution store, schedules Runner work, or changes a test verdict.
"""
from contextlib import closing, contextmanager
import json
import math
import os
import re
import sqlite3
import time
import uuid

from . import visual_regression_evidence as evidence
from .operation_attribution import current_actor
from .ui_execution_contract import require_ui_actor

DAY = 86_400_000
PAGE = 8
MAX_ACTIVE = 20
LIMITS = {'max_masks': 8, 'max_mask_pct': 30, 'max_threshold_pct': 5,
          'channel_delta': evidence.CHANNEL_DELTA, 'max_active': MAX_ACTIVE}
ID = re.compile('[0-9a-f]{64}')


class Conflict(ValueError):
    pass


def now():
    return time.time_ns() // 1_000_000


def identifier(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError('记录编号格式不正确')
    return value


@contextmanager
def database():
    path = evidence.ui_execution_store.default_db_path().with_name('visual-regression.sqlite3')
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.parent.is_symlink() or (hasattr(os, 'geteuid') and path.parent.stat().st_uid != os.geteuid()):
        raise PermissionError()
    fd = os.open(path, os.O_CREAT | os.O_WRONLY | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        if hasattr(os, 'geteuid') and os.fstat(fd).st_uid != os.geteuid():
            raise PermissionError()
        os.fchmod(fd, 0o600)
    finally:
        os.close(fd)
    with closing(sqlite3.connect(path, timeout=2)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA secure_delete=ON')
        db.execute('PRAGMA max_page_count=131072')  # 512 MiB at the default 4096-byte page size.
        db.executescript('''
            CREATE TABLE IF NOT EXISTS candidates(
                id TEXT PRIMARY KEY,owner TEXT,app TEXT,batch TEXT,attempt TEXT,touched INTEGER);
            CREATE INDEX IF NOT EXISTS by_owner ON candidates(owner,touched);
            CREATE TABLE IF NOT EXISTS baselines(
                id TEXT PRIMARY KEY,owner TEXT,username TEXT,app TEXT,signature TEXT,meta TEXT,
                reference BLOB,revoked INTEGER,updated INTEGER,scan_ms INTEGER DEFAULT 0,scan_error TEXT DEFAULT '');
            CREATE UNIQUE INDEX IF NOT EXISTS active ON baselines(owner,signature) WHERE revoked IS NULL;
            CREATE TABLE IF NOT EXISTS reviews(
                id TEXT PRIMARY KEY,owner TEXT,baseline TEXT REFERENCES baselines(id) ON DELETE CASCADE,
                attempt TEXT,checked INTEGER,meta TEXT,actual BLOB,diff BLOB,UNIQUE(baseline,attempt));
            CREATE INDEX IF NOT EXISTS recent_results ON reviews(owner,checked DESC);
            CREATE TABLE IF NOT EXISTS scanned(
                baseline TEXT REFERENCES baselines(id) ON DELETE CASCADE,attempt TEXT,stamp INTEGER,
                PRIMARY KEY(baseline,attempt));
        ''')
        yield db


def cleanup(db):
    cutoff = now() - 30 * DAY
    db.execute("DELETE FROM candidates WHERE touched<?", (now() - DAY,))
    db.execute("DELETE FROM baselines WHERE revoked<?", (cutoff,))
    db.execute("DELETE FROM reviews WHERE checked<?", (cutoff,))
    db.execute("DELETE FROM scanned WHERE stamp<?", (cutoff,))


def _quota(db, owner):
    # Keep recent results, including errors. Tiny scan receipts prevent purged images being rebuilt.
    db.execute('''DELETE FROM reviews WHERE id IN (
        SELECT id FROM (SELECT id,ROW_NUMBER() OVER w AS position,
        SUM(COALESCE(length(actual),0)+COALESCE(length(diff),0)) OVER w AS bytes
        FROM reviews WHERE owner=? WINDOW w AS (ORDER BY checked DESC,rowid DESC))
        WHERE position>150 OR bytes>100663296)''', (owner,))


def _baseline(row):
    return dict(json.loads(row['meta']), revoked_ms=row['revoked'], last_scan_ms=row['scan_ms'] or None,
                scan_error=row['scan_error'])


def _context(app=None, edit=False):
    return require_ui_actor(permission='ui.edit' if edit else 'ui.view', app_id=app)


def dashboard(params):
    if not set(params) <= {'app_id', 'platform', 'batch_id', 'cursor'}:
        raise ValueError('请按应用、端或批次筛选')
    app, platform, batch, cursor = (params.get(k, '') for k in ('app_id', 'platform', 'batch_id', 'cursor'))
    if ((app and not re.fullmatch(r'[A-Za-z0-9_.-]{1,128}', app))
            or platform not in {'', 'android', 'ios'}
            or (batch and not re.fullmatch('uib_[a-f0-9]{32}', batch))
            or (cursor and not re.fullmatch('[0-9]{1,5}', cursor))):
        raise ValueError('筛选条件不正确')
    profile = _context(app)
    owner = profile['user_id']
    allowed = (profile.get('scope') or {}).get('ui_apps') or []
    offset = int(cursor or 0)
    can_edit = 'ui.edit' in profile['permissions']
    warnings, candidates, baselines, results = set(), [], [], []
    rows = []
    try:
        rows = evidence.attempts(owner, app=app, platform=platform, batch=batch, offset=offset,
                                 limit=PAGE + 1, allowed=allowed)
    except FileNotFoundError:
        warnings.add('暂无真机执行库。')
    budget = [32 * 1024 * 1024]
    consumed = 0
    for row in rows[:PAGE]:
        if consumed and (budget[0] < evidence.MAX_REPLAY or len(candidates) >= 60):
            break
        consumed += 1
        for shot, _ in evidence.frames(row, warnings, budget):
            candidates.append(shot)
    with database() as db:
        db.executemany('INSERT OR REPLACE INTO candidates VALUES (?,?,?,?,?,?)', (
            (shot['id'], owner, shot['app_id'], shot['batch_id'], shot['attempt_id'], now())
            for shot in candidates))
        db.execute('''DELETE FROM candidates WHERE id IN (
            SELECT id FROM candidates WHERE owner=? ORDER BY touched DESC,rowid DESC LIMIT -1 OFFSET 600)''', (owner,))
        for row in db.execute('''SELECT app,meta,revoked,scan_ms,scan_error FROM baselines
                WHERE owner=? ORDER BY revoked IS NULL DESC,updated DESC''', (owner,)):
            if (allowed != '*' and row['app'] not in allowed) or (app and row['app'] != app):
                continue
            item = _baseline(row)
            if not platform or item['shot']['platform'] == platform:
                baselines.append(item)
        ids = {item['id'] for item in baselines}
        for row in db.execute('SELECT baseline,meta FROM reviews WHERE owner=? ORDER BY checked DESC', (owner,)):
            if row['baseline'] in ids:
                results.append(json.loads(row['meta']))
    scans = [b['last_scan_ms'] for b in baselines if b['last_scan_ms']]
    warnings.update(b['scan_error'] for b in baselines if b['scan_error'] and not b['revoked_ms'])
    return dict(can_edit=can_edit, limits=LIMITS, candidates=candidates, baselines=baselines, results=results,
                warnings=sorted(warnings), last_scan_ms=max(scans, default=None),
                next_cursor=str(offset + consumed) if len(rows) > consumed else None)


def _candidate(key, edit=False):
    owner = _context(edit=edit)['user_id']
    with database() as db:
        ref = db.execute("SELECT * FROM candidates WHERE id=? AND owner=? AND touched>=?",
                         (identifier(key), owner, now() - DAY)).fetchone()
    if not ref:
        raise FileNotFoundError()
    _context(ref['app'], edit)
    rows = evidence.attempts(owner, app=ref['app'], batch=ref['batch'], attempt=ref['attempt'], limit=1)
    if rows:
        for shot, blob in evidence.frames(rows[0], set(), [32 * 1024 * 1024]):
            if shot['id'] == key:
                return shot, blob
    raise FileNotFoundError()


def image(kind, key):
    identifier(key)
    if kind == 'candidate':
        return evidence.preview(_candidate(key)[1])
    if kind not in {'baseline', 'actual', 'diff'}:
        raise ValueError('图片类型不正确')
    owner = _context()['user_id']
    with database() as db:
        sql = ('SELECT app,reference FROM baselines WHERE owner=? AND id=?' if kind == 'baseline' else
               f'SELECT b.app,r.{kind} FROM reviews r JOIN baselines b ON b.id=r.baseline WHERE r.owner=? AND r.id=?')
        row = db.execute(sql, (owner, key)).fetchone()
        if not row or not row[1]:
            raise FileNotFoundError()
        _context(row[0])
        return row[1] if kind == 'diff' else evidence.preview(row[1])


def _validate(shot, body):
    name, threshold, masks = body['name'], body['threshold_pct'], body['masks']
    if not shot['can_approve']:
        raise ValueError('基线必须来自成功的业务步骤')
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60 or not name.isprintable():
        raise ValueError('请输入 1 至 60 个字符的页面名称')
    if type(threshold) not in (float, int) or not 0 <= threshold <= 5 or not math.isfinite(threshold):
        raise ValueError('允许差异应为 0 至 5 之间的百分数')
    if not isinstance(masks, list) or len(masks) > 8:
        raise ValueError('最多忽略 8 个动态区域')
    for m in masks:
        if (not isinstance(m, dict) or set(m) != {'x', 'y', 'width', 'height'}
                or not all(type(v) is int for v in m.values()) or min(m['x'], m['y']) < 0
                or min(m['width'], m['height']) <= 0 or m['x'] + m['width'] > shot['width']
                or m['y'] + m['height'] > shot['height']):
            raise ValueError('动态区域应使用原图内的整数像素坐标')


def approve(body):
    if set(body) != {'candidate_id', 'name', 'threshold_pct', 'masks', 'confirm'} or body['confirm'] is not True:
        raise ValueError('请明确确认页面和基线截图')
    shot, blob = _candidate(body['candidate_id'], edit=True)
    _validate(shot, body)
    # Validate the full decode and the union of overlapping masks before persistence.
    evidence.visible_area(evidence._image(blob).size, body['masks'])
    actor = current_actor()
    owner, key, stamp = actor['user_id'], uuid.uuid4().hex + uuid.uuid4().hex, now()
    signature = evidence.digest(shot['match_key'], shot['width'], shot['height'])
    meta = dict(id=key, name=body['name'].strip(), shot=shot, masks=body['masks'],
                threshold_pct=body['threshold_pct'], approved_ms=stamp, preview_url=evidence.url('baseline', key))
    with database() as db:
        db.execute('BEGIN IMMEDIATE')
        existing = db.execute('''SELECT meta,revoked,scan_ms,scan_error FROM baselines
            WHERE owner=? AND signature=? AND revoked IS NULL''', (owner, signature)).fetchone()
        if existing:
            prior = _baseline(existing)
            # Earlier approvals saved the source timestamp only to millisecond precision.
            if (prior['shot']['id'] == shot['id']
                    and all(prior[k] == meta[k] for k in ('name', 'masks', 'threshold_pct'))):
                return prior
            raise Conflict('已有相同页面步骤和尺寸的基线，请先撤回旧基线')
        if db.execute('SELECT COUNT(*) FROM baselines WHERE owner=? AND revoked IS NULL', (owner,)).fetchone()[0] >= MAX_ACTIVE:
            raise Conflict('已达 20 个有效基线上限，请先撤回不再使用的基线')
        db.execute('''INSERT INTO baselines(id,owner,username,app,signature,meta,reference,updated)
                      VALUES (?,?,?,?,?,?,?,?)''',
                   (key, owner, actor['username'], shot['app_id'], signature, json.dumps(meta), blob, stamp))
    return dict(meta, revoked_ms=None, last_scan_ms=None, scan_error='')


def revoke(body):
    if set(body) != {'baseline_id', 'confirm'} or body['confirm'] is not True:
        raise ValueError('请明确确认撤回基线')
    key, owner = identifier(body['baseline_id']), _context(edit=True)['user_id']
    with database() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM baselines WHERE id=? AND owner=?', (key, owner)).fetchone()
        if not row:
            raise FileNotFoundError()
        _context(row['app'], True)
        if not row['revoked']:
            db.execute('UPDATE baselines SET revoked=? WHERE id=?', (now(), key))
        return _baseline(db.execute('SELECT * FROM baselines WHERE id=?', (key,)).fetchone())


def active(key):
    owner = _context(edit=True)['user_id']
    with database() as db:
        row = db.execute('SELECT * FROM baselines WHERE id=? AND owner=?', (identifier(key), owner)).fetchone()
    if not row:
        raise FileNotFoundError()
    _context(row['app'], True)
    if row['revoked']:
        raise Conflict('基线已撤回，请刷新后再试')
    return _baseline(row), row['reference']


def check(body):
    if set(body) != {'baseline_id', 'candidate_id'}:
        raise ValueError('请指定基线和待比较的真机截图')
    base, ref = active(body['baseline_id'])
    shot, blob = _candidate(body['candidate_id'], edit=True)
    return evaluate(base, ref, shot, blob)


def evaluate(base, reference, shot, actual, error=''):
    """Shared by explicit review and the independent archive worker."""
    if base['shot']['attempt_id'] == shot['attempt_id']:
        raise ValueError('请选择另一次真实执行的截图')
    if not error and base['shot']['match_key'] != shot['match_key']:
        raise ValueError('请使用相同应用、端、用例版本和步骤的截图')
    if error:
        state, ratio, diff = 'error', None, None
    else:
        state, ratio, diff = evidence.compare(reference, actual, base['masks'], base['threshold_pct'])
    key = evidence.digest(base['id'], shot['attempt_id'])
    stamp = now()
    messages = {'changed': '差异超过阈值，请复核标红区域。', 'matched': '差异在阈值内，仅代表视觉比对结果。',
                'incomparable': '图片尺寸不同，未拉伸或缩放，无法直接比较。', 'error': error}
    result = dict(id=key, baseline_id=base['id'], name=base['name'], shot=shot, status=state, message=messages[state],
                  changed_pct=ratio, threshold_pct=base['threshold_pct'], checked_ms=stamp,
                  baseline_url=base['preview_url'], actual_url=evidence.url('actual', key) if actual else None,
                  diff_url=evidence.url('diff', key) if diff else None)
    owner = _context(base['shot']['app_id'], True)['user_id']
    with database() as db:
        db.execute('BEGIN IMMEDIATE')
        if not db.execute('SELECT 1 FROM baselines WHERE id=? AND owner=? AND revoked IS NULL',
                          (base['id'], owner)).fetchone():
            raise Conflict('基线已撤回')
        previous = db.execute('SELECT meta FROM reviews WHERE id=?', (key,)).fetchone()
        if previous:
            prior = json.loads(previous['meta'])
            if prior['status'] != 'error' or (
                    error and prior['shot'].get('archive_key') == shot.get('archive_key')):
                return prior
        db.execute('INSERT OR REPLACE INTO reviews VALUES(?,?,?,?,?,?,?,?)',
                   (key, owner, base['id'], shot['attempt_id'], stamp, json.dumps(result), actual, diff))
        db.execute('INSERT OR REPLACE INTO scanned VALUES(?,?,?)', (base['id'], shot['attempt_id'], stamp))
        _quota(db, owner)
    return result
