"""Personal noon design intake. Queue new designs for audited delivery without starting tests."""
import argparse
from collections import Counter
from contextlib import closing
import sqlite3
from functools import partial
import json
import os
from pathlib import Path
import time
import threading
import tempfile
import hashlib

from . import feishu_wiki_acceptance as docs
from . import my_test_versions as versions, requirement_command_jobs as jobs
from . import requirement_version_case_design as design
from . import workbench_design_materials as materials
from .feishu_requirement_sync import _config, _scoped_id
from .operation_attribution import actor_context, actor_from_trusted_username
from .ui_execution_contract import require_ui_actor


def previous(db, owner, project, app, story):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='requirement_commands'").fetchone():
        return None
    row = db.execute("""SELECT id, result FROM requirement_commands
        WHERE owner=? AND json_extract(config_key,'$[0]')=? AND story=? AND intent='design_cases'
        ORDER BY rowid DESC LIMIT 1""", (owner, project, story)).fetchone()
    if row:
        status = json.loads(row['result']).get('status')
        return 'attention' if status in {'design_failed', 'design_inputs_changed', 'command_blocked',
            'awaiting_materials', 'awaiting_design_confirmation', 'case_sync_target_missing',
            'prd_design_coverage_pending', 'case_review_blocked', 'case_review_owner_unverified',
            'draft_writeback_conflict', 'version_design_scope_changed', 'prd_only_design_ready',
            'agiletc_binding_ambiguous', 'case_review_node_unverified'} else 'existing'
    if db.execute("""SELECT 1 FROM sources s JOIN designs d ON d.owner=s.owner AND d.source=s.id
        WHERE s.owner=? AND json_extract(s.meta,'$.requirement_ref.source')=?
        AND CAST(json_extract(s.meta,'$.requirement_ref.requirement_id') AS TEXT)=?
        AND json_extract(s.meta,'$.requirement_ref.app_id')=? LIMIT 1""",
        (owner, 'feishu-project:' + project, story, app)).fetchone():
        return 'historical'


def assess(cfg, rules, headers, story, *, commit, assigned=False):
    owner, project, app = cfg['user_id'], cfg['project_key'], cfg['app_id']
    path = jobs.designs._root() / 'requirement-design.sqlite3'
    prior = None
    if path.exists():
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=8)) as db:
            db.row_factory = sqlite3.Row
            prior = previous(db, owner, project, app, story)
    if prior:
        return prior
    base = ['name', 'planning_version', 'current_nodes', 'business']
    item = jobs._story(cfg, story, base, headers)
    version = design.planning_version(item)
    if not version:
        return 'version'
    policy = design.version_case_policy(rules, app, story, version)
    keys = policy.get('case_link_fields') or []
    if policy.get('app_id', app) != app or policy.get('planning_version_id', version) != version:
        return 'version'
    if not keys:
        return 'scope'
    if (policy.get('agiletc') or {}).get('case_id'):
        return 'historical'
    figma = materials.design_field(cfg, policy)
    item = jobs._story(cfg, story, [*base, *keys, materials.document_field(cfg, policy),
                                     *([figma] if figma else [])], headers)
    node, active, issue = design._node_scope(item, headers['X-USER-KEY'])
    if issue or not active or node.get('actual_finish_time') or design._version_issue(item, version):
        return 'changed'
    route = policy.get('business_route')
    if route and not design._business_target(item, cfg, story, version, route, headers):
        return 'scope'
    links = design.design_case_links.values(item, keys)
    if any(links.values()):
        return 'historical'
    try:
        field = materials.document_field(cfg, policy)
        if sum(f.get('field_key') == field for f in item['fields']) != 1:
            return 'prd'
        link = materials._document_link(cfg, item, policy)
        digest = docs.document_digest(link) if assigned or os.getenv('MIDSCENE_DAILY_ASSIGNED_PRD') == '1' else None
        with docs.assigned_document(digest):
            doc = materials.document_material(cfg, item, policy)
        if not doc.clauses:
            return 'prd'
    except ValueError as exc:
        return {'prd_document_required':'prd', 'prd_document_scope_link_invalid':'prd_link',
                'prd_document_scope_host_mismatch':'prd_tenant', 'prd_document_size_limit':'prd_size',
                'prd_document_type_unsupported':'prd_type'}.get(str(exc), 'prd_access')
    try:
        selected = materials.discover_figma(cfg, item, doc.clauses, policy, accept_linked_group=True,
            include_prd_links='figma_link_sha256' in policy or bool(cfg.get('figma_files') and not cfg.get('figma_canvas_frame')))
        if not selected.links or selected.unavailable:
            if selected.candidates:
                return 'ambiguous'
            return {'figma_frame_out_of_scope':'figma_scope', 'figma_search_unavailable':'figma_access',
                    'figma_version_mismatch':'figma_version'}.get(getattr(selected, 'reason', ''), 'figma')
    except ValueError:
        return 'figma'
    if not commit:
        return 'ready'
    review = jobs._review_node(item)
    result = jobs.enqueue(owner, dict(status='prepare_cases', intent='design_cases', title=item['name'],
        project=project, app_id=app, requirement_id=story,
        selection=dict(planning_version_id=version, version_case_design=True)), daily_node=str(node['id']),
        daily_prd=digest, daily_review=review['id'] if review and not review.get('actual_finish_time') else None)
    return result['status']


def scan(cfg, policies, headers, *, commit=False, assigned=False, progress=None):
    key = cfg['project_key']
    post = partial(jobs.project.project_post, headers=headers)
    rows = versions._search(post, f'/open_api/{key}/work_item/story',
                            dict(param_key='updated_at', operator='>=', value=10**12),
                            fields=['name', 'current_nodes'])
    seen, results, incomplete = set(), [], False
    try:
        for row in rows:
            if not any(n.get('name') == design.DESIGN_NODE and headers['X-USER-KEY'] in (n.get('owners') or [])
                       for n in row.get('current_nodes') or []):
                continue
            try:
                story = _scoped_id(cfg, row, allow_missing=True)
            except ValueError:
                incomplete = True
                continue
            if story in seen:
                continue
            seen.add(story)
            if progress:
                progress(story)
            try:
                reason = assess(cfg, policies.get(key, {}), headers, story, commit=commit, assigned=assigned)
            except Exception as exc:
                # Keep the next story independent. Never include upstream payloads in the receipt.
                print('design_check', type(exc).__name__, flush=True)
                reason = 'unavailable'
            results.append(dict(story=story, title=str(row.get('name') or story)[:160], reason=reason))
    except Exception as exc:
        print('design_scan', type(exc).__name__, flush=True)
        return dict(items=results, incomplete=True)
    return dict(items=results, incomplete=incomplete)


def store(cfg, result):
    with jobs.designs._db() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS daily_design_checks(
            owner TEXT, project TEXT, app TEXT, checked INTEGER, receipt TEXT,
            PRIMARY KEY(owner, project, app))""")
        db.execute('INSERT OR REPLACE INTO daily_design_checks VALUES(?,?,?,?,?)',
                   (cfg['user_id'], cfg['project_key'], cfg['app_id'], int(time.time()), json.dumps(result)))


def notices(db, owner, projects):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='daily_design_checks'").fetchone():
        return []
    return [dict(json.loads(receipt), checked=checked) for project, app, checked, receipt in
            db.execute('SELECT project,app,checked,receipt FROM daily_design_checks WHERE owner=?', (owner,))
            if app in projects.get(project, ())]


def _settings():
    configs = json.loads(Path(os.environ['MIDSCENE_FEISHU_REQUIREMENT_CONFIG']).read_text())
    configs = configs if isinstance(configs, list) else [configs]
    policies = json.loads(Path(os.environ['MIDSCENE_REQUIREMENT_COMMAND_POLICY']).read_text())
    scopes = [c for c in configs if c.get('mode') == 'development_design' and c['work_item_type_key'] == 'story']
    if not scopes or len({c['project_key'] for c in scopes}) != len(scopes) or len({c['user_id'] for c in configs}) != 1:
        raise ValueError('daily_scope_unverified')
    return scopes, policies


def _execute(scopes, policies, *, commit=False, manual=False, progress=None):
    failed = False
    for cfg in scopes:
        _config(cfg)
        actor = actor_from_trusted_username(cfg['username'])
        if actor.get('kind') != 'user' or actor.get('user_id') != cfg['user_id'] or not jobs.designs.authorized(cfg['user_id'], cfg['username']):
            raise PermissionError('daily_identity_unverified')
        with actor_context(actor):
            require_ui_actor(actor, permission='ui.view', app_id=cfg['app_id'])
            try:
                headers = jobs.project.project_headers()
                if not headers.get('X-USER-KEY'):
                    raise PermissionError('missing_project_identity')
                result = scan(cfg, policies, headers, commit=commit, assigned=manual, progress=progress)
            except Exception as exc:
                print('design_scan', type(exc).__name__)
                result = dict(items=[], incomplete=True)
            if commit:
                store(cfg, result)
            counts = Counter(r['reason'] for r in result['items'])
            print(json.dumps(dict(enqueue=commit, incomplete=result['incomplete'], counts=counts)))
            failed |= result['incomplete'] or bool(counts['unavailable'])
    return int(failed)


def _path(owner):
    return jobs.designs._root() / ('.daily-design-' + hashlib.sha256(owner.encode()).hexdigest())


def _claim(path):
    # Both the system timer and the HTTP worker take this lock. A process exit
    # releases it even if the final receipt could not be saved.
    import fcntl
    stream = os.fdopen(os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), 'r+b')
    try:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        stream.close()
        return None
    return stream


def _save(path, state):
    with tempfile.NamedTemporaryFile('w', dir=path.parent, delete=False) as stream:
        json.dump(state, stream)
    os.replace(stream.name, path.with_suffix('.json'))


def _read(path):
    try:
        return json.loads(path.with_suffix('.json').read_text())
    except FileNotFoundError:
        return dict(status='idle')


def _work(lock, path, scopes, policies, manual):
    with lock:
        state = dict(status='running', manual=manual, started=int(time.time()), checked_count=0)
        def progress(story):
            state.update(story=story, checked_count=state['checked_count']+1)
            _save(path, state)
        _save(path, state)
        state_code = 'failed'
        try:
            failed = _execute(scopes, policies, commit=True, manual=manual, progress=progress)
            state_code = 'partial' if failed else 'completed'
            return failed
        finally:
            state.pop('story', None)
            _save(path, dict(state, status=state_code, finished=int(time.time())))


def manual_check(owner, username, *, start=False):
    from .ui_execution_contract import AccessDenied
    try:
        scopes, policies = _settings()
    except (KeyError, ValueError, OSError, TypeError):
        raise ValueError('当前未配置每日用例检查') from None
    if not jobs.designs.authorized(owner, username) or any(
            cfg['user_id'] != owner or cfg['username'] != username for cfg in scopes):
        raise AccessDenied('daily_design_scope')
    path = _path(owner)
    if start:
        lock = _claim(path)
        if lock is not None:
            try:
                _save(path, dict(status='running', manual=True, started=int(time.time()), checked_count=0))
                threading.Thread(target=_work, args=(lock, path, scopes, policies, True),
                                 name='manual-design-check', daemon=True).start()
            except Exception:
                lock.close()
                raise
        return dict(status='running', joined=lock is None)
    state = _read(path)
    if state['status'] == 'running':
        lock = _claim(path)
        if lock is None:
            return state
        with lock:
            state = _read(path)
            if state['status'] == 'running':
                state = dict(status='interrupted')
    projects = {cfg['project_key']: [cfg['app_id']] for cfg in scopes}
    db_path = path.parent / 'requirement-design.sqlite3'
    if db_path.exists():
        with closing(sqlite3.connect(db_path.as_uri()+'?mode=ro', uri=True, timeout=5)) as db:
            state['daily_design'] = notices(db, owner, projects)
    return state


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--enqueue', action='store_true')
    args = parser.parse_args()
    scopes, policies = _settings()
    if not args.enqueue:
        return _execute(scopes, policies)
    path = _path(scopes[0]['user_id'])
    lock = _claim(path)
    if lock is None:
        print('design_check_already_running')
        return 0
    return _work(lock, path, scopes, policies, False)


if __name__ == '__main__':
    raise SystemExit(main())
