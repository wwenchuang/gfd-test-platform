import sqlite3

import pytest


@pytest.fixture
def store(tmp_path):
    db = sqlite3.connect(tmp_path / 'ui.sqlite3', isolation_level=None)
    db.executescript('''
        PRAGMA foreign_keys=ON;
        CREATE TABLE batches (ui_batch_id TEXT PRIMARY KEY, created_ns INTEGER,
            execution_settled INTEGER, needs_job_sync INTEGER DEFAULT 0,
            report_requested_ns INTEGER, report_status TEXT, delivery_status TEXT DEFAULT 'not_requested');
        CREATE TABLE case_attempts (ui_batch_id TEXT, attempt_id TEXT, finished_ns INTEGER,
            last_event_ns INTEGER);
        CREATE TABLE device_leases (ui_batch_id TEXT);
        CREATE TABLE delivery_outbox (ui_batch_id TEXT, status TEXT);
        CREATE TABLE ui_report_heads (ui_batch_id TEXT REFERENCES batches);
        CREATE TABLE ui_report_snapshots (ui_batch_id TEXT REFERENCES batches, created_ns INTEGER);
        CREATE TABLE ui_report_evidence (ui_batch_id TEXT, created_ns INTEGER);
        CREATE TABLE ui_report_artifacts (ui_batch_id TEXT REFERENCES batches, content BLOB);
        CREATE TABLE ui_defect_reviews (batch_id TEXT, finished INTEGER, result TEXT);
        CREATE TABLE ui_screenshot_names (attempt_id TEXT);
        INSERT INTO batches VALUES ('old', 1, 1, 0, 2, 'ready', 'not_requested'),
            ('edge', 100, 1, 0, 100, 'ready', 'not_requested'),
            ('recent_run', 1, 1, 0, 2, 'ready', 'not_requested'),
            ('recent_report', 1, 1, 0, 2, 'ready', 'not_requested'),
            ('running', 1, 0, 0, 2, 'pending', 'not_requested'),
            ('delivery', 1, 1, 0, 2, 'ready', 'sending'),
            ('defect', 1, 1, 0, 2, 'ready', 'not_requested'),
            ('leased', 1, 1, 0, 2, 'ready', 'not_requested');
        INSERT INTO case_attempts VALUES ('old','old_attempt',3,4), ('recent_run','recent_attempt',100,101);
        INSERT INTO device_leases VALUES ('leased');
        INSERT INTO ui_defect_reviews VALUES ('defect',1,'{}');
        INSERT INTO ui_report_heads SELECT ui_batch_id FROM batches;
        INSERT INTO ui_report_artifacts SELECT ui_batch_id, zeroblob(200) FROM batches;
        INSERT INTO ui_report_evidence SELECT ui_batch_id, 10 FROM batches;
        INSERT INTO ui_report_snapshots SELECT ui_batch_id, 12 FROM batches;
        UPDATE ui_report_snapshots SET created_ns=101 WHERE ui_batch_id='recent_report';
        INSERT INTO ui_screenshot_names VALUES ('old_attempt'), ('recent_attempt');
    ''')
    yield db
    db.close()


def test_report_retention_keeps_recent_active_and_defect_evidence(store):
    from task_server.services.ui_report_retention import expire_reports

    result = expire_reports(store, 100)
    assert result == {'batches': 1, 'reports': 1, 'artifacts': 1}
    assert store.execute("SELECT report_status FROM batches WHERE ui_batch_id='old'").fetchone() == ('expired',)
    assert not store.execute("SELECT 1 FROM ui_report_heads WHERE ui_batch_id='old'").fetchone()
    assert store.execute('SELECT COUNT(*) FROM ui_report_artifacts').fetchone() == (7,)
    assert store.execute('SELECT attempt_id FROM ui_screenshot_names').fetchall() == [('recent_attempt',)]
    assert store.execute('SELECT COUNT(*) FROM case_attempts').fetchone() == (2,)
    assert store.execute('PRAGMA foreign_key_check').fetchall() == []
    assert expire_reports(store, 100) == {'batches': 0, 'reports': 0, 'artifacts': 0}


def test_preview_and_failed_delete_leave_report_unchanged(store):
    from task_server.services.ui_report_retention import expire_reports

    assert expire_reports(store, 100, dry_run=True) == {'batches': 1, 'reports': 1, 'artifacts': 1}
    store.execute("""CREATE TRIGGER deletion_error BEFORE DELETE ON ui_report_artifacts
        BEGIN SELECT RAISE(ABORT, 'test deletion failure'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        expire_reports(store, 100)
    assert store.execute("SELECT report_status FROM batches WHERE ui_batch_id='old'").fetchone() == ('ready',)
    assert store.execute("SELECT 1 FROM ui_report_heads WHERE ui_batch_id='old'").fetchone() == (1,)


def test_protected_batch_not_counted_or_removed(store):
    from task_server.services.ui_report_retention import expire_reports
    for preview in [True, False]:
        assert not expire_reports(store, 100, dry_run=preview, protected={'old'})['batches']
    assert store.execute("SELECT report_status FROM batches WHERE ui_batch_id='old'").fetchone()[0] == 'ready'


def test_pending_defect_approval_and_sent_receipts_are_preserved(store):
    from task_server.services.ui_report_retention import expire_reports
    store.execute("CREATE TABLE ui_defect_approvals(batch_id TEXT)")
    store.execute("INSERT INTO ui_defect_approvals VALUES ('old')")
    assert not expire_reports(store, 100)['batches']
    store.execute('DELETE FROM ui_defect_approvals')
    store.execute("INSERT INTO delivery_outbox VALUES ('old','sent')")
    assert not expire_reports(store, 100)['batches']


def test_preview_never_creates_missing_db(tmp_path):
    from task_server.services.ui_report_retention import open_db
    with pytest.raises(sqlite3.OperationalError):
        open_db(tmp_path/'missing', True)
    assert not (tmp_path/'missing').exists()
    db = sqlite3.connect(tmp_path/'test')
    db.close()
    conn = open_db(tmp_path/'test', True)
    with pytest.raises(sqlite3.OperationalError):
        conn.execute('CREATE TABLE forbidden(id TEXT)')
    conn.close()


def test_no_unlisted_batch_can_be_expired(store):
    from task_server.services.ui_report_retention import expire_reports
    assert expire_reports(store, 100, allowed=set())['batches'] == 0
    assert expire_reports(store, 100, allowed={'old'})['batches'] == 1


def test_scheduled_references_and_missing_sources(tmp_path, store):
    from task_server.services.ui_report_retention import protected_batches
    store.executescript("""
        CREATE TABLE ui_defect_receipts(detail TEXT);
        CREATE TABLE ui_defect_approvals(batch_id TEXT);
        ALTER TABLE ui_report_snapshots ADD COLUMN report_revision TEXT;
    """)
    names = ['uib_' + ch * 32 for ch in 'abcdef']
    for key in names:
        store.execute("INSERT INTO batches (ui_batch_id) VALUES (?)", (key,))
    store.execute("INSERT INTO case_attempts VALUES (?, ?, 1, 1)", (names[1], '2'*32))
    store.execute("INSERT INTO ui_report_snapshots VALUES (?, 1, ?)", (names[2], '7'*64))
    (tmp_path/'midscene-mobile-builds').mkdir()
    for stem, tables in {
        'requirement-design':'requirement_handoffs requirement_qa_report_details requirement_stage_progress delivery_knowledge feishu_qa_plans',
        'visual-regression':'candidates reviews baselines',
        'visual-comparisons':'comparisons', 'mobile-qa-special':'runs',
        'failure-analysis':'tasks', 'ui-case-drafts':'draft_publications',
        'midscene-mobile-builds/notices':'mobile_acceptance',
    }.items():
        c = sqlite3.connect(tmp_path/(stem+'.sqlite3'))
        for table in tables.split():
            c.execute(f"CREATE TABLE {table}(ref TEXT)")
            if table in ('requirement_handoffs', 'reviews', 'mobile_acceptance'):
                c.execute(f"INSERT INTO {table} VALUES (?)", ({'requirement_handoffs':names[0], 'reviews':'2'*32, 'mobile_acceptance':'7'*64}[table],))
        c.commit()
        c.close()
    for key in ('3d-daily','3d-ios-nightly','ui-schedules'):
        (tmp_path/('midscene-'+key)).mkdir()
    (tmp_path/'midscene-3d-daily/day.json').write_text('{"id":"'+names[3]+'"}')
    store.execute("INSERT INTO ui_defect_receipts VALUES (?)", (names[4],))
    assert protected_batches(store,tmp_path,tmp_path) == set(names[:5])
    (tmp_path/'failure-analysis.sqlite3').unlink()
    with pytest.raises(sqlite3.OperationalError):
        protected_batches(store,tmp_path,tmp_path)
