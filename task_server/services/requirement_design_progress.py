"""Best-effort stage reporting. Never grant a lease or change a command's outcome."""
from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import re
import sqlite3
from threading import Lock
import time

_active = ContextVar('design_progress', default=None)


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS design_progress (
        job TEXT PRIMARY KEY, lease INTEGER, started INTEGER, updated INTEGER, stage TEXT, calls INTEGER)""")
    db.execute("""CREATE TABLE IF NOT EXISTS design_events (
        job TEXT, seq INTEGER, attempt INTEGER, stage TEXT, updated INTEGER, calls INTEGER,
        detail TEXT, PRIMARY KEY(job, seq))""")


def record(db, job, stage, updated, *, start=False, calls=None, detail=None):
    """Called under the same write lock as the verified command or progress update."""
    try:
        _append(db, job, stage, updated, start, calls, detail)
    except sqlite3.Error:
        if not db.in_transaction:
            raise  # The command itself can no longer be committed.
        # An optional timeline insert must never roll back a successful delivery.
        print("DESIGN_PROGRESS event_unavailable", flush=True)


def _append(db, job, stage, updated, start, calls, detail):
    last = db.execute("""SELECT seq,attempt,stage,calls FROM design_events
                         WHERE job=? ORDER BY seq DESC LIMIT 1""", (job,)).fetchone()
    seq, attempt, previous, count = last or (0, 0, None, 0)
    if calls is None:
        calls = count
    if not start and stage == previous and not detail:
        db.execute("UPDATE design_events SET calls=?, updated=? WHERE job=? AND seq=?",
                   (calls, updated, job, seq))
        return
    db.execute("INSERT INTO design_events VALUES(?,?,?,?,?,?,?)",
               (job, seq+1, attempt+int(start), stage, updated, calls, json.dumps(detail or {})))
    if seq >= 64:
        db.execute("DELETE FROM design_events WHERE job=? AND seq<=?", (job, seq+1-64))


def outcome(db, job, result, updated, retry):
    """Only expose short codes, existing design references and verified coverage counts."""
    stage = result['status']
    detail = {}
    design = result.get('design')
    evidence = design.get('design_id') if isinstance(design, dict) else None
    for field, value in [('reason', result.get('reason')), ('evidence', evidence)]:
        if isinstance(value, str) and re.fullmatch(r'[a-zA-Z0-9_.-]{1,128}', value):
            detail[field] = value
    stats = result.get('design_sync_coverage') or {}
    if isinstance(stats, dict) and type(stats.get('covered')) is int and type(stats.get('total')) is int:
        detail.update(completed=stats['covered'], total=stats['total'])
    if result.get('design_gap_revision'):
        detail['next_step'] = 'review_gaps'
    elif retry:
        detail['next_step'] = 'recheck'
    record(db, job, stage, updated, detail=detail)


@contextmanager
def track(row, lease):
    if row['intent'] != 'design_cases':
        yield
        return
    token = _active.set(dict(job=row['id'], owner=row['owner'], lease=lease,
                             started=int(time.time()), calls=0, lock=Lock(), first=True))
    try:
        note('reading')
        yield
    finally:
        with _active.get()["lock"]:
            _active.get()["closed"] = True
        _active.reset(token)


def bind_worker(target):
    """Transfer only progress state to the joined model thread, never request credentials."""
    state = _active.get()
    if state is None:
        return target

    def worker(*args):
        token = _active.set(state)
        try:
            return target(*args)
        finally:
            _active.reset(token)

    return worker


def note(stage=None, *, request=False):
    state = _active.get()
    if state is None:
        return
    with state['lock']:
        if not state.get('closed'):
            _note(state, stage, request)


def _note(state, stage, request):
    from . import requirement_design as designs
    if stage:
        state['stage'] = stage
    state['calls'] += int(request)
    state['updated'] = int(time.time())
    try:
        uri = (designs._root() / 'requirement-design.sqlite3').resolve().as_uri() + '?mode=rw'
        with closing(sqlite3.connect(uri, timeout=.15, uri=True)) as db, db:
            schema(db)
            changed = db.execute("""INSERT OR REPLACE INTO design_progress
                SELECT :job,:lease,:started,:updated,:stage,:calls WHERE EXISTS
                (SELECT 1 FROM requirement_commands WHERE id=:job AND owner=:owner AND due=:lease
                 AND intent='design_cases')""", state)
            if changed.rowcount:
                record(db, state['job'], state['stage'], state['updated'], start=state['first'], calls=state['calls'])
                state['first'] = False
    except (OSError, sqlite3.Error):
        pass


def snapshot(db, row, receipt, *, history=True):
    if row['intent'] != 'design_cases':
        return
    if history:
        events = db.execute("""SELECT seq,attempt,stage,updated,calls,detail FROM design_events
                               WHERE job=? ORDER BY seq""", (row['id'],))
        history_rows = [dict(seq=e['seq'], attempt=e['attempt'], stage=e['stage'],
            updated=e['updated'], calls=e['calls'], **json.loads(e['detail'])) for e in events]
        # A legacy worker can complete a command without recording a single stage.
        # Do not project a lone stale queue entry onto that receipt.
        if history_rows and (history_rows[-1]['attempt'] or receipt.get('status') == 'queued'):
            receipt['design_events'] = history_rows
    now = int(time.time())
    try:
        progress = db.execute('SELECT * FROM design_progress WHERE job=? AND lease=?',
                              (row['id'], row['due'])).fetchone()
    except sqlite3.Error:
        progress = None
    if progress and row['due'] > 0:
        receipt['design_progress'] = dict(stage=progress['stage'], calls=progress['calls'],
            elapsed=max(0, now-progress['started']), idle=max(0, now-progress['updated']))
    elif receipt.get('status') in ('queued','prd_only_sync_queued','prd_design_rechecking'):
        ahead = db.execute("""SELECT COUNT(*) FROM requirement_commands
            WHERE intent='design_cases' AND due<=? AND (due<? OR (due=? AND rowid<
            (SELECT rowid FROM requirement_commands WHERE id=?)))""",
            (now,row['due'],row['due'],row['id'])).fetchone()[0]
        receipt['design_progress'] = dict(stage='queued', ahead=ahead,
            elapsed=max(0, now-(receipt.get('updated_at') or now)))
