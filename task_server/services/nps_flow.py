"""NPS QA receipts. Separate from scheduler, release gates and Feishu results."""
import hashlib
import json
import re
import sqlite3
import time

from . import nps_flow_evidence as evidence
from . import requirement_design as design
from . import requirement_environment, web_acceptance
from .ui_execution_contract import AccessDenied

STORY = '7227905793'
VERSION = '7185490258'
# The first QA matrix predates command leases. It can only be attached once to
# its original workbench command. Never let it silently reissue the 22 writes.
LEGACY = 'a5ee564ae055563cfa7d2a069b20cc3c8c7c33549083c2fe0e93d4fbf55345a3'
LEGACY_ROWS = '2a8b8da9ab16e3177702c54e7e378839d3a4838ff20db52bc6f5f4d06c0af87a'
LEGACY_ARCHIVE = '40d8b96dd4f865869196100dba32bf59e5c51a1f1ef582d2d62d1921c85a224f'
FIELDS = ('sample', 'client', 'scene', 'feature', 'score', 'tag', 'version', 'action')


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _allowed(test):
    if not test:
        raise ValueError('任务或回执状态不一致，请刷新联测后核对，勿重复提交问卷')


def _schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS nps_qa_flow(
        command_id TEXT PRIMARY KEY, owner TEXT NOT NULL, scope TEXT NOT NULL,
        batch TEXT UNIQUE, state TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS nps_qa_flow_events(
        command_id TEXT NOT NULL, revision INTEGER NOT NULL, updated INTEGER NOT NULL,
        action TEXT NOT NULL, outcome TEXT NOT NULL, PRIMARY KEY(command_id,revision))""")


def _source(db, owner, key):
    from .requirement_command_jobs import TERMINAL_DUE
    row = db.execute("""SELECT config_key,result FROM requirement_commands
        WHERE id=? AND owner=? AND story=? AND intent='run_tests' AND due=?""",
                     (key, owner, STORY, TERMINAL_DUE)).fetchone()
    if not row:
        raise design.Missing()
    doc = json.loads(row['result'])
    if requirement_environment.qa_blocker(doc):
        raise design.Missing()
    sel = doc.get('selection') or {}
    project, app = json.loads(row['config_key'])
    batches = [b for entry in doc.get('auto_targets', []) for b in entry.get('batches', [])]
    if not (project and app == 'com.kfb.model' and doc.get('status') == 'auto_smoke_submitted'
            and sel.get('auto_smoke_node') and str(sel.get('planning_version_id')) == VERSION
            and doc.get('auto_version') == '2.1.0' and str((doc.get('auto_cases') or {}).get('id')) == '3806'
            and batches and len(set(batches)) == len(batches)
            and all(re.fullmatch(r'uib_[a-f0-9]{32}', b) for b in batches)):
        raise design.Missing()
    plan = doc.get('test_plan') or {}
    mask = plan.get('account_mask', '')
    if plan and (str(plan.get('story')) != STORY or str(plan.get('version')) != VERSION
                 or sel.get('test_plan_revision') != _digest(plan)):
        raise design.Missing()
    if mask and not re.fullmatch(r'1[3-9][0-9]\*{4}[0-9]{4}', mask):
        raise design.Missing()
    return _digest([owner, key, project, app, sel, plan, sorted(batches)]), mask, batches


def _read(db, owner, key, scope, now):
    state = dict(revision=0, api='not_started', pc='pending')
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='nps_qa_flow'").fetchone():
        return state
    row = db.execute('SELECT * FROM nps_qa_flow WHERE command_id=?', (key,)).fetchone()
    if row:
        if row['owner'] != owner or row['scope'] != scope:
            raise design.Missing()
        state = json.loads(row['state'])
        # An interrupted writer may already have committed samples. A timeout
        # must never grant a second write lease. Read-only PC checks can resume.
        if state['api'] == 'running' and now >= state['api_until']:
            state['api'] = 'attention'
        if state['pc'] == 'running' and now >= state['pc_until']:
            state['pc'] = 'blocked'
            state.pop('pc_claim', None)
    return state


def _store(db, owner, key, scope, state, action, now):
    state['revision'] += 1
    state['updated'] = now
    batch = state.get('api_result', {}).get('batch')
    try:
        db.execute("""INSERT INTO nps_qa_flow(command_id,owner,scope,batch,state) VALUES(?,?,?,?,?)
            ON CONFLICT(command_id) DO UPDATE SET batch=excluded.batch,state=excluded.state""",
                   (key, owner, scope, batch, json.dumps(state, ensure_ascii=False)))
        audit = {k: state[k] for k in ('api', 'pc', 'api_result', 'pc_result', 'api_digest', 'pc_digest') if k in state}
        db.execute('INSERT INTO nps_qa_flow_events VALUES(?,?,?,?,?)',
                   (key, state['revision'], now, action, json.dumps(audit)))
    except sqlite3.IntegrityError:
        raise ValueError('该批次已关联，请重新读取原任务') from None


def _record_api(state, rows, expected=None):
    result = evidence.api_evidence(rows)
    if expected is not None:
        _allowed(result['batch'] == expected)
    else:
        _allowed(_digest(rows) == LEGACY_ROWS)
    state.update(api='recorded', api_result=result, api_digest=_digest(rows),
                 samples=[{k: r[k] for k in FIELDS} for r in rows[1:]])
    state.pop('api_claim', None)


def _history(state, data, batches):
    """One-time archive of pre-lease QA evidence, never an execution or a smoke override."""
    _allowed(_digest(data) == LEGACY_ARCHIVE and data['command'] == LEGACY
             and sorted(batches) == sorted(data['batches']))
    if state.get('archive') == LEGACY_ARCHIVE:
        return False
    _allowed(state['api'] in ('not_started', 'recorded') and state['pc'] == 'pending')
    if state['api'] == 'recorded':
        _allowed(state['api_digest'] == LEGACY_ROWS)
    _record_api(state, data['api'])
    runs = data['pc']
    reports = [evidence.pc_evidence(raw, state['api_result']['batch']) for raw in runs]
    _allowed(len(runs) == 2 and runs[0]['finished'] <= runs[1]['at']
             and reports[0] == reports[1] and reports[1]['status'] == 'passed')
    history = dict(data['history'], checks=[
        dict(started=r['at'], finished=r['finished'], result=result, digest=_digest(r),
             details=[dict(key=c['key'], status=c['status'], actual=c['actual'], expected=c['expected'])
                      for c in r['checks']]) for r, result in zip(runs, reports)])
    state.update(history=history, pc=reports[-1]['status'], pc_result=reports[-1],
                 pc_digest=_digest(runs[-1]), archive=LEGACY_ARCHIVE)
    return True


def _change(state, body, now, legacy, mask):
    action = body['action']
    _allowed(isinstance(action, str) and type(body['revision']) is int)
    claim = body.get('claim')
    if action not in ('queue', 'defer', 'resume', 'api_import'):
        _allowed(isinstance(claim, str) and re.fullmatch('[0-9a-f]{32}', claim))
    else:
        _allowed('claim' not in body)
    _allowed(('evidence' in body) == (action in ('api_finish', 'api_import', 'pc_finish')))
    api, pc = state['api'], state['pc']
    writing = action in ('api_stop', 'api_finish')
    # Deferring the dashboard while the local API run is in flight must not
    # invalidate the owner's receipt. The exclusive claim still has to match.
    if writing:
        _allowed(api in ('running', 'attention') and state.get('api_claim') == _digest(claim)
                 and state['api_revision'] <= body['revision'] <= state['revision'])
    else:
        _allowed(body['revision'] == state['revision'])
    if action == 'queue':
        _allowed(api == 'not_started' and not legacy and mask)
        state.update(api='queued')
    elif action == 'defer':
        _allowed(api != 'not_started' and pc not in ('running', 'passed', 'deferred'))
        state.update(pc='deferred')
    elif action == 'resume':
        _allowed(api == 'recorded' and pc not in ('running', 'queued'))
        state.update(pc='queued')
        state.pop('pc_detail', None)
    elif action == 'api_start':
        _allowed(api == 'queued' and not legacy and mask)
        state.update(api='running', api_claim=_digest(claim), api_until=now+3600,
                     api_revision=state['revision']+1)
    elif action == 'api_stop':
        _allowed(api == 'running')
        state.update(api='attention')
    elif action == 'api_import':
        _allowed(legacy and api == 'not_started')
        _record_api(state, body['evidence'])
    elif action == 'api_finish':
        _record_api(state, body['evidence'], 'QA-NPS-'+claim[:8])
    elif action == 'pc_start':
        _allowed(api == 'recorded' and pc in ('queued', 'pending', 'login_required', 'blocked', 'failed'))
        state.pop('pc_detail', None)
        state.update(pc='running', pc_claim=_digest(claim), pc_until=now+900, pc_since=now)
    elif action in ('pc_stop', 'pc_login', 'pc_finish'):
        _allowed(api == 'recorded' and pc == 'running' and state.get('pc_claim') == _digest(claim))
        if action == 'pc_finish':
            raw = body['evidence']
            report = evidence.pc_evidence(raw, state['api_result']['batch'])
            if report['status'] != 'blocked':
                _allowed((state['pc_since'] - 60)*1000 <= raw['at'] <= raw['finished'] <= (now+60)*1000)
            state.update(pc=report['status'], pc_result=report, pc_digest=_digest(raw))
            # Preserve the verified numeric comparisons, never page text, request
            # headers, or the operator's session. Old counts may cover page one only.
            checks = [{k: c[k] for k in ('key','status','actual','expected') if k in c}
                      for c in raw['checks']]
            keyword = next((c for c in checks if c['key'] == 'keyword_matches'), {})
            full = keyword.get('expected') == [len(state['samples'])]
            rendered = keyword['actual'][0] if full else None
            if not full and report['status'] == 'passed':
                # Pre-upgrade clients only checked page one. Retain their result as
                # partial and offer a read-only retry, never hold the lease open.
                state['pc'] = 'blocked'
                report.update(status='blocked', passed=report['passed'] - 1, blocked=report['blocked'] + 1)
                keyword['status'] = 'blocked'
            state['pc_detail'] = dict(checks=checks, rendered=rendered,
                                      mismatches=[s for s in raw.get('samplesChecked', []) if not s['matched']])
        else:
            state['pc'] = 'login_required' if action == 'pc_login' else 'blocked'
        state.pop('pc_claim', None)
    else:
        raise ValueError('不支持此操作')


def access(owner, username, key, body=None):
    if not isinstance(key, str) or not re.fullmatch(r'[a-f0-9]{64}', key):
        raise design.Missing()
    profile = design.identity.get_access_profile(username) or {}
    permissions = set(profile.get('permissions') or [])
    admin = profile.get('is_superuser')
    if not (profile.get('user_id') == owner and profile.get('status') == 'active'
            and not profile.get('must_change_password') and (admin or 'api.view' in permissions)):
        raise AccessDenied('api_view_required')
    edit = bool(admin or {'ui.execute', 'api.execute'} <= permissions)
    if body is not None and not edit:
        raise AccessDenied('execution_permission_required')
    with design._db() as db:
        if body is not None:
            _schema(db)
            db.execute('BEGIN IMMEDIATE')
        scope, mask, batches = _source(db, owner, key)
        now = int(time.time())
        state = _read(db, owner, key, scope, now)
        if body is not None:
            try:
                if body['action'] == 'history_import':
                    _allowed(key == LEGACY and 'claim' not in body and type(body['revision']) is int
                             and body['revision'] == state['revision'])
                    changed = _history(state, body['evidence'], batches)
                else:
                    _change(state, body, now, key == LEGACY, mask)
                    changed = True
            except (ValueError, KeyError, IndexError, TypeError, OverflowError, AttributeError):
                raise ValueError('联测状态或证据不一致，请刷新并核对原批次，勿重复提交问卷') from None
            if changed:
                _store(db, owner, key, scope, state, body['action'], now)
    public = {k: state[k] for k in ('revision','api','pc','api_result','pc_result',
                                    'samples','history','updated') if k in state}
    if state.get('pc_detail') and state['pc'] in ('passed', 'failed', 'blocked'):
        public['pc_detail'] = state['pc_detail']
    try:
        public['nps_browser'] = web_acceptance.nps_status()
    except (sqlite3.Error, OSError):
        public['nps_browser'] = {'online': False}
    return dict(public, can_edit=edit and bool(mask or key == LEGACY or 'api_result' in state),
                can_import=edit and key == LEGACY and state['api'] == 'not_started', account_mask=mask)


def decorate(owner, username, receipt):
    if str((receipt.get('auto_cases') or {}).get('id')) != '3806':
        return receipt
    try:
        return dict(receipt, nps_flow=access(owner, username, receipt.get('id')))
    except (design.Missing, AccessDenied, sqlite3.Error, OSError, ValueError, TypeError, AttributeError, KeyError):
        # A missing/unauthorized supplemental ledger must not hide the original smoke results.
        return receipt
