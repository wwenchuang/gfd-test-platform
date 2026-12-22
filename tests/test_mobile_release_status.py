"""End-to-end against isolated notice and UI stores. No dispatch, no live Feishu."""
import hashlib
import json
import sqlite3

import pytest

from task_server.services import mobile_release_replay as replay, requirement_intake as intake

CFG = dict(user_id='qa', project_key='project', app_id='com.shared')
NOTICE = 'om_build'
PARENT = 'uib_parent'


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


@pytest.fixture
def stores(tmp_path, monkeypatch):
    ui_path = tmp_path / 'ui.sqlite'
    monkeypatch.setenv('TASK_UI_EXECUTION_DB', str(ui_path))
    db = sqlite3.connect(':memory:')
    replay.schema(db)
    ui = sqlite3.connect(ui_path)
    ui.execute('''CREATE TABLE batches(ui_batch_id TEXT PRIMARY KEY, owner_user_id, app_id,
        idempotency_key, selection_json, status, execution_settled, needs_job_sync, created_ns,
        UNIQUE(owner_user_id, idempotency_key))''')
    yield db, ui
    ui.close()
    db.close()


def add(stores, n, outcome='failed', phase='remaining', platform='android', state=None):
    db, ui = stores
    device = platform + '-phone'
    prefix = NOTICE + '@' + device if platform == 'android' else NOTICE
    parent = PARENT + platform
    package = 'com.ios' if platform == 'ios' else CFG['app_id']
    build = dict(build_id=NOTICE, version_name='2', version_code='5', package=package, environment='qa')
    identity = dict(build, source_id='src', design_id='design', device_id=device, parent_smoke=parent,
                    reviewed_scripts=[str(n)])
    revision = digest(intake._json(identity))
    key = prefix + '/review/' + revision
    scope = dict(message_id=NOTICE, requirement_id='56', source_id='src', design_id='design',
                 platform=platform, runner='runner', device=device, package=package, version='2',
                 code='5', build='70', identity=identity, revision=revision)
    target = dict(runner_id='runner', device_id=device, platform=platform)
    selection = dict(expected_build=build, targets=[target], app_id=CFG['app_id'])
    def batch(stage, status):
        bid = f'uib_{n}_{stage}'
        event = dict(source='feishu-project:project', requirement_id='56', app_id=CFG['app_id'],
                     revision=digest(revision + '/' + stage))
        rid = digest(intake._json(['qa', *(event[k] for k in intake.IDS)]))
        with ui:
            ui.execute('INSERT INTO batches VALUES (?,?,?,?,?,?,?,?,?)',
                       (bid,'qa',CFG['app_id'],f'requirement-{rid}-{platform}',json.dumps(selection),
                        status,1,0,n))
        return bid
    smoke = batch('smoke', outcome if phase == 'smoke' else 'passed')
    remaining = batch('remaining',outcome) if phase == 'remaining' else None
    state = state or ('running' if remaining else 'smoke_running')
    with db:
        db.execute('INSERT OR IGNORE INTO mobile_release_runs VALUES (?,?,?,?,?,?,?)',
                   (prefix,'qa','{}','smoke_blocked',parent,None,None))
        db.execute('INSERT INTO mobile_release_runs VALUES (?,?,?,?,?,?,?)',
                   (key,'qa',json.dumps(scope),state,smoke,remaining,'unchanged receipt'))
    return key


def rows(db):
    return db.execute('SELECT * FROM mobile_release_runs ORDER BY rowid').fetchall()


def test_worker_reconciles_only_superseded_reviews_and_preserves_evidence(stores):
    db, ui = stores
    expected = {}
    for n, outcome in enumerate(['failed', 'cancelled', 'interrupted', 'passed']):
        expected[add(stores,n,outcome)] = outcome
    expected[add(stores,4,'passed','smoke','ios')] = 'smoke_passed'
    expected[add(stores,5,'cancelled','smoke','ios')] = 'cancelled'
    add(stores,6,'passed','remaining','ios',state='failed')
    add(stores,7,'failed','remaining','android',state='running')
    before = rows(db)
    ui_changes = ui.total_changes
    replay.tick(db, CFG, [])
    after = rows(db)
    assert after == [(*r[:3],expected.get(r[0],r[3]),*r[4:]) for r in before]
    assert ui.total_changes == ui_changes
    count = db.total_changes
    replay.tick(db, CFG, [])
    assert rows(db) == after and db.total_changes == count


@pytest.mark.parametrize('mismatch', ['not_settled','sync','unknown','owner','app','key','selection',
    'target','build','missing','scope','receipt_changed','newer_missing','smoke_live','swapped',
    'remaining_not_bound','other_project','active','different_parent','different_platform','invalid_json'])
def test_never_guesses_a_result(stores, mismatch, monkeypatch):
    db, ui = stores
    key = add(stores,1,'passed')
    next_key = add(stores,2,platform='ios' if mismatch=='different_platform' else 'android')
    cfg = dict(CFG)
    edits = dict(not_settled='execution_settled=0',sync='needs_job_sync=1',unknown="status='running'",
                 owner="owner_user_id='else'",app="app_id='other'",key="idempotency_key='wrong'",
                 selection="selection_json='null'",target="selection_json=json_set(selection_json,'$.targets[0].device_id','else')",
                 build="selection_json=json_set(selection_json,'$.expected_build.version_code','0')")
    if mismatch in edits:
        ui.execute("UPDATE batches SET "+edits[mismatch]+" WHERE ui_batch_id='uib_1_remaining'")
    if mismatch in ('missing','newer_missing'):
        ui.execute('DELETE FROM batches WHERE ui_batch_id=?',('uib_1_remaining' if mismatch=='missing' else 'uib_2_smoke',))
    if mismatch=='smoke_live':
        ui.execute("UPDATE batches SET execution_settled=0 WHERE ui_batch_id='uib_1_smoke'")
    if mismatch=='scope':
        db.execute("UPDATE mobile_release_runs SET scope=json_set(scope,'$.identity.device_id','x') WHERE message_id=?",(key,))
    if mismatch=='invalid_json':
        db.execute("UPDATE mobile_release_runs SET scope='{' WHERE message_id=?",(key,))
    if mismatch=='different_parent':
        db.execute("UPDATE mobile_release_runs SET smoke='other' WHERE message_id=?",(NOTICE+'@android-phone',))
    if mismatch=='receipt_changed':
        db.execute("UPDATE mobile_release_runs SET status='smoke_blocked' WHERE message_id=?",(key,))
    if mismatch=='swapped':
        db.execute('UPDATE mobile_release_runs SET remaining=smoke WHERE message_id=?',(key,))
    if mismatch=='remaining_not_bound':
        db.execute("UPDATE mobile_release_runs SET remaining=NULL,status='smoke_running' WHERE message_id=?",(key,))
    if mismatch=='other_project':
        cfg['project_key']='other'
    if mismatch=='active':
        monkeypatch.setattr(replay,'_rule_notices',lambda *a:[(NOTICE,'android')])
        monkeypatch.setattr(replay,'advance',lambda *a:('android','remaining','uib_1_remaining','running'))
    db.commit()
    ui.commit()
    before = rows(db)
    replay.tick(db, cfg, [{}] if mismatch=='active' else [])
    assert rows(db) == before and key != next_key


def test_compare_and_swap_keeps_a_concurrent_handoff(stores):
    from task_server.services import mobile_release_status as status, ui_execution_store
    db, _ = stores
    key = add(stores,1)
    add(stores,2)
    changes = status.plan(db, CFG, ui_execution_store.default_db_path())
    assert [change.key for change in changes] == [key]
    with db:
        db.execute("UPDATE mobile_release_runs SET remaining='another' WHERE message_id=?", (key,))
        assert status.apply(db, changes) == 0
    assert db.execute('SELECT status,remaining FROM mobile_release_runs WHERE message_id=?',(key,)).fetchone() == ('running','another')


def test_unavailable_store_is_deferred_and_not_created(stores, tmp_path, monkeypatch, capsys):
    db, _ = stores
    add(stores,1)
    add(stores,2)
    before = rows(db)
    missing = tmp_path / 'missing.db'
    monkeypatch.setenv('TASK_UI_EXECUTION_DB',str(missing))
    replay.tick(db, CFG, [])
    assert 'RELEASE_HISTORY deferred' in capsys.readouterr().out
    assert rows(db) == before and not missing.exists()


def test_another_owner_plain_release_and_waiting_gate_are_never_finalized(stores):
    db, _ = stores
    key = add(stores,1)
    add(stores,2)
    with db:
        db.execute("UPDATE mobile_release_runs SET owner='another' WHERE message_id=?", (key,))
        db.execute("UPDATE mobile_release_runs SET status='smoke_running' WHERE message_id=?", (NOTICE+'@android-phone',))
    before = rows(db)
    replay.tick(db, CFG, [])
    assert rows(db) == before
