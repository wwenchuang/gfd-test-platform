"""Reconcile Feishu defects against a separately published H5 QA revision."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time

from . import feishu_project_client as project, requirement_defect_retest as retest
from . import requirement_scripts, ui_execution_service as execution
from .operation_attribution import actor_context, actor_from_trusted_username
from .ui_execution_contract import require_ui_actor

DATABASE = Path('/var/lib/midscene-requirement-events/h5-retests.sqlite3')
MODULE = re.compile(r'[A-Za-z0-9_-]{1,64}')
REVISION = re.compile(r'[A-Za-z0-9_.-]{1,80}')
STORY = re.compile(r'[1-9][0-9]{0,18}')
ENVIRONMENTS = {'qa', 'h5_pre'}
TERMINAL = {'defect_closed', 'h5_assertion_failed', 'h5_page_revision_unverified'}
HD_APP = 'com.kfb.model.hd'


def connect():
    db = sqlite3.connect(DATABASE, timeout=5)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS h5_releases (
            project TEXT, environment TEXT, module TEXT, sequence INTEGER, revision TEXT, payload TEXT NOT NULL,
            PRIMARY KEY(project,environment,module,sequence), UNIQUE(project,environment,module,revision));
        CREATE TABLE IF NOT EXISTS h5_defect_sources (
            owner TEXT, project TEXT, issue INTEGER, story TEXT, module TEXT, app TEXT, platform TEXT,
            batch TEXT, case_id TEXT, revision TEXT, step TEXT,
            PRIMARY KEY(owner,project,issue,platform,batch,case_id));
        CREATE TABLE IF NOT EXISTS h5_defect_runs (
            owner TEXT, project TEXT, issue INTEGER, release TEXT, story TEXT, state TEXT, batch TEXT, updated INTEGER,
            PRIMARY KEY(owner,project,issue,release));
    """)
    return db


def record(project_key, data):
    fields = {'environment', 'module', 'revision', 'sequence', 'requirement_id', 'issue_ids'}
    if not isinstance(data, dict) or set(data) != fields:
        raise ValueError('h5_release_invalid')
    env, module, revision, sequence, story, issues = (data[k] for k in
        ('environment', 'module', 'revision', 'sequence', 'requirement_id', 'issue_ids'))
    if (env not in ENVIRONMENTS or not all(isinstance(v, str) and pattern.fullmatch(v)
            for v, pattern in ((module, MODULE), (revision, REVISION), (story, STORY)))
            or type(sequence) is not int or not 0 < sequence < 10**18
            or not isinstance(issues, list) or not 1 <= len(issues) <= 100
            or any(type(issue) is not int or not 0 < issue < 10**18 for issue in issues)):
        raise ValueError('h5_release_invalid')
    payload = json.dumps(dict(data, issue_ids=sorted(set(issues))), sort_keys=True)
    with closing(connect()) as db, db:
        db.execute('BEGIN IMMEDIATE')
        existing = db.execute("""SELECT payload FROM h5_releases WHERE (project,environment,module)=(?,?,?)
                                 AND (sequence=? OR revision=?)""",
                              (project_key, env, module, sequence, revision)).fetchall()
        if existing and existing != [(payload,)]:
            raise ValueError('h5_release_identity_conflict')
        if not existing:
            db.execute('INSERT INTO h5_releases VALUES (?,?,?,?,?,?)',
                       (project_key, env, module, sequence, revision, payload))


def latest_release(db, project_key, story, module, issue, environment):
    row = db.execute("""SELECT payload FROM h5_releases WHERE (project,environment,module)=(?,?,?)
                       ORDER BY sequence DESC LIMIT 1""", (project_key, environment, module)).fetchone()
    if row:
        data = json.loads(row[0])
        if data['requirement_id'] == story and issue in data['issue_ids']:
            return data
    return None


def remember(cfg, issue, story, module, batch, attempt, step):
    if (batch['app_id'] != HD_APP or not MODULE.fullmatch(module)
            or not STORY.fullmatch(str(story)) or type(issue) is not int or issue <= 0):
        return
    with closing(connect()) as db, db:
        db.execute('INSERT OR IGNORE INTO h5_defect_sources VALUES (?,?,?,?,?,?,?,?,?,?,?)', (
            batch['owner_user_id'], cfg['project_key'], issue, str(story), module, batch['app_id'],
            attempt['platform'], batch['ui_batch_id'], attempt['case_id'], attempt['case_revision'], step))


def proven(attempt, release, step):
    if (attempt.get('status') != 'passed' or not attempt.get('step_progress_known')
            or not attempt.get('stop_confirmed') or not attempt.get('started_ns') or not attempt.get('finished_ns')
            or not any((s['step_id'], s['status']) == (step, 'passed') for s in attempt.get('steps', ()))):
        return False
    head = ((attempt.get('result') or {}).get('stdout') or '').split('\n', 1)[0]
    if not head.startswith('QA_H5_VERSION '):
        return False
    try:
        proof = json.loads(head.removeprefix('QA_H5_VERSION '))
    except ValueError:
        return False
    return proof == dict({k: release[k] for k in ('environment', 'module', 'revision')},
                         job_id=attempt['job_id'], device_id=attempt['device_id'])


def _submit(actor, owner, binding, release, key):
    from .feishu_build_plan import freeze_script_plan

    app, platform, original, case_id, revision, step = binding
    batch = execution.get_ui_batch(actor, original)
    if not batch or not batch['execution_settled'] or (batch['owner_user_id'], batch['app_id']) != (owner, app):
        raise ValueError('h5_original_batch_unverified')
    snapshots = [s for s in batch['snapshots'] if (s['case_id'], s['case_revision']) == (case_id, revision)]
    attempts = [a for a in batch['case_attempts'] if (a['case_id'], a['case_revision'], a['platform']) ==
                (case_id, revision, platform)]
    devices = {(a['runner_id'], a['device_id']) for a in attempts}
    if len(snapshots) != 1 or len(devices) != 1 or not any(
            a['status'] == 'failed' and a.get('stop_confirmed') and a.get('step_progress_known')
            and any((s['step_id'], s['status']) == (step, 'failed') for s in a['steps'])
            for a in attempts):
        raise ValueError('h5_original_assertion_unverified')
    snapshot, = snapshots
    runner, device = next(iter(devices))
    request = dict(app_id=app,cases=[dict(case_id=case_id,revision=revision)],
                   targets=[dict(platform=platform,runner_id=runner,device_id=device)],
                   test_data_refs=batch['selection'].get('test_data_refs', []),release_report={'enabled':True})
    proof = {field: release[field] for field in ('environment','module','revision')}
    plan_id = hashlib.sha256(key.encode()).hexdigest()
    asset = dict(snapshot['metadata'], case_id=case_id, revision=revision, platform=platform,
                 yaml_content=snapshot['source_yaml'], generated_plan=plan_id,
                 source_id=snapshot['metadata'].get('source_id'),design_case='h5-defect-retest', h5_retest=proof)
    plan = freeze_script_plan(owner, app, plan_id, lambda db: dict(
        smoke=request, assets={case_id:asset}, build=None, h5_retest=proof))
    token = requirement_scripts.active_assets.set(plan['assets'])
    try:
        return execution.create_ui_batch(actor, plan['smoke'], key)['ui_batch_id']
    finally:
        requirement_scripts.active_assets.reset(token)


def _save(db, key, story, state, batch=None):
    with db:
        db.execute("""INSERT INTO h5_defect_runs VALUES (?,?,?,?,?,?,?,?)
                    ON CONFLICT(owner,project,issue,release) DO UPDATE SET state=excluded.state,
                    batch=COALESCE(h5_defect_runs.batch,excluded.batch),updated=excluded.updated""",
                   (*key,story,state,batch,int(time.time())))


def advance(db, actor, cfg, target, story, issue, policy, headers):
    module = policy['h5_retest_module']
    environment = policy.get('h5_retest_environment','qa')
    linkage = policy.get('h5_issue_story_field','_field_linked_story')
    if not MODULE.fullmatch(module) or environment not in ENVIRONMENTS or not MODULE.fullmatch(linkage):
        raise ValueError('h5_retest_policy_invalid')
    owner, project_key = cfg['user_id'], cfg['project_key']
    release = latest_release(db, project_key, story, module, issue, environment)
    key = (owner,project_key,issue,release['revision'] if release else '')
    row = db.execute('SELECT state,batch FROM h5_defect_runs WHERE (owner,project,issue,release)=(?,?,?,?)',key).fetchone()
    if row and row[0] in TERMINAL:
        return
    review = retest.close_rule(policy)
    record = retest.read_issue(cfg,target,issue,headers,fields=('work_item_status',linkage))
    state = (record.get('work_item_status') or {}).get('state_key')
    field = next((f for f in record.get('fields', ()) if linkage in (f.get('field_key'),f.get('field_alias'))),{})
    if str(field.get('field_value','')) != story:
        return _save(db,key,story,'h5_requirement_mismatch')
    if state == (review or {}).get('closed_state','CLOSED'):
        return _save(db,key,story,'defect_closed')
    if state != (review or {}).get('from_state','RESOLVED'):
        return _save(db,key,story,'defect_waiting_for_resolution')
    sources = db.execute("""SELECT app,platform,batch,case_id,revision,step FROM h5_defect_sources
                           WHERE (owner,project,issue,story,module)=(?,?,?,?,?)""",
                         (owner,project_key,issue,story,module)).fetchall()
    if not release or len(sources) != 1:
        missing = 'h5_release_and_case_required' if not release and len(sources) != 1 else (
            'awaiting_h5_release' if not release else 'defect_retest_binding_missing')
        return _save(db,key,story,missing)
    if not review:
        return _save(db,key,story,'defect_close_mapping_required')
    binding, = sources
    app, platform, _, case_id, revision, step = binding
    require_ui_actor(actor, permission='platform.notify', app_id=app)
    bid = row[1] if row else None
    if not bid:
        identity = (project_key, issue, environment, module, release['revision'])
        operation = 'h5-retest-' + hashlib.sha256(json.dumps(identity).encode()).hexdigest()
        bid = _submit(actor, owner, binding, release, operation)
        return _save(db,key,story,'defect_retest_running',bid)
    batch = execution.get_ui_batch(actor,bid)
    if not batch or not batch['execution_settled']:
        return _save(db,key,story,'defect_retest_running')
    attempts = [a for a in batch['case_attempts'] if (a['platform'],a['case_id'],a['case_revision']) ==
                (platform,case_id,revision)]
    if not attempts:
        return _save(db,key,story,'h5_assertion_failed')
    attempt = max(attempts,key=lambda a:a['attempt_no'])
    if ((attempt.get('result') or {}).get('stderr') or '').startswith('H5 页面版本核验未通过'):
        return _save(db,key,story,'h5_page_revision_unverified')
    if batch['status'] != 'passed':
        return _save(db,key,story,'h5_assertion_failed')
    if not proven(attempt,release,step):
        return _save(db,key,story,'h5_page_revision_unverified')
    current = latest_release(db, project_key, story, module, issue, environment)
    if current != release:
        return _save(db,key,story,'awaiting_h5_release')
    label = f"{platform} HD · H5 {module} · {environment} · {release['revision']}"
    result = retest.finish(actor,cfg,target,story,policy,issue,bid,attempt,step,label,headers)
    _save(db,key,story,result['status'])


def tick(cfg, policies):
    from . import feishu_project_defects

    stories = policies.get(cfg['project_key'], {})
    h5 = {story: policy for story,policy in stories.items() if 'h5_retest_module' in policy}
    if not h5:
        return
    target = feishu_project_defects._config(cfg['app_id'])
    if not target or target['project_key'] != cfg['project_key']:
        raise ValueError('defect_scope_unverified')
    actor = actor_from_trusted_username(cfg['username'])
    if actor.get('user_id') != cfg['user_id'] or actor.get('kind') != 'user':
        raise PermissionError('release_owner_unavailable')
    headers = project.project_headers()
    with closing(connect()) as db, actor_context(actor):
        require_ui_actor(actor, permission='platform.notify', app_id=cfg['app_id'])
        for story,policy in h5.items():
            observed = {row[0] for row in db.execute('SELECT DISTINCT issue FROM h5_defect_sources WHERE (owner,project,story)=(?,?,?)',
                        (cfg['user_id'],cfg['project_key'],story))}
            observed.update(policy.get('h5_watch_issues', []))
            for issue in sorted(observed):
                try:
                    advance(db,actor,cfg,target,story,issue,policy,headers)
                except (ValueError, RuntimeError, PermissionError, OSError, sqlite3.Error) as error:
                    print('H5_DEFECT_RETEST',issue,type(error).__name__,flush=True)


def statuses(owner):
    if not DATABASE.exists():
        return []
    with closing(sqlite3.connect(DATABASE.as_uri() + '?mode=ro',uri=True,timeout=3)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='h5_defect_runs'").fetchone():
            return []
        rows = db.execute("""SELECT issue,story,release,state,batch FROM h5_defect_runs WHERE owner=?
                             ORDER BY updated DESC, rowid DESC LIMIT 100""",(owner,))
        latest = {}
        for issue,story,revision,state,batch in rows:
            latest.setdefault(issue,dict(issue_id=issue,story_id=story,revision=revision,status=state,batch_id=batch))
        return list(latest.values())
