"""Private, revision-bound QA website runs. Browser input is never accepted over HTTP."""
import hashlib
import json
import os
import re
import sqlite3
import stat
import time
import uuid
from contextlib import closing, contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from task_server import identity
from .requirement_environment import is_qa_host
from .ui_execution_contract import require_ui_actor

KEY = re.compile(r'[A-Za-z0-9_.-]{1,128}')
NUMBER = re.compile(r'[1-9]\d{0,19}', re.ASCII)
PATH = re.compile(r'/[A-Za-z0-9_./~-]*(?:\?[A-Za-z0-9_&=.+~-]+)?')
PHASES = ('smoke', 'regression')
PUBLIC = ('title', 'app_id', 'project', 'requirement_id', 'version_id', 'build_id')
WITH_VALUE = {'fill', 'select', 'assert_text', 'assert_value'}
ACTIONS = WITH_VALUE | {'click', 'assert_visible', 'assert_checked'}
LEASE_MS = 90000
DAY = 86400000
MAX_IMAGE = 1024 * 1024
IMAGE_QUOTA = 256 * MAX_IMAGE


class ConfigurationError(Exception):
    pass


class Conflict(Exception):
    pass


class Offline(Exception):
    pass


def _require(condition):
    if not condition:
        raise ConfigurationError('请管理员核对 PC 测试站点和用例配置。')


def _text(value, limit=160):
    return isinstance(value, str) and 0 < len(value) <= limit and value.isprintable() and value.strip()


def _origin(value):
    _require(_text(value, 255))
    parts = urlsplit(value)
    local = parts.hostname == '127.0.0.1' and parts.scheme == 'http' and parts.port
    _require(local or (parts.scheme == 'https' and parts.hostname and
                       re.fullmatch(r'[a-z0-9][a-z0-9.-]*[a-z0-9]', parts.hostname)))
    port = ':' + str(parts.port) if parts.port is not None else ''
    _require(parts.port != 0 and value == f'{parts.scheme}://{parts.hostname}{port}')


def qa_origin(origin):
    parts = urlsplit(origin)
    return ((parts.scheme == 'http' and parts.hostname == '127.0.0.1' and bool(parts.port))
            or (parts.scheme == 'https' and is_qa_host(parts.hostname)))


def _validate_site(site, allowed):
    _require(set(site) == {*PUBLIC, 'id', 'origin', 'paths', 'cases'} and site['origin'] in allowed)
    for field in ('id', 'app_id', 'build_id', 'project'):
        _require(KEY.fullmatch(site[field]))
    _require(_text(site['title']) and NUMBER.fullmatch(site['requirement_id']) and NUMBER.fullmatch(site['version_id']))
    paths = site['paths']
    _require(isinstance(paths, list) and 0 < len(paths) <= 500)
    for path in paths:
        _require(len(path) <= 1024 and PATH.fullmatch(path) and '//' not in path
                 and not {'.', '..'}.intersection(path.split('?')[0].split('/')))
    cases = site['cases']
    _require(isinstance(cases, list) and 2 <= len(cases) <= 60)
    _require(1 <= sum(c['phase'] == 'smoke' for c in cases) <= 3 and any(c['phase'] == 'regression' for c in cases))
    _require(len({case['id'] for case in cases}) == len(cases))
    for case in cases:
        _require(set(case) == {'id', 'title', 'path', 'phase', 'steps'} and KEY.fullmatch(case['id'])
                 and _text(case['title']) and case['phase'] in PHASES and case['path'] in paths)
        steps = case['steps']
        _require(isinstance(steps, list) and 1 <= len(steps) <= 40)
        for step in steps:
            action = step['action']
            _require(action in ACTIONS and KEY.fullmatch(step['target']))
            if action in WITH_VALUE:
                _require(set(step) == {'action', 'target', 'value'} and _text(step['value'], 256))
            else:
                _require(set(step) == {'action', 'target'})
        _require(steps[-1]['action'].startswith('assert_'))


def sites():
    location = os.getenv('MIDSCENE_WEB_ACCEPTANCE_CONFIG')
    if not location:
        return {}
    try:
        path = Path(location)
        # Only the stock unit's optional, absent file is safe to omit on an
        # NPS-only host. Explicit paths, broken links and invalid files fail.
        if (os.getenv('MIDSCENE_WEB_NPS') == '1'
                and location == '/etc/midscene/web-acceptance.json'):
            try:
                path.lstat()
            except FileNotFoundError:
                return {}
        _require(path.is_absolute() and path.is_file() and path.stat().st_size <= 1024 * 1024)
        config = json.loads(path.read_text(encoding='utf-8'))
        _require(set(config) == {'origins', 'sites'} and isinstance(config['origins'], list)
                 and isinstance(config['sites'], list) and 0 < len(config['sites']) <= 100)
        for origin in config['origins']:
            _origin(origin)
        result = {}
        for site in config['sites']:
            _validate_site(site, config['origins'])
            _require(site['id'] not in result)
            revision = hashlib.sha256(json.dumps(site, sort_keys=True).encode()).hexdigest()
            result[site['id']] = dict(site, revision=revision)
        return result
    except (TypeError, ValueError, KeyError, OSError, AttributeError, RecursionError) as exc:
        raise ConfigurationError('请管理员核对 PC 测试站点和用例配置。') from exc


def _public(site):
    # No URLs, headers or credentials in the browser-visible catalogue.
    return {key:site[key] for key in (*PUBLIC, 'id', 'revision')} | {
        'cases': [{k:case[k] for k in ('id', 'title', 'phase', 'steps')}
                  for phase in PHASES for case in site['cases'] if case['phase'] == phase]}


def now_ms():
    return time.time_ns() // 1_000_000


@contextmanager
def _db():
    path = identity.default_db_path().with_name('web-acceptance.sqlite3')
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or (hasattr(os, 'geteuid') and info.st_uid != os.geteuid()):
            raise PermissionError()
        if hasattr(os, 'fchmod'):
            os.fchmod(fd, 0o600)
    finally:
        os.close(fd)
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        db.row_factory = sqlite3.Row
        db.executescript("""
            PRAGMA foreign_keys=ON;
            CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, username TEXT NOT NULL, app TEXT NOT NULL,
                site TEXT NOT NULL, request TEXT NOT NULL, status TEXT NOT NULL, created INTEGER NOT NULL,
                lease INTEGER, record TEXT NOT NULL, UNIQUE(owner, request));
            CREATE INDEX IF NOT EXISTS by_owner ON runs(owner, created DESC);
            CREATE INDEX IF NOT EXISTS by_state ON runs(status, created);
            CREATE TABLE IF NOT EXISTS images (
                run TEXT REFERENCES runs(id) ON DELETE CASCADE, item TEXT, content BLOB, PRIMARY KEY(run,item));
            CREATE TABLE IF NOT EXISTS local_pc_usage (
                owner TEXT NOT NULL, digest TEXT NOT NULL, created INTEGER NOT NULL,
                record TEXT NOT NULL, UNIQUE(owner,digest));
            CREATE TABLE IF NOT EXISTS nps_browser (
                slot INTEGER PRIMARY KEY, pulse INTEGER, checked INTEGER, status TEXT, build TEXT);
            CREATE TABLE IF NOT EXISTS heartbeat (slot INTEGER PRIMARY KEY, stamp INTEGER NOT NULL);
        """)
        yield db


def _online(db):
    row = db.execute('SELECT stamp FROM heartbeat WHERE slot=1').fetchone()
    return bool(row and 0 <= now_ms() - row[0] < LEASE_MS)


def _nps_status(db):
    row = db.execute('SELECT * FROM nps_browser WHERE slot=1').fetchone()
    if not row:
        return {'online': False}
    return dict(online=0 <= now_ms() - row['pulse'] < LEASE_MS, checked=row['checked'],
                status=row['status'], build=row['build'])


def nps_status():
    # A requirement detail view must not initialize a queue or wait for a writer.
    path = identity.default_db_path().with_name('web-acceptance.sqlite3')
    if path.is_symlink() or not path.is_file():
        return {'online': False}
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=0.25)) as db:
        db.row_factory = sqlite3.Row
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='nps_browser'").fetchone():
            return {'online': False}
        return _nps_status(db)


def nps_pulse(probe):
    """The QA entry check is independent of generic site jobs and login receipts."""
    with _db() as db:
        row = db.execute('SELECT * FROM nps_browser WHERE slot=1').fetchone()
        now = now_ms()
        if row and 0 <= now - row['pulse'] < LEASE_MS and 0 <= now - row['checked'] < (
                900000 if row['status'] == 'reachable' else 60000):
            db.execute('UPDATE nps_browser SET pulse=? WHERE slot=1', (now,))
            return
    # Chromium runs outside all transactions. Only fixed statuses leave the worker.
    result = probe()
    status, build = 'blocked', ''
    if (isinstance(result, dict) and result.get('status') == 'reachable'
            and isinstance(result.get('build'), str) and re.fullmatch('[a-f0-9]{8,64}', result['build'])):
        status, build = 'reachable', result['build']
    with _db() as db:
        now = now_ms()
        db.execute('INSERT OR REPLACE INTO nps_browser VALUES (1,?,?,?,?)',
                   (now, now, status, build))


def _allowed(profile, app):
    scope = (profile.get('scope') or {}).get('ui_apps')
    return scope == '*' or app in (scope or [])


def _report(run, *, detail=True):
    states = ('not_run', 'running', 'passed', 'failed', 'blocked')
    run['counts'] = {}
    for phase in PHASES:
        cases = [c for c in run['cases'] if c['phase'] == phase]
        run['counts'][phase] = dict(total=len(cases), **{s:sum(c['status'] == s for c in cases) for s in states})
    if not detail:
        del run['cases']
    return run


def catalog(scope=None):
    if scope and (set(scope) != {'project', 'requirement_id', 'version_id'} or
                  not KEY.fullmatch(scope['project']) or
                  not NUMBER.fullmatch(scope['requirement_id']) or not NUMBER.fullmatch(scope['version_id'])):
        raise ValueError('请同时核对项目、需求和版本')
    scope = scope or {}

    def matches(record):
        return all(record.get(k) == v for k, v in scope.items())

    from . import pc_usage
    profile = require_ui_actor(permission='ui.view')
    configured = sites()
    visible = [_public(s) for s in configured.values() if matches(s) and _allowed(profile, s['app_id'])]
    with _db() as db:
        recent = []
        # Filter before the display limit. Another project's traffic must never hide this story.
        for row in db.execute('SELECT app, record, status, lease, created FROM runs WHERE owner=? ORDER BY created DESC, rowid DESC',
                              (profile['user_id'],)):
            if not _allowed(profile, row['app']):
                continue
            run = _observed(row, now_ms())
            if matches(run):
                recent.append(_report(run, detail=False))
                if len(recent) >= 30:
                    break
        return dict(configured=bool(configured), worker_online=_online(db), nps_browser=_nps_status(db),
                    local_usage=pc_usage.catalog(profile, scope, db),
                    can_execute='ui.execute' in profile['permissions'], sites=visible, runs=recent)


def _uuid(value):
    if not isinstance(value, str) or str(uuid.UUID(value)) != value:
        raise ValueError('运行编号无效')
    return value


def _owned(db, owner, run_id):
    row = db.execute('SELECT record, status, lease, created FROM runs WHERE owner=? AND id=?', (owner, _uuid(run_id))).fetchone()
    if not row:
        raise LookupError()
    run = _observed(row, now_ms())
    require_ui_actor(permission='ui.view', app_id=run['app_id'])
    return run


def read(run_id):
    profile = require_ui_actor(permission='ui.view')
    with _db() as db:
        return _report(_owned(db, profile['user_id'], run_id))


def screenshot(run_id, case_id):
    profile = require_ui_actor(permission='ui.view')
    with _db() as db:
        _owned(db, profile['user_id'], run_id)
        row = db.execute('SELECT content FROM images WHERE run=? AND item=?', (run_id, case_id)).fetchone()
        if not row:
            raise LookupError()
        return row[0]


def submit(body):
    profile = require_ui_actor(permission='ui.view')
    owner = profile['user_id']
    fields = {'site_id', 'request_id', 'revision'}
    if (not isinstance(body, dict) or set(body) not in (fields, fields | {'retry_of'})
            or not all(isinstance(x, str) for x in body.values()) or not KEY.fullmatch(body['site_id'])
            or not re.fullmatch('[a-f0-9]{64}', body['revision'])):
        raise ValueError('请选择站点')
    request = _uuid(body['request_id'])
    retry = _uuid(body['retry_of']) if 'retry_of' in body else None
    selected = sites().get(body['site_id'])
    if not selected or not _allowed(profile, selected['app_id']):
        raise LookupError()
    require_ui_actor(permission='ui.execute', app_id=selected['app_id'])
    if selected['revision'] != body['revision']:
        raise Conflict('站点或构建已更新，请刷新后核对。')
    with _db() as db:
        db.execute('BEGIN IMMEDIATE')
        prior = db.execute('SELECT record, status, lease, created FROM runs WHERE owner=? AND request=?', (owner, request)).fetchone()
        if prior:
            old = _observed(prior, now_ms())
            if old['revision'] != selected['revision'] or old['retry_of'] != retry:
                raise Conflict('提交编号已用于其他任务。')
            return _report(old)
        if retry:
            previous = _owned(db, owner, retry)
            if previous['revision'] != selected['revision'] or previous['status'] not in ('failed','blocked','interrupted'):
                raise Conflict('请核对原报告。仅支持同一构建、同一套用例的异常重跑。')
        if not qa_origin(selected['origin']):
            raise Conflict('无法确认站点属于测试环境，未下发。请核对 QA 站点配置。')
        if not _online(db):
            raise Offline()
        if db.execute("""SELECT 1 FROM runs WHERE status IN ('running','queued')
                         AND (site=? OR owner=?)""", (selected['id'], owner)).fetchone():
            raise Conflict('已有任务执行中，请稍后查看。')
        run = _public(selected)
        run.update(site_id=run['id'], id=str(uuid.uuid4()), status='queued', created_at=now_ms(),
                   started_at=None, finished_at=None, retry_of=retry, reason='')
        for case in run['cases']:
            case.update(status='not_run', reason='', failed_step=None, duration_ms=0, screenshot=False)
            for step in case['steps']:
                step['status'] = 'not_run'
        db.execute('INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?)', (
            run['id'], owner, profile['username'], selected['app_id'], selected['id'], request,
            'queued', run['created_at'], None, json.dumps(run, ensure_ascii=False)))
        return _report(run)


def _write(db, run, image=None, case_id=None):
    now = now_ms()
    lease = now + LEASE_MS if run['status'] == 'running' else None
    if image:
        # Enforce a global cap in the same write transaction, without evicting prior evidence.
        used = db.execute('SELECT coalesce(sum(length(content)),0) FROM images').fetchone()[0]
        if used + len(image) > IMAGE_QUOTA:
            case = next(c for c in run['cases'] if c['id'] == case_id)
            case.update(screenshot=False, reason=case['reason'] + '截图容量已满，本次仅保留步骤。')
            image = None
    changed = db.execute("UPDATE runs SET status=?, record=?, lease=? WHERE id=? AND status='running' AND lease>?",
                         (run['status'], json.dumps(run, ensure_ascii=False), lease, run['id'], now)).rowcount
    if not changed:
        return False
    if image:
        db.execute('INSERT INTO images VALUES (?,?,?)', (run['id'], case_id, image))
    db.execute('INSERT OR REPLACE INTO heartbeat VALUES (1,?)', (now,))
    return True


def save(run, image=None, case_id=None):
    with _db() as db:
        db.execute('BEGIN IMMEDIATE')
        return _write(db, run, image, case_id)


def _observed(row, now):
    run = json.loads(row['record'])
    if not ((row['status'] == 'running' and row['lease'] <= now) or
            (row['status'] == 'queued' and row['created'] < now - 30 * 60000)):
        return run
    run.update(status='interrupted', reason='执行超时或工作进程中断，请核对后重跑。', finished_at=now)
    for case in run['cases']:
        if case['status'] == 'running':
            case.update(status='blocked', reason=run['reason'])
    return run


def claim():
    """One active browser across workers. Never replay a stale browser interaction."""
    with _db() as db:
        db.execute('BEGIN IMMEDIATE')
        now = now_ms()
        db.execute('INSERT OR REPLACE INTO heartbeat VALUES (1,?)', (now,))
        for row in db.execute("""SELECT * FROM runs WHERE (status='running' AND lease<=?)
                                 OR (status='queued' AND created<?)""", (now, now - 30 * 60000)).fetchall():
            run = _observed(row, now)
            db.execute("UPDATE runs SET status='interrupted', record=?, lease=NULL WHERE id=?",
                       (json.dumps(run, ensure_ascii=False), run['id']))
        db.execute("DELETE FROM runs WHERE created<? AND status NOT IN ('queued','running')", (now - 30 * DAY,))
        if db.execute("SELECT 1 FROM runs WHERE status='running'").fetchone():
            return None
        row = db.execute("SELECT * FROM runs WHERE status='queued' ORDER BY created,rowid LIMIT 1").fetchone()
        if not row:
            return None
        run = json.loads(row['record'])
        run.update(status='running', started_at=now)
        db.execute("UPDATE runs SET status='running', lease=?, record=? WHERE id=?",
                   (now + LEASE_MS, json.dumps(run, ensure_ascii=False), run['id']))
        return dict(id=run['id'], username=row['username'], owner=row['owner'], run=run)
