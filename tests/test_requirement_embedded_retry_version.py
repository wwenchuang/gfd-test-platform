"""A failed embedded design can recover once per algorithm, without reopening good work."""
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest

from task_server.services import feishu_development_design as generation
from task_server.services import requirement_coverage as coverage
from task_server.services import requirement_design as store


SID = 'b' * 64


def deployed_key(attempt=0, *, embedded=True):
    label = f'development-design/{SID}/requirement-design.zh.v22'
    if embedded:
        label += '/embedded-prd-coverage-review-13'
    if attempt:
        label += f'/retry-{attempt}'
    return sha256(label.encode()).hexdigest()[:32]


def signed_result():
    audit = dict(completed=True, rule_count=1, skill_revision=coverage.AUDIT_REVISION,
                 source_review=dict(completed=True, checked=1, pending=[], added=[], links={'P1.1': ['R1']}))
    result = dict(evidence=dict(embedded_prd_audit=audit), cases=[dict(id='C1')],
                  coverage=dict(requirements=[dict(source='P1', audit_rule='R1')]))
    result['evidence']['audit_sha256'] = coverage.audit_fingerprint(result)
    assert coverage.audit_complete(result)
    return result


@pytest.fixture
def work(monkeypatch, tmp_path):
    monkeypatch.setattr(store, '_root', lambda: tmp_path / 'design')
    monkeypatch.setattr(generation, 'store_source', lambda *_: SID)
    clock = [10000]
    monkeypatch.setattr(generation, 'time', SimpleNamespace(time=lambda: clock[0]))
    calls = []

    def insert(key, state='failed', created=1):
        result = None
        if state == 'completed':
            result = signed_result()
        elif state == 'partial':
            state = 'completed'
            result = dict(evidence=dict(embedded_prd_audit=dict(completed=False)))
        with store._db() as db:
            db.execute('INSERT INTO designs VALUES(?,?,?,?,?,?,?,?,?)',
                       (key, 'qa', SID, key, state, created, created,
                        json.dumps(result) if result else None, 'invalid_refs' if state == 'failed' else None))

    def start(owner, username, sid, key, *, wait):
        assert (owner, username, sid, wait) == ('qa', 'tester', SID, True)
        with store._db() as db:
            row = db.execute('SELECT * FROM designs WHERE request=?', (key,)).fetchone()
        if row:
            return store._run(row)
        calls.append(key)
        insert(key, created=clock[0])
        return dict(id=key, status='failed', error='invalid_refs')

    monkeypatch.setattr(store, 'start', start)

    def run(allowed=True, embedded=True, origin='latest'):
        cfg = dict(user_id='qa', username='tester', prd_images=[object()] if embedded else [])
        if allowed is not None:
            cfg['_allow_embedded_algorithm_retry'] = allowed
            if origin == 'latest':
                origin = (SID, calls[-1] if calls else deployed_key(2))
            if origin:
                cfg['_embedded_retry_origin'] = origin
        return generation.create_design(cfg, dict(acceptance_criteria=['正文']), None)

    return SimpleNamespace(run=run, insert=insert, calls=calls, clock=clock)


@pytest.mark.parametrize('state', ['failed', 'partial'])
def test_authorized_original_can_resume_an_exhausted_generation_once(work, state):
    for attempt in range(3):
        work.insert(deployed_key(attempt), state, created=attempt + 1)
    receipt = work.run()
    assert len(work.calls) == 1 and receipt['design_id'] == work.calls[0]
    assert work.run() == receipt
    work.clock[0] += 299
    assert work.run() == receipt
    work.clock[0] += 1
    assert work.run(False) == receipt
    second = work.run()
    assert len(work.calls) == 2 and second != receipt
    work.clock[0] += 1799
    assert work.run() == second
    work.clock[0] += 1
    third = work.run()
    work.clock[0] += 90000
    assert work.run() == third and len(work.calls) == 3
    with store._db() as db:
        rows = db.execute('SELECT * FROM designs ORDER BY created').fetchall()
        assert len(rows) == 6 and [r['request'] for r in rows[:3]] == [deployed_key(i) for i in range(3)]
        assert all((r['result'] is not None) == (state == 'partial') for r in rows[:3])


@pytest.mark.parametrize('allowed', [None, False, 1, 'yes'])
def test_only_explicit_authorization_can_open_an_exhausted_generation(work, allowed):
    work.insert(deployed_key(2))
    assert work.run(allowed)['design_id'] == deployed_key(2)
    assert not work.calls


@pytest.mark.parametrize('state', ['completed', 'running'])
def test_good_or_live_deployed_design_is_reused(work, state):
    work.insert(deployed_key(), state)
    assert work.run(origin=(SID, deployed_key()))['design_id'] == deployed_key()
    assert not work.calls


@pytest.mark.parametrize('state', ['completed', 'running'])
def test_late_failure_cannot_restart_a_source_with_a_good_or_live_design(work, state):
    work.insert(deployed_key(), state)
    work.insert(deployed_key(2), created=5)
    work.run()
    assert not work.calls


def test_new_failure_never_falls_back_to_a_late_legacy_success(work):
    work.insert(deployed_key(2))
    first = work.run()
    assert work.calls
    work.insert(deployed_key(), 'completed', created=20000)
    work.clock[0] += 30000
    assert work.run() == first and len(work.calls) == 1
    with store._db() as db:
        for options in ({}, {'allow_legacy': False}, {'embedded_review': True}):
            assert generation.last_design(db, 'qa', SID, **options)['id'] == first['design_id']
        assert generation.last_design(db, 'other', SID) is None
        assert generation.last_design(db, 'qa', SID, embedded_review=False) is None


def test_ordinary_design_never_gets_an_extra_attempt(work):
    key = deployed_key(2, embedded=False)
    work.insert(key)
    assert work.run(embedded=False)['design_id'] == key and not work.calls


def test_same_material_without_a_prior_failure_keeps_the_original_request(work):
    assert work.run(None)['design_id'] == deployed_key()
    assert work.calls == [deployed_key()]


def test_partial_recovery_cannot_expose_delayed_legacy_success_to_frozen_build(work):
    work.insert(deployed_key(2))
    current = work.run()['design_id']
    assert current != deployed_key(2)
    work.insert(deployed_key(), 'completed', created=20000)
    partial = dict(evidence=dict(embedded_prd_audit=dict(completed=False)))
    with store._db() as db:
        db.execute("UPDATE designs SET status='completed',result=? WHERE id=?", (json.dumps(partial), current))
        assert generation.last_design(db, 'qa', SID) is None
        assert generation.last_design(db, 'qa', SID, allow_legacy=False) is None
        assert generation.last_design(db, 'qa', SID, embedded_review=True)['id'] == current


@pytest.mark.parametrize('origin', [None, (SID, 'wrong-design'), ('wrong-source', deployed_key(2))])
def test_retry_needs_exact_original_material_and_design(work, origin):
    work.insert(deployed_key(2))
    work.run(origin=origin)
    assert not work.calls


def test_changed_material_cannot_start_a_fresh_generation_as_a_retry(work):
    assert work.run(origin=('wrong-source', deployed_key(2)))['status'] == 'design_inputs_changed'
    assert not work.calls


@pytest.mark.parametrize('state', ['running', 'completed'])
def test_worker_poll_without_retry_origin_reads_existing_recovery(work, state):
    work.insert(deployed_key(2))
    current = work.run()['design_id']
    with store._db() as db:
        db.execute('UPDATE designs SET status=?,result=? WHERE id=?',
                   (state, json.dumps(signed_result()) if state == 'completed' else None, current))
    readback = work.run(None)
    assert readback['status'] == 'design_' + state and readback['design_id'] == current
    assert len(work.calls) == 1


def test_stale_retry_receipt_cannot_claim_another_attempt(work):
    work.insert(deployed_key(2))
    first = work.run()
    work.clock[0] += 3000
    assert work.run(origin=(SID, deployed_key(2))) == first
    assert len(work.calls) == 1
