"""Bounded one-shot reader for completed reports. Never creates an execution or updates its state."""
import json
import sqlite3
import time

from . import visual_regression as service, visual_regression_evidence as evidence
from .operation_attribution import actor_context, actor_from_trusted_username


def _scan(key, deadline):
    base, blob = service.active(key)
    scope = base['shot']
    owner = service._context(scope['app_id'], True)['user_id']
    # Older approvals saved only milliseconds. Exclude their ambiguous millisecond.
    finished = int(scope.get('finished_ns', (scope['created_ms'] + 1) * 1_000_000 - 1))
    since = max(finished + 1, (service.now() - 30 * service.DAY) * 1_000_000)
    rows = evidence.attempts(owner, app=scope['app_id'], platform=scope['platform'], case=scope['case_id'],
                             limit=200, since=since)
    with service.database() as db:
        done = {row[0] for row in db.execute('SELECT attempt FROM scanned WHERE baseline=?', (key,))}
        gaps = dict(db.execute('''SELECT attempt, json_extract(meta, '$.shot.archive_key')
                                  FROM reviews WHERE baseline=? AND json_extract(meta, '$.status')='error' ''',
                               (key,)))
    reviews = errors = 0
    for row in rows:
        if reviews >= 4 or time.monotonic() >= deadline:
            break
        attempt = row['attempt_id']
        refreshed_gap = attempt in gaps and row.get('archive_key') and gaps[attempt] != row['archive_key']
        if attempt == scope['attempt_id'] or (attempt in done and not refreshed_gap):
            continue
        warnings = set()
        matches = [(shot, actual) for shot, actual in evidence.frames(row, warnings, [32 * 1024 * 1024])
                   if shot['match_key'] == scope['match_key']]
        if len(matches) == 1:
            shot, actual = matches[0]
            if (shot['width'], shot['height']) != (scope['width'], scope['height']):
                # Avoid spurious size warnings when this screen has its own approved counterpart.
                signature = evidence.digest(shot['match_key'], shot['width'], shot['height'])
                with service.database() as db:
                    if db.execute('SELECT 1 FROM baselines WHERE signature=? AND revoked IS NULL',
                                  (signature,)).fetchone():
                        db.execute('INSERT OR IGNORE INTO scanned VALUES (?,?,?)',
                                   (key, shot['attempt_id'], service.now()))
                        continue
            service.evaluate(base, blob, shot, actual)
        else:
            reason = ('用例版本已变化，请先确认新步骤。' if row['case_revision'] != scope['case_revision']
                      else '该次执行缺少唯一、可读取的同一步骤截图。')
            shot = dict(evidence.scope(row), step=scope['step'], id=None, width=None, height=None,
                        can_approve=False, preview_url=None)
            service.evaluate(base, blob, shot, None, error=reason)
            errors += 1
        reviews += 1
    return reviews, errors


def run_once():
    if evidence.Image is None:
        raise RuntimeError('Pillow is required for visual reviews')
    deadline = time.monotonic() + 40
    with service.database() as db:
        service.cleanup(db)
        baselines = db.execute('''SELECT id,owner,username FROM baselines WHERE revoked IS NULL
                                  ORDER BY scan_ms,updated LIMIT 10''').fetchall()
    counts = dict(status='ok', reviewed=0, errors=0, scanned=0)
    for row in baselines:
        if time.monotonic() >= deadline:
            break
        error = ''
        try:
            with evidence.source() as source:
                if source.execute("SELECT 1 FROM batches WHERE execution_settled=0 LIMIT 1").fetchone():
                    counts['status'] = 'deferred'
                    return counts
            actor = actor_from_trusted_username(row['username'])
            if actor['user_id'] != row['owner']:
                raise PermissionError()
            with actor_context(actor):
                reviews, errors = _scan(row['id'], deadline)
                counts['reviewed'] += reviews
                counts['errors'] += errors
        except PermissionError:
            error = '账号或应用权限已变化，已暂停此基线巡检。'
        except (OSError, sqlite3.Error, RuntimeError, ValueError):
            error = '未能完成此基线巡检，请检查原报告与服务存储。'
        counts['scanned'] += 1
        if error:
            counts['errors'] += 1
        with service.database() as db:
            db.execute('UPDATE baselines SET scan_ms=?,scan_error=? WHERE id=? AND revoked IS NULL',
                       (service.now(), error, row['id']))
    if counts['errors']:
        counts['status'] = 'partial'
    return counts


if __name__ == '__main__':
    print(json.dumps(run_once(), ensure_ascii=False), flush=True)
