"""Command detail can observe a leased, running retry without changing the stored receipt."""
import json
import os
from types import SimpleNamespace

import pytest

from task_server.services import feishu_development_design as generation
from task_server.services import requirement_command_jobs as jobs


@pytest.fixture
def active(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs.designs, '_root', lambda: tmp_path)
    monkeypatch.setattr(jobs, 'time', SimpleNamespace(time=lambda: 3000))
    selection = dict(version_case_design=True, planning_version_id='52')
    command = dict(status='prepare_cases', intent='design_cases', project='proj', app_id='app',
                   requirement_id='71', title='需求', selection=selection)
    key = jobs.enqueue('user', command)['id']
    meta = dict(source_type='excerpt', version='rev', app='app',
                requirement_ref=dict(source='feishu-project:proj', app_id='app', requirement_id='71', revision='rev'),
                clauses=[dict(id='P1', text='【PRD 文档表格 · 内容 第 1 行】字段 ｜ 内容')])
    sid = jobs.designs._source_id(meta)
    receipt = dict(status='design_failed', reason='model_timeout', updated_at=600, selection=selection,
                   design_only_recovery=True, design_pin=['71', '52', 'design', ['52', '53']],
                   planning_version_ids=['52'], material_revision='rev',
                   design=dict(source_id=sid, design_id='a' * 32, status='design_failed', reason='model_timeout'))
    with jobs.designs._db() as db:
        db.execute('UPDATE requirement_commands SET result=?, due=1600 WHERE id=?', (json.dumps(receipt), key))
        db.execute("INSERT INTO sources VALUES('user',?,?,1)", (sid, json.dumps(meta)))
        for attempt, status in enumerate(['failed', 'running']):
            request = generation.design_request(sid, attempt, embedded_review=True)
            db.execute('INSERT INTO designs VALUES(?,?,?,?,?,?,?,?,?)',
                       ('ab'[attempt] * 32, 'user', sid, request, status, (1, 1100)[attempt],
                        (595, None)[attempt], None, ('model_timeout', None)[attempt]))
        row = db.execute('SELECT * FROM requirement_commands WHERE id=?', (key,)).fetchone()
    locks = dict(story=jobs._try_version_design_lock(row), model=jobs.designs._lock())
    try:
        yield SimpleNamespace(key=key, sid=sid, locks=locks, receipt=receipt, command=command,
                              read=lambda: jobs.read('user', key))
    finally:
        for fd in locks.values():
            os.close(fd)


def snapshot():
    with jobs.designs._db() as db:
        return [tuple(row) for table in ('requirement_commands', 'designs', 'sources')
                for row in db.execute('SELECT * FROM ' + table)]


@pytest.mark.parametrize('now', [1200, 3000])
def test_real_locks_prove_retry_even_after_the_ten_minute_lease(active, monkeypatch, now):
    monkeypatch.setattr(jobs, 'time', SimpleNamespace(time=lambda: now))
    before = snapshot()
    view = active.read()
    assert view['status'] == 'design_running' and 'reason' not in view
    assert not view.get('design') and view['id'] == active.key
    assert snapshot() == before
    with pytest.raises(jobs.designs.Missing):
        jobs.read('outsider', active.key)


@pytest.mark.parametrize('lock', ['story', 'model'])
def test_unlocked_file_is_not_a_live_worker(active, lock):
    os.close(active.locks.pop(lock))
    assert active.read() == dict(active.receipt, id=active.key)


@pytest.mark.parametrize('change', [
    "UPDATE designs SET request='manual' WHERE status='running'",
    "UPDATE designs SET owner='other' WHERE status='running'",
    "UPDATE designs SET source='other' WHERE status='running'",
    "UPDATE designs SET created=999 WHERE status='running'",
    "UPDATE designs SET created=3001 WHERE status='running'",
    "UPDATE designs SET finished=1200 WHERE status='running'",
    "UPDATE designs SET status='completed' WHERE status='running'",
    "UPDATE designs SET status='completed' WHERE status='failed'",
    "UPDATE designs SET request='manual' WHERE status='failed'",
    "UPDATE sources SET meta=replace(meta, '71', '72')",
    "UPDATE requirement_commands SET due=9223372036854775807",
    "UPDATE requirement_commands SET due=660",
    "UPDATE requirement_commands SET story='72'",
    "UPDATE requirement_commands SET result=replace(result, '52', '54')",
    "UPDATE requirement_commands SET result=replace(result, 'rev', 'wrong')",
    "INSERT INTO designs VALUES('c', 'user', 'other', 'other', 'running', 1200, NULL, NULL, NULL)",
])
def test_no_inference_from_ambiguous_or_unrelated_work(active, change):
    with jobs.designs._db() as db:
        db.execute(change)
    before = snapshot()
    assert active.read()['status'] == 'design_failed'
    assert snapshot() == before


def test_other_version_may_own_the_same_story_lock(active):
    jobs.enqueue('user', dict(active.command, selection=dict(version_case_design=True, planning_version_id='53')))
    assert active.read()['status'] == 'design_failed'


def test_new_algorithm_recovery_is_also_visible(active):
    with jobs.designs._db() as db:
        db.execute("UPDATE designs SET request=? WHERE status='running'",
                   (generation._embedded_recovery_requests(active.sid)[0],))
    assert active.read()['status'] == 'design_running'


def test_version_list_shares_retry_hint_only_for_display_with_one_running_query(active):
    from task_server.services import my_test_versions as versions, requirement_intake

    with requirement_intake._db() as db:
        # An inactive history of unrelated failed receipts must not multiply the scans.
        for story in range(100, 160):
            result = dict(active.receipt, design=dict(active.receipt['design'], source_id=str(story)))
            db.execute('INSERT INTO requirement_commands VALUES (?,?,?,?,?,?,?)', (
                str(story), 'user', json.dumps(['proj', 'app']), str(story), 'design_cases', json.dumps(result), 1600))
        db.commit()
        trace = []
        db.set_trace_callback(trace.append)
        scope = dict(by_version=True)
        _, records = versions._receipts(db, 'user', {'proj': ['app']}, for_display=True, **scope)
        live = records['proj', '71']['52']['design_cases']
        assert versions.summarize_command(live)['status'] == 'design_running'
        assert 'reason' not in live and 'design' not in live
        assert all(records['proj', str(i)]['52']['design_cases']['status'] == 'design_failed' for i in range(100, 160))
        assert len([sql for sql in trace if "FROM designs WHERE status='running'" in sql]) == 1
        assert len([sql for sql in trace if "FROM sources" in sql]) == 1
        trace.clear()
        _, source = versions._receipts(db, 'user', {'proj': ['app']}, **scope)
        raw = source['proj', '71']['52']['design_cases']
        assert raw['status'] == 'design_failed' and raw['reason'] == 'model_timeout'
        assert raw['design'] == active.receipt['design']
        assert not any('FROM designs' in sql for sql in trace)


@pytest.mark.parametrize('scenario', [
    'live', 'tampered', 'no_hash', 'valid_audit', 'old_revision', 'wrong_reason', 'wrong_nested_reason',
    'wrong_id', 'wrong_attempt', 'early_attempt', 'not_started', 'old_error', 'finished', 'not_locked',
])
def test_private_second_attempt_needs_intact_incomplete_audit_and_active_successor(active, scenario):
    from task_server.services import requirement_coverage as coverage
    from task_server.services import my_test_versions as versions, requirement_intake

    note = 'prd_audit_incomplete'
    receipt = dict(active.receipt, reason=note, design=dict(active.receipt['design'], reason=note))
    audit = dict(completed=scenario == 'valid_audit', rule_count=1, skill_revision=coverage.AUDIT_REVISION,
                 source_review=dict(completed=True, checked=1, pending=[], added=[], links={'P1.1': ['R1']}))
    draft = dict(evidence=dict(embedded_prd_audit=audit, input_sha256='7' * 64), checks=dict(partial=True),
                 coverage=dict(requirements=[dict(source='P1', audit_rule='R1')]), cases=[dict(id='C1')])
    if scenario == 'old_revision':
        audit['skill_revision'] = 'old'
    if scenario != 'no_hash':
        draft['evidence']['audit_sha256'] = coverage.audit_fingerprint(draft)
    if scenario == 'tampered':
        draft['cases'][0]['expected'] = 'changed'
    if scenario == 'wrong_reason':
        receipt['reason'] = 'model_timeout'
    if scenario == 'wrong_nested_reason':
        receipt['design']['reason'] = 'model_timeout'
    if scenario == 'wrong_id':
        receipt['design']['design_id'] = 'c' * 32
    if scenario == 'not_locked':
        os.close(active.locks.pop('model'))
    with requirement_intake._db() as db:
        db.execute('UPDATE requirement_commands SET result=?,due=? WHERE id=?',
                   (json.dumps(receipt), {'not_started': 660, 'early_attempt': 1600}.get(scenario, 3100), active.key))
        db.execute("UPDATE designs SET request=?,created=?,finished=? WHERE status='running'",
                   (generation.design_request(active.sid, 2, embedded_review=True),
                    1100 if scenario == 'early_attempt' else 2600, 2700 if scenario == 'finished' else None))
        db.execute("UPDATE designs SET status='completed',request=?,result=?,error=?,finished=? WHERE status='failed'",
                   (generation.design_request(active.sid, 0 if scenario == 'wrong_attempt' else 1, embedded_review=True),
                    json.dumps(draft), 'error' if scenario == 'old_error' else None, 595))
        db.commit()
        before = snapshot()
        view = active.read()
        _, records = versions._receipts(db, 'user', {'proj': ['app']}, by_version=True, for_display=True)
        summary = records['proj', '71']['52']['design_cases']
        assert snapshot() == before
        if scenario == 'live':
            assert view['status'] == summary['status'] == 'design_running'
            assert all(not item.get('reason') and not item.get('design') for item in (view, summary))
        else:
            assert view == dict(receipt, id=active.key) and summary['status'] == 'design_failed'
