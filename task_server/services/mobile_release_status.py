"""Close superseded release reviews from their original batches. Never submit a plan."""
from contextlib import closing
import hashlib
import json
import sqlite3
from typing import NamedTuple, Optional


class Change(NamedTuple):
    key: str
    owner: str
    scope: str
    previous: str
    smoke: str
    remaining: Optional[str]
    status: str


def _digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def _review(db, owner, key, raw):
    scope = json.loads(raw)
    revision = scope['revision']
    base, _, suffix = key.partition('/review/')
    identity = scope['identity']
    if (not revision or revision != suffix or _digest(_json(identity)) != revision
            or not identity['reviewed_scripts'] or not identity['parent_smoke']
            or scope['platform'] not in ('android', 'ios')
            or base not in (scope['message_id'], scope['message_id'] + '@' + scope['device'])):
        return
    frozen = dict(environment='qa', build_id=scope['message_id'], package=scope['package'],
                  version_name=scope['version'], version_code=scope['code'], device_id=scope['device'],
                  source_id=scope['source_id'], design_id=scope['design_id'])
    if any(identity.get(k) != v for k, v in frozen.items()):
        return
    if not db.execute('SELECT 1 FROM mobile_release_runs WHERE owner=? AND message_id=? AND smoke=?',
                      (owner, base, identity['parent_smoke'])).fetchone():
        return
    # Script revisions can change between polls. Only compare children of the same dispatch.
    group = (base, identity['parent_smoke'], scope['requirement_id'], scope['platform'],
             scope['runner'], scope['build'], _json(frozen))
    return group, scope


def _batch(ui, cfg, scope, phase):
    # Same immutable keys as feishu_build_plan.submit_design and requirement_intake._record/_submit_run.
    revision = _digest(scope['revision'] + '/' + phase)
    rid = _digest(_json([cfg['user_id'], 'feishu-project:' + cfg['project_key'],
                         scope['requirement_id'], revision, cfg['app_id']]))
    key = 'requirement-' + rid + '-' + scope['platform']
    return ui.execute('''SELECT ui_batch_id,app_id,selection_json,status,execution_settled,
                                needs_job_sync,created_ns FROM batches
                         WHERE owner_user_id=? AND idempotency_key=?''', (cfg['user_id'], key)).fetchone()


def _matches(row, cfg, scope, bid):
    if not row or not bid or row[0] != bid or row[1] != cfg['app_id']:
        return False
    selection = json.loads(row[2])
    build = {k: scope['identity'][k] for k in ('package','environment','build_id','version_name','version_code')}
    target = dict(device_id=scope['device'], runner_id=scope['runner'], platform=scope['platform'])
    return (selection['app_id'] == cfg['app_id'] and selection['expected_build'] == build
            and selection['targets'] == [target])


def _settled(row):
    return row[4] == 1 and row[5] == 0 and row[3] in ('passed','failed','cancelled','interrupted')


def plan(db, cfg, ui_path, active=()):
    """Only older, dispatched revisions qualify. Current reviews keep their normal smoke gate."""
    owner = cfg['user_id']
    if not db.execute("""SELECT 1 FROM mobile_release_runs WHERE owner=? AND instr(message_id,'/review/')>0
                         AND status IN ('running','smoke_running','queued') LIMIT 1""", (owner,)).fetchone():
        return []
    reviews = db.execute("""SELECT message_id,scope,status,smoke,remaining FROM mobile_release_runs
                            WHERE owner=? AND instr(message_id,'/review/')>0 AND smoke IS NOT NULL
                            ORDER BY rowid DESC""", (owner,)).fetchall()
    newer = {}
    changes = []
    with closing(sqlite3.connect(ui_path.as_uri()+'?mode=ro', uri=True, timeout=0.25)) as ui:
        ui.execute('BEGIN')
        for key, raw, previous, smoke, remaining in reviews:
            try:
                review = _review(db, owner, key, raw)
                if not review:
                    continue
                group, scope = review
                first = _batch(ui, cfg, scope, 'smoke')
                if not _matches(first, cfg, scope, smoke):
                    continue
                successor = newer.get(group)
                newer[group] = max(first[6], successor or 0)
                if (not successor or previous not in ('smoke_running','running','queued')
                        or smoke in active or remaining in active or not _settled(first)):
                    continue
                follow = _batch(ui, cfg, scope, 'remaining')
                if remaining:
                    if not _matches(follow, cfg, scope, remaining) or not _settled(follow):
                        continue
                    status = follow[3]
                elif follow is not None:
                    # A handoff exists but its pointer has not been saved. Never infer smoke-only.
                    continue
                else:
                    status = 'smoke_passed' if first[3] == 'passed' else first[3]
                if successor > max(first[6], (follow or first)[6]):
                    changes.append(Change(key, owner, raw, previous, smoke, remaining, status))
            except (KeyError, TypeError, ValueError, RecursionError):
                # An incomplete legacy record cannot attest a result for itself or another review.
                continue
    return changes


def apply(db, changes):
    """Caller controls the transaction. A simultaneous stage handoff wins."""
    updated = 0
    for change in changes:
        updated += db.execute('''UPDATE mobile_release_runs SET status=?
            WHERE message_id=? AND owner=? AND scope=? AND status=? AND smoke=? AND remaining IS ?''',
                              (change.status, *change[:-1])).rowcount
    return updated


def reconcile(db, cfg, active):
    from .ui_execution_store import default_db_path
    changes = plan(db, cfg, default_db_path(), active)
    if not changes:
        return 0
    with db:
        return apply(db, changes)
