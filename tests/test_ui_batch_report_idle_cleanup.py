"""Report housekeeping yields to upload writers without hiding SQLite errors."""
import sqlite3
import time

import pytest

from task_server.services import ui_batch_report_service as reports


@pytest.fixture
def chunks(tmp_path, monkeypatch):
    monkeypatch.setenv('TASK_UI_EXECUTION_DB', str(tmp_path / 'private' / 'ui.db'))
    db = reports._connect()
    try:
        yield db
    finally:
        db.close()


def add(db, part, created):
    db.execute('INSERT INTO ui_report_chunks VALUES(?,?,?,?,?,?)',
               ('job', 'upload', part, 64, b'data', created))


@pytest.mark.parametrize('live', [False, True])
def test_idle_tick_uses_expiry_index_without_delete_or_write_lock(chunks, monkeypatch, live):
    if live:
        add(chunks, 0, time.time_ns())
    traced = []
    connect = reports._connect

    def observer():
        db = connect()
        db.set_trace_callback(traced.append)
        return db

    monkeypatch.setattr(reports, '_connect', observer)
    reports.cleanup_ui_report_chunks()
    assert not any(stmt.startswith(('DELETE', 'BEGIN')) for stmt in traced)
    query, = [stmt for stmt in traced if stmt.startswith('SELECT') and 'ui_report_chunks' in stmt]
    plan = list(chunks.execute('EXPLAIN QUERY PLAN ' + query))
    assert any('ui_report_chunks_expiry' in row[-1] for row in plan)


def test_active_writer_does_not_block_tick_and_expiry_retries(chunks, monkeypatch):
    add(chunks, 0, 1)
    original = chunks.execute('PRAGMA busy_timeout').fetchone()[0]
    monkeypatch.setattr(reports, '_WORKER', None)
    chunks.execute('BEGIN IMMEDIATE')
    add(chunks, 1, time.time_ns())
    try:
        started = time.monotonic()
        reports.tick_ui_report_worker()
        assert time.monotonic() - started < 1
        assert chunks.execute('SELECT COUNT(*) FROM ui_report_chunks').fetchone()[0] == 2
        assert chunks.execute('PRAGMA busy_timeout').fetchone()[0] == original
    finally:
        chunks.commit()
    reports.tick_ui_report_worker()
    assert [r[0] for r in chunks.execute('SELECT part FROM ui_report_chunks')] == [1]


def test_expiry_keeps_exact_cutoff_and_deletes_oldest_sixteen(chunks, monkeypatch):
    now = time.time_ns()
    cutoff = now - 24 * 3600 * 10**9
    monkeypatch.setattr(reports.time, 'time_ns', lambda: now)
    for i in reversed(range(21)):
        add(chunks, i, cutoff - 20 + i)
    reports.cleanup_ui_report_chunks(limit=100)
    assert [r[0] for r in chunks.execute('SELECT part FROM ui_report_chunks ORDER BY part')] == list(range(16, 21))
    reports.cleanup_ui_report_chunks(limit=1)
    assert chunks.execute('SELECT min(part) FROM ui_report_chunks').fetchone()[0] == 17
    reports.cleanup_ui_report_chunks()
    assert [r[0] for r in chunks.execute('SELECT part FROM ui_report_chunks')] == [20]


def test_unrelated_operational_error_propagates(chunks):
    add(chunks, 0, 0)
    chunks.execute('CREATE TRIGGER faulty BEFORE DELETE ON ui_report_chunks BEGIN SELECT * FROM missing_table; END')
    with pytest.raises(sqlite3.OperationalError, match='missing_table'):
        reports.cleanup_ui_report_chunks()


@pytest.mark.parametrize('code', [sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_BUSY_SNAPSHOT, sqlite3.SQLITE_LOCKED_SHAREDCACHE, None])
def test_only_busy_and_locked_sqlite_codes_are_deferred(monkeypatch, code):
    def unavailable():
        error = sqlite3.OperationalError('database is locked')
        if code is not None:
            error.sqlite_errorcode = code
        raise error

    monkeypatch.setattr(reports, '_connect', unavailable)
    if code is None:
        with pytest.raises(sqlite3.OperationalError):
            reports.cleanup_ui_report_chunks()
    else:
        reports.cleanup_ui_report_chunks()
