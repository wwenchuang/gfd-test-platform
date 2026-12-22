"""Reconcile platform-filed defects against original Runner assertions and QA releases."""
import hashlib
import json
import re
import sqlite3

from . import feishu_project_client as project, mobile_notice_retest
from . import mobile_release_replay as releases, requirement_defect_retest as retest
from . import requirement_scripts, ui_execution_service as execution
from .operation_attribution import actor_context, actor_from_trusted_username
from .ui_execution_contract import require_ui_actor


TERMINAL = {'defect_closed', 'defect_reproduction_not_verified', 'defect_fix_install_unverified'}


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS mobile_defect_retests (
        owner TEXT, project TEXT, kind TEXT, issue INTEGER, message TEXT,
        status TEXT NOT NULL, batch TEXT,
        PRIMARY KEY(owner,project,kind,issue,message))""")


def build_context(scope):
    return dict(environment='qa', build_id=scope['message_id'], platform=scope['platform'],
                version_name=scope['version'], version_code=scope['code'], package=scope['package'])


def _fix(db, owner, story, platform, original_build, pinned):
    rows = db.execute("""SELECT scope,smoke,installation FROM mobile_release_runs WHERE owner=?
          AND json_extract(scope,'$.requirement_id')=? AND json_extract(scope,'$.platform')=?""",
                      (owner, story, platform))
    releases_by_build = {}
    for raw, smoke, install in rows:
        scope = json.loads(raw)
        if pinned and scope.get('message_id') != pinned:
            continue
        number = scope.get('build')
        if isinstance(number, str) and re.fullmatch(r'[1-9][0-9]{0,17}', number) and int(number) > original_build:
            releases_by_build.setdefault(int(number), []).append((scope, smoke, install))
    if not releases_by_build:
        return None
    latest = releases_by_build[max(releases_by_build)]
    # Equal sequence with competing targets or notices has no unique installation proof.
    return latest[0] if len(latest) == 1 else None


def _installed(batch, cfg, scope, receipt):
    if (not batch or not batch['execution_settled'] or batch['owner_user_id'] != cfg['user_id']
            or batch['app_id'] != cfg['app_id'] or not isinstance(receipt, dict)
            or receipt.get('verified') is not True or batch.get('stop_pending')
            or receipt.get('mode') != 'upgrade'):
        return False
    build = build_context(scope)
    expected = batch['selection'].get('expected_build') or {}
    return (expected.get('platform', scope['platform']) == scope['platform']
            and receipt.get('platform', scope['platform']) == scope['platform']
            and all(expected.get(k) == v for k, v in build.items() if k != 'platform')
            and all(receipt.get(k) == scope[k] for k in ('message_id', 'device', 'build', 'package', 'version', 'code'))
            and bool(receipt.get('job_id'))
            and any((a.get('job_id'), a.get('device_id'), a.get('platform'), a.get('runner_id', scope['runner'])) ==
                    (receipt['job_id'], scope['device'], scope['platform'], scope['runner'])
                    for a in batch['case_attempts']))


def _retest_install(batch, cfg, scope, case):
    # A retest dispatch is one case on one target. An earlier job's installation
    # cannot identify the build used by a later successful attempt.
    attempts = batch.get('case_attempts') or []
    if not attempts or any((a.get('case_id', case[0]), a.get('case_revision', case[1])) != case
                           or type(a.get('attempt_no', 1)) is not int for a in attempts):
        return False
    latest = max(attempts, key=lambda a: a.get('attempt_no', 1))
    stdout = (latest.get('result') or {}).get('stdout') or ''
    lines = [line for line in stdout.splitlines() if line.startswith('WORKBENCH_OVERLAY ')]
    if len(lines) != 1:
        return False
    receipt = json.loads(lines[0].split(' ', 1)[1])
    return _installed(dict(batch, case_attempts=[latest]), cfg, scope, receipt)


def _dispatch(actor, cfg, scope, binding, key):
    from .feishu_build_plan import freeze_script_plan

    _, platform, case_id, revision, _, source_id = binding
    source = execution.get_ui_batch(actor, source_id)
    if not source or (source['owner_user_id'], source['app_id']) != (cfg['user_id'], cfg['app_id']):
        raise ValueError('defect_original_batch_unavailable')
    snapshots = [s for s in source['snapshots'] if (s['case_id'], s['case_revision']) == (case_id, revision)]
    if len(snapshots) != 1:
        raise ValueError('defect_original_snapshot_unavailable')
    snapshot, = snapshots
    metadata = snapshot['metadata']
    if metadata.get('app_package') != cfg['app_id']:
        raise ValueError('defect_original_app_mismatch')
    # Perform a fresh overlay in this very attempt. Equal installed version codes
    # cannot distinguish two different QA distributions.
    plan_id = hashlib.sha256(key.encode()).hexdigest()
    asset = dict(metadata, case_id=case_id, revision=revision, platform=platform, yaml_content=snapshot['source_yaml'],
                 generated_plan=plan_id, release_scope=scope['revision'],
                 source_id=scope['source_id'], design_case='overlay-smoke')
    target = dict(platform=platform, runner_id=scope['runner'], device_id=scope['device'])
    build = build_context(scope)
    build.pop('platform')
    request = dict(app_id=cfg['app_id'], cases=[dict(case_id=case_id, revision=revision)],
                   targets=[target], expected_build=build, release_report={'enabled': True},
                   test_data_refs=source['selection'].get('test_data_refs', []))
    frozen = freeze_script_plan(cfg['user_id'],cfg['app_id'],plan_id,
                                lambda db: dict(smoke=request,assets={case_id:asset},build=build))
    token = requirement_scripts.active_assets.set(frozen['assets'])
    try:
        return execution.create_ui_batch(actor, request, key)['ui_batch_id']
    finally:
        requirement_scripts.active_assets.reset(token)


def _save(db, key, status, batch=None):
    with db:
        db.execute("""INSERT INTO mobile_defect_retests VALUES (?,?,?,?,?,?,?)
                      ON CONFLICT(owner,project,kind,issue,message) DO UPDATE SET
                      status=excluded.status, batch=COALESCE(mobile_defect_retests.batch,excluded.batch)""",
                   (*key, status, batch))


def _advance(db, actor, cfg, target, policy, binding, issue, fix, headers):
    scope, smoke, install = fix
    story = binding[0]
    key = (cfg['user_id'], cfg['project_key'], target['work_item_type_key'], issue, scope['message_id'])
    row = db.execute("""SELECT status,batch FROM mobile_defect_retests
                        WHERE (owner,project,kind,issue,message)=(?,?,?,?,?)""", key).fetchone()
    if row and row[0] in TERMINAL:
        return
    bid = row[1] if row else None
    from . import requirement_joint_guard as guard
    if guard.release_held(cfg, story, scope, issue=issue):
        # Never cancel an in-flight retest or lose its original batch id.
        return _save(db, key, 'joint_api_blocked', bid)
    review = retest.close_rule(policy)
    if not review:
        return _save(db, key, 'defect_close_mapping_required')

    record = project_record(cfg, target, issue, headers, story)
    if record['state'] == review['closed_state']:
        return _save(db, key, 'defect_closed')
    if record['state'] != review['from_state']:
        return _save(db, key, 'defect_waiting_for_resolution')
    if policy['defect_retest_source'] != 'app' or re.search(r'H5|网页', record['name'], re.I):
        return _save(db, key, 'awaiting_h5_release')

    case = binding[2:4]
    if not retest.original_assertion(cfg,target,story,scope['platform'],issue,case):
        return _save(db, key, 'defect_retest_binding_missing')
    idem = 'defect-retest-' + hashlib.sha256(json.dumps(key).encode()).hexdigest()
    if not bid:
        build_batch = execution.get_ui_batch(actor, smoke) if smoke else None
        if ((build_batch or {}).get('ui_batch_id', smoke) != smoke
                or not _installed(build_batch, cfg, scope, json.loads(install) if install else None)):
            return _save(db, key, 'awaiting_fix_installation')
        if guard.release_held(cfg, story, scope, issue=issue):
            return _save(db, key, 'joint_api_blocked')
        bid = _dispatch(actor, cfg, scope, binding, idem)
        return _save(db, key, 'defect_retest_running', bid)

    batch = execution.get_ui_batch(actor, bid)
    if not batch or not batch['execution_settled']:
        return _save(db, key, 'defect_retest_running')
    current = _fix(db, cfg['user_id'], story, binding[1], binding[4], None)
    if (not current or current[0] != scope or batch.get('ui_batch_id') != bid
            or batch.get('idempotency_key', idem) != idem or not _retest_install(batch, cfg, scope, case)):
        return _save(db, key, 'defect_fix_install_unverified')
    if guard.release_held(cfg, story, scope, issue=issue):
        return _save(db, key, 'joint_api_blocked', bid)
    outcome = retest.close_verified(actor, cfg, {'id': story}, policy, build_context(scope),
                                    int(scope['build']), issue, [batch], headers)
    _save(db, key, outcome['status'])


def project_record(cfg, target, issue, headers, story):
    row = retest.read_issue(cfg, target, issue, headers, fields=('work_item_status', 'name'), story_id=story)
    name = row.get('name')
    if not isinstance(name, str) or not name.strip():
        raise ValueError('defect_title_unverified')
    return {'state': (row.get('work_item_status') or {}).get('state_key'), 'name': name}


def reconcile(db, actor, cfg, target, policies, headers):
    require_ui_actor(actor, permission='platform.notify', app_id=cfg['app_id'])
    mobile_notice_retest.schema(db)
    releases.schema(db)
    schema(db)
    rows = db.execute("""SELECT i.issue,i.item,i.platform,i.case_id,i.revision,i.original_build,s.batch
        FROM mobile_release_issues i LEFT JOIN mobile_issue_sources s
        USING(owner,project,kind,issue,platform,case_id,revision)
        WHERE (i.owner,i.project,i.kind)=(?,?,?) ORDER BY i.issue""",
                      (cfg['user_id'], cfg['project_key'], target['work_item_type_key'])).fetchall()
    bindings = {}
    for issue, *binding in rows:
        bindings.setdefault(issue, []).append(tuple(binding))
    for issue, choices in bindings.items():
        if len(choices) != 1:
            continue
        binding, = choices
        story, platform, _, _, original_build, source = binding
        policy = policies.get(story) or {}
        if not source or policy.get('defect_retest_source') not in {'app', 'h5'}:
            continue
        scope_key = (cfg['user_id'], cfg['project_key'], target['work_item_type_key'], issue)
        active = [mid for mid, status in db.execute(
            'SELECT message,status FROM mobile_defect_retests WHERE (owner,project,kind,issue)=(?,?,?,?) AND batch IS NOT NULL',
            scope_key) if status not in TERMINAL]
        if len(active) > 1:
            continue
        fix = _fix(db, cfg['user_id'], story, platform, original_build, next(iter(active), None))
        if fix:
            try:
                _advance(db, actor, cfg, target, policy, binding, issue, fix, headers)
            except (RuntimeError, ValueError, PermissionError, OSError, sqlite3.Error) as error:
                reason = str(error)
                safe = reason if re.fullmatch(r'[a-z][a-z0-9_]{0,99}', reason) else type(error).__name__
                print('DEFECT_RETEST', issue, 'retry_pending', safe, flush=True)


def tick(db, cfg, policies):
    from . import feishu_project_defects

    stories = policies.get(cfg['project_key'], {})
    if cfg.get('app_id') != 'com.kfb.model' or not any(
            p.get('defect_retest_source') in {'app', 'h5'} for p in stories.values()):
        return
    target = feishu_project_defects._config(cfg['app_id'])
    if not target or target['project_key'] != cfg['project_key']:
        raise ValueError('defect_scope_unverified')
    actor = actor_from_trusted_username(cfg['username'])
    if actor.get('user_id') != cfg['user_id'] or actor.get('kind') != 'user':
        raise PermissionError('release_owner_unavailable')
    with actor_context(actor):
        reconcile(db, actor, cfg, target, stories, project.project_headers())
