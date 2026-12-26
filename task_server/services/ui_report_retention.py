"""Expire large UI reports while retaining execution and defect references."""
import argparse
from contextlib import closing
import json
import time
import re
import sqlite3
from pathlib import Path


DAY_NS = 86_400 * 10**9
REPORT_TABLES = ('ui_report_heads', 'ui_report_snapshots', 'ui_report_evidence', 'ui_report_artifacts')
SCREENSHOT_TABLES = ('ui_screenshot_names', 'ui_screenshot_indexes')


def _candidates(db, cutoff_ns, tables, limit, protected=(), allowed=None):
    defect_filter = ''
    if 'ui_defect_reviews' in tables:
        defect_filter = '''AND NOT EXISTS (SELECT 1 FROM ui_defect_reviews d WHERE d.batch_id=b.ui_batch_id)'''
    if 'ui_defect_approvals' in tables:
        defect_filter += " AND NOT EXISTS (SELECT 1 FROM ui_defect_approvals d WHERE d.batch_id=b.ui_batch_id)"
    db.create_function("kept", 1, lambda key: key in protected or (allowed is not None and key not in allowed))
    return db.execute(f'''
        SELECT b.ui_batch_id FROM batches b
        WHERE NOT kept(b.ui_batch_id) AND b.created_ns < :cutoff AND b.execution_settled=1 AND b.needs_job_sync=0
          AND coalesce(b.report_requested_ns, 0) < :cutoff
          AND b.report_status IN ('ready','failed','not_requested')
          AND b.delivery_status = 'not_requested'
          AND NOT EXISTS (SELECT 1 FROM device_leases l WHERE l.ui_batch_id=b.ui_batch_id)
          AND NOT EXISTS (SELECT 1 FROM delivery_outbox o WHERE o.ui_batch_id=b.ui_batch_id)
          AND NOT EXISTS (SELECT 1 FROM case_attempts a WHERE a.ui_batch_id=b.ui_batch_id
                          AND (a.finished_ns >= :cutoff OR a.last_event_ns >= :cutoff))
          AND NOT EXISTS (SELECT 1 FROM ui_report_snapshots r WHERE r.ui_batch_id=b.ui_batch_id
                          AND r.created_ns >= :cutoff)
          AND NOT EXISTS (SELECT 1 FROM ui_report_evidence e WHERE e.ui_batch_id=b.ui_batch_id
                          AND e.created_ns >= :cutoff)
          AND (EXISTS (SELECT 1 FROM ui_report_artifacts a WHERE a.ui_batch_id=b.ui_batch_id)
               OR EXISTS (SELECT 1 FROM ui_report_snapshots r WHERE r.ui_batch_id=b.ui_batch_id)
               OR EXISTS (SELECT 1 FROM ui_report_heads h WHERE h.ui_batch_id=b.ui_batch_id)
               OR EXISTS (SELECT 1 FROM ui_report_evidence e WHERE e.ui_batch_id=b.ui_batch_id))
          {defect_filter}
        ORDER BY b.created_ns,b.ui_batch_id LIMIT :limit
        ''', {'cutoff': cutoff_ns, 'limit': limit}).fetchall()


def expire_reports(db, cutoff_ns, *, dry_run=False, limit=100, protected=(), allowed=None):
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    candidates = _candidates(db, cutoff_ns, tables, limit, protected, allowed) if dry_run else None
    result = {'batches': 0, 'reports': 0, 'artifacts': 0}
    if dry_run:
        result['batches'] = len(candidates)
        for (batch_id,) in candidates:
            for key, table in (('reports', 'ui_report_snapshots'), ('artifacts', 'ui_report_artifacts')):
                result[key] += db.execute(f'SELECT count(*) FROM {table} WHERE ui_batch_id=?', (batch_id,)).fetchone()[0]
        return result

    for _ in range(limit):
        db.execute('BEGIN IMMEDIATE')
        try:
            targets = _candidates(db, cutoff_ns, tables, 1, protected, allowed)
            if not targets:
                db.rollback()
                break
            (batch_id,), = targets
            for table in SCREENSHOT_TABLES:
                if table in tables:
                    db.execute(f'DELETE FROM {table} WHERE attempt_id IN '
                               '(SELECT attempt_id FROM case_attempts WHERE ui_batch_id=?)', (batch_id,))
            removed = {table: db.execute(f'DELETE FROM {table} WHERE ui_batch_id=?', (batch_id,)).rowcount
                       for table in REPORT_TABLES}
            db.execute("UPDATE batches SET report_status='expired' WHERE ui_batch_id=?", (batch_id,))
            db.commit()
        except BaseException:
            db.rollback()
            raise
        result['batches'] += 1
        result['reports'] += removed['ui_report_snapshots']
        result['artifacts'] += removed['ui_report_artifacts']
    return result


def open_db(path, preview):
    # Avoid application schema creation, migrations and new files during maintenance.
    conn = sqlite3.connect(path.as_uri() + ('?mode=ro' if preview else '?mode=rw'),
                           uri=True, isolation_level=None, timeout=3)
    conn.execute('PRAGMA foreign_keys=ON')
    if preview:
        conn.execute('PRAGMA query_only=ON')
    return conn


def protected_batches(db, auth, state=Path('/var/lib')):
    """Keep cross-service references. An inaccessible source aborts the run."""
    owners = {key: key for key, in db.execute("SELECT ui_batch_id FROM batches")}
    owners.update(db.execute("SELECT attempt_id,ui_batch_id FROM case_attempts"))
    owners.update(db.execute("SELECT report_revision,ui_batch_id FROM ui_report_snapshots"))
    kept = set()
    identifiers = re.compile(rb'uib_[a-f0-9]{32}|[a-f0-9]{64}|[a-f0-9]{32}')

    def check(value):
        if not isinstance(value, (bytes, str)):
            return
        data = value if isinstance(value, bytes) else value.encode()
        for match in identifiers.finditer(data):
            batch = owners.get(match.group().decode())
            if batch:
                kept.add(batch)

    sources = {
        auth/'requirement-design.sqlite3': (
            'requirement_handoffs', 'requirement_qa_report_details',
            'requirement_stage_progress', 'delivery_knowledge', 'feishu_qa_plans'),
        auth/'visual-regression.sqlite3': ('candidates', 'reviews', 'baselines'),
        auth/'visual-comparisons.sqlite3': ('comparisons',),
        auth/'mobile-qa-special.sqlite3': ('runs',),
        auth/'failure-analysis.sqlite3': ('tasks',),
        auth/'ui-case-drafts.sqlite3': ('draft_publications',),
        state/'midscene-mobile-builds/notices.sqlite3': None,
    }
    for path, selected in sources.items():
        with closing(open_db(path, True)) as source:
            names = selected or [r[0] for r in source.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'mobile_%'")]
            if not names:
                raise RuntimeError('missing mobile build tables')
            for table in names:
                if not re.fullmatch('[a-z_0-9]+', table):
                    raise RuntimeError('invalid table')
                for row in source.execute(f'SELECT * FROM "{table}"'):
                    for value in row:
                        check(value)
    for name in ('midscene-3d-daily','midscene-3d-ios-nightly','midscene-ui-schedules'):
        directory = state/name
        if not directory.is_dir():
            raise RuntimeError('missing schedule directory')
        for path in directory.rglob('*.json'):
            if path.is_symlink() or path.stat().st_size > 32*1024*1024:
                raise RuntimeError('unreadable schedule file')
            check(path.read_bytes())
    for table in ('ui_defect_receipts', 'ui_defect_reviews', 'ui_defect_approvals'):
        for row in db.execute(f'SELECT * FROM {table}'):
            for value in row:
                check(value)
    return kept


def main():
    from .ui_execution_store import default_db_path

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('preview', 'apply'))
    parser.add_argument('--days', type=int, default=30, choices=range(1, 366), metavar='DAYS')
    args = parser.parse_args()
    dry_run = args.mode == 'preview'
    if not dry_run and args.days < 30:
        parser.error('minimum retention is 30 days')
    path = default_db_path()
    with closing(open_db(path, dry_run)) as db:
        db.execute('PRAGMA busy_timeout=3000')
        if not dry_run:
            db.execute('PRAGMA secure_delete=FAST')
        before = path.stat().st_size
        first_free = db.execute('PRAGMA freelist_count').fetchone()[0]
        cutoff = time.time_ns() - args.days * DAY_NS
        protected = protected_batches(db, path.parent)
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        candidates = _candidates(db, cutoff, tables, 100, protected)
        sizes = [(key, db.execute("SELECT coalesce(sum(length(content)),0) FROM ui_report_artifacts WHERE ui_batch_id=?", (key,)).fetchone()[0]) for key, in candidates]
        print(json.dumps({'cutoff_ns':cutoff, 'candidates':sizes, 'attachment_bytes':sum(n for _,n in sizes)}), flush=True)
        # Recheck eligibility inside each write transaction, only for the reported set.
        allowed = {key for key, in candidates}
        result = expire_reports(db, cutoff, dry_run=dry_run, protected=protected, allowed=allowed)
        # Reclaim a bounded number of pages per transaction once the live database
        # has been compacted and converted to incremental auto-vacuum.
        if not dry_run and result['batches'] and db.execute('PRAGMA auto_vacuum').fetchone()[0] == 2:
            for _ in range(16):
                if not db.execute('PRAGMA freelist_count').fetchone()[0]:
                    break
                db.execute('PRAGMA incremental_vacuum(4096)').fetchall()
            db.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()
        last_free = db.execute('PRAGMA freelist_count').fetchone()[0]
        page_size = db.execute('PRAGMA page_size').fetchone()[0]
    print(json.dumps({'dry_run': dry_run, 'retention_days': args.days, 'ui': result,
                      'db_bytes_before': before, 'db_bytes_after': path.stat().st_size,
                      'db_free_pages_added_bytes': (last_free - first_free) * page_size}), flush=True)


if __name__ == '__main__':
    main()
