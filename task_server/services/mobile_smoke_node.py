"""Write an opted-in release's verified mobile smoke result back to its Feishu node."""
import json
import re
from datetime import datetime, timedelta, timezone

from . import feishu_project_client as client

BEIJING = timezone(timedelta(hours=8))


def date_ms(ns):
    day = datetime.fromtimestamp(ns // 10**9, BEIJING).replace(hour=0, minute=0, second=0)
    return int(day.timestamp()) * 1000


def estimate(count):
    if count < 1:
        raise ValueError('missing_acceptance_clauses')
    if count <= 3:
        return 0.3
    return 0.4 if count <= 5 else 0.5


def passed_window(batch, owner, platform, message, device):
    if not batch or not batch['execution_settled'] or batch['owner_user_id'] != owner:
        return None
    build = batch['selection'].get('expected_build') or {}
    attempts = batch['case_attempts']
    if (build.get('build_id') != message or build.get('environment') != 'qa' or not attempts
            or not all(a['platform'] == platform and a['device_id'] == device and
                       a['status'] == 'passed' and a['job_id'] for a in attempts)):
        return None
    start, end = batch.get('started_ns'), batch.get('finished_ns')
    if start and end and 0 < start <= end:
        return start, end
    return None


def _schedule_matches(stored, submitted):
    if any(stored.get(field) != submitted.get(field) for field in ('owners', 'estimate_start_date', 'points')):
        return False
    expected_end = submitted.get('estimate_end_date')
    actual_end = stored.get('estimate_end_date')
    if actual_end == expected_end:
        return True
    # Feishu may persist an end date at the last millisecond of the selected day.
    return (type(expected_end) is int and date_ms(expected_end * 10**6) == expected_end
            and actual_end == expected_end + 86_400_000 - 1)


def apply_node(policy, dates, points, read, write):
    def inspect():
        story = read()
        if str(story['id']) != policy['story_id']:
            raise ValueError('smoke_story_mismatch')
        node, = [n for n in story['workflow_infos']['workflow_nodes']
                 if n['id'] == policy['node_id'] and n['name'] == policy.get('node_name', '测试冒烟')]
        active = any(n['id'] == node['id'] for n in story['current_nodes'])
        return node, active

    node, active = inspect()
    if not active:
        return 'completed' if node.get('actual_finish_time') else 'node_inactive'
    schedules = node.get('schedules') or []
    if len(schedules) != 1:
        return 'schedule_owner_ambiguous'
    old, = schedules
    updated = dict(old)
    for field, value in zip(('estimate_start_date','estimate_end_date','points'), (*dates, points)):
        if not updated.get(field) and value:
            updated[field] = value
    if not updated.get('estimate_start_date') or not updated.get('estimate_end_date'):
        return 'schedule_incomplete'
    if updated['estimate_start_date'] > updated['estimate_end_date']:
        return 'schedule_date_conflict'
    if updated != old:
        write('schedule', {'schedules':[updated]})
        node, active = inspect()
        if not active:
            return 'completed' if node.get('actual_finish_time') else 'node_inactive'
        stored = node.get('schedules') or []
        if len(stored) != 1 or not _schedule_matches(stored[0], updated):
            return 'schedule_unverified'
    if not updated.get('points'):
        return 'waiting_for_estimate'
    write('confirm', {'action':'confirm'})
    node, active = inspect()
    return 'completed' if not active and node.get('actual_finish_time') else 'confirmation_pending'


def reconcile(db, cfg, rule):
    from . import requirement_joint_guard as guard
    from .operation_attribution import actor_context, actor_from_trusted_username
    from .requirement_design import completed_design
    from .ui_execution_service import get_ui_batch

    policy = dict(story_id=str(rule['story_id']), node_id=rule['smoke_node_id'])
    project = cfg['project_key']
    if (not re.fullmatch(r'[A-Za-z0-9_-]+',project) or not policy['story_id'].isdigit()
            or not re.fullmatch(r'[A-Za-z0-9_-]+',policy['node_id'])):
        raise ValueError('invalid_smoke_node_binding')
    builds = rule['builds']
    if not builds or set(builds) - {'ios','android'}:
        raise ValueError('invalid_smoke_platforms')
    actor = actor_from_trusted_username(cfg['username'])
    if actor['kind'] != 'user' or actor['user_id'] != cfg['user_id']:
        raise ValueError('smoke_owner_mismatch')
    windows, sources, batches, scopes = [], set(), {}, []
    with actor_context(actor):
        for platform, target in builds.items():
            row = db.execute("""SELECT scope,smoke FROM mobile_release_runs WHERE owner=?
                AND json_extract(scope,'$.requirement_id')=? AND json_extract(scope,'$.platform')=?
                AND json_extract(scope,'$.version')=? AND json_extract(scope,'$.build')=?
                AND json_extract(scope,'$.device')=?
                ORDER BY rowid DESC LIMIT 1""",(cfg['user_id'],policy['story_id'],platform,
                                                target['version'],str(target['build']),target['device'])).fetchone()
            if not row or not row[1]:
                return 'waiting_for_smoke'
            scope = json.loads(row[0])
            scopes.append(scope)
            if guard.release_held(cfg, policy['story_id'], scope):
                return 'joint_api_blocked'
            batch = get_ui_batch(actor,row[1])
            period = passed_window(batch, cfg['user_id'],platform,scope['message_id'],scope['device'])
            if not period:
                return 'waiting_for_smoke'
            windows.append(period)
            sources.add(scope['source_id'])
            batches[platform] = row[1]
        if len(sources) != 1:
            return 'source_revision_mismatch'
        source, _ = completed_design(cfg['user_id'],scope['source_id'],scope['design_id'])
        if str(source['requirement_ref']['requirement_id']) != policy['story_id']:
            raise ValueError('smoke_source_mismatch')
        count = len({c['id'] for c in source['clauses']})
    dates = (date_ms(min(x[0] for x in windows)), date_ms(max(x[1] for x in windows)))
    key = json.dumps([project, policy, batches], sort_keys=True)
    db.execute('CREATE TABLE IF NOT EXISTS mobile_smoke_node_receipts (id TEXT PRIMARY KEY,status TEXT,evidence TEXT)')
    cached = db.execute('SELECT status FROM mobile_smoke_node_receipts WHERE id=?',(key,)).fetchone()
    if cached and cached[0] == 'completed':
        return 'completed'
    headers = client.project_headers()
    base = '/open_api/'+project
    path = base+'/workflow/story/'+policy['story_id']+'/node/'+policy['node_id']
    def read():
        rows = client.project_post(base+'/work_item/story/query',
                {'work_item_ids':[int(policy['story_id'])],'expand':{'need_workflow':True}},headers=headers)['data']
        item, = rows
        return item
    class JointPending(Exception):
        pass

    def write(operation, body):
        # A workbench worker may have reserved the package during the remote read.
        if any(guard.release_held(cfg, policy['story_id'], value) for value in scopes):
            raise JointPending()
        if operation == 'confirm':
            client.project_post(path+'/operate',body,headers=headers)
        else:
            client.project_put_node(path,body,headers=headers)
    points = estimate(count)
    try:
        status = apply_node(policy,dates,points,read,write)
    except JointPending:
        return 'joint_api_blocked'
    with db:
        db.execute('INSERT OR REPLACE INTO mobile_smoke_node_receipts VALUES(?,?,?)',
                   (key,status,json.dumps(dict(dates=dates,clause_count=count,default_points=points,
                                              smoke_batches=batches))))
    return status
