"""File requirement acceptance failures from bound Runner evidence into Feishu Project."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
import uuid

from . import feishu_project_client as project
from .operation_attribution import actor_context, actor_from_trusted_username
from .requirement_intake import requirement_for_batch
from .ui_execution_contract import AccessDenied, require_ui_actor
from .ui_execution_service import get_ui_batch
from .ui_execution_store import UiExecutionStore


_WORKER = None
_CONFIG = 'MIDSCENE_FEISHU_DEFECT_CONFIG'


def _connect():
    db = UiExecutionStore()._connect()
    db.executescript('''CREATE TABLE IF NOT EXISTS ui_defect_receipts (
        tracking_key TEXT PRIMARY KEY, title TEXT NOT NULL, description TEXT NOT NULL,
        status TEXT NOT NULL, issue_id INTEGER, detail TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS ui_defect_approvals (
        batch_id TEXT NOT NULL, attempt_id TEXT NOT NULL, tracking_key TEXT NOT NULL,
        project TEXT NOT NULL, kind TEXT NOT NULL, requirement_id TEXT NOT NULL,
        platform TEXT NOT NULL, case_id TEXT NOT NULL, revision TEXT NOT NULL, step_id TEXT NOT NULL,
        title TEXT NOT NULL, description TEXT NOT NULL, retest_status TEXT NOT NULL DEFAULT '',
        PRIMARY KEY(batch_id, attempt_id));
        CREATE INDEX IF NOT EXISTS approved_defect_tracking ON ui_defect_approvals(tracking_key);
        CREATE TABLE IF NOT EXISTS ui_defect_reviews (
        batch_id TEXT PRIMARY KEY, finished INTEGER NOT NULL, retry_after INTEGER NOT NULL, result TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS intake_finished_batches ON batches(created_ns)
        WHERE execution_settled=1 AND idempotency_key GLOB 'requirement-*';''')
    return db


def _config(app):
    path = os.getenv(_CONFIG)
    if not path:
        return None
    try:
        with Path(path).open('rb') as stream:
            blob = stream.read(1024 * 1024 + 1)
        if len(blob) > 1024 * 1024:
            raise ValueError()
        target = json.loads(blob)['apps'].get(app)
        if target is None:
            return None
        if not all(isinstance(target.get(k),str) and re.fullmatch(r'[A-Za-z0-9_-]{1,128}',target[k])
                   for k in ('project_key','work_item_type_key','evidence_field')):
            raise ValueError()
        if 'project_slug' in target and (not isinstance(target['project_slug'],str)
                or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',target['project_slug'])):
            raise ValueError()
        if 'template_id' in target and (type(target['template_id']) is not int or target['template_id'] < 1):
            raise ValueError()
        fields = target.get('field_value_pairs', [])
        if not isinstance(fields, list) or len(fields) > 50:
            raise ValueError()
        field_keys = {target['evidence_field']}
        for field in fields:
            if (not isinstance(field,dict) or set(field) != {'field_key','field_value'}
                    or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',field['field_key']) or field['field_key'] in field_keys):
                raise ValueError()
            field_keys.add(field['field_key'])
        if 'requirement_link_field' in target:
            link_field = target['requirement_link_field']
            if not isinstance(link_field,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',link_field) or link_field in field_keys:
                raise ValueError()
            field_keys.add(link_field)
        if 'developer_assignment' in target:
            routing = target['developer_assignment']
            required = {'requirement_type','developer_field','assignee_field'}
            if (not isinstance(routing,dict) or not required <= set(routing) <= required | {'developer_role','assignee_field_type'}
                    or routing.get('assignee_field_type','user') not in {'user','multi_user'}
                    or any(not isinstance(v,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',v) for v in routing.values())
                    or routing['assignee_field'] in field_keys):
                raise ValueError()
        rules = target['rules']
        if not isinstance(rules,list):
            raise ValueError()
        for rule in rules:
            if 'h5_module' in rule and (not isinstance(rule['h5_module'],str)
                    or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',rule['h5_module'])):
                raise ValueError()
            if not re.fullmatch(r'[0-9a-f]{64}',rule['case_revision']) or not re.fullmatch(r'step_[0-9a-f]{24}',rule['step_id']):
                raise ValueError()
            for field in ('case_id','diagnostic','title','expected'):
                value = rule[field]
                if not isinstance(value,str) or not value.strip() or len(value)>500 or len(value.splitlines())!=1:
                    raise ValueError()
        return target
    except (KeyError,AttributeError,TypeError,ValueError,OSError,RecursionError):
        raise ValueError('feishu_defect_config_invalid') from None


def _latest_attempts(batch):
    latest = {}
    ambiguous = set()
    for attempt in batch['case_attempts']:
        key = (attempt['case_id'],attempt['platform'],attempt['device_id'])
        if key not in latest or attempt['attempt_no'] > latest[key]['attempt_no']:
            latest[key] = attempt
            ambiguous.discard(key)
        elif attempt['attempt_no'] == latest[key]['attempt_no']:
            ambiguous.add(key)
    return [a for key, a in latest.items() if key not in ambiguous and a['status']=='failed']


def _failed_steps(attempt):
    if not (attempt.get('stop_confirmed') and attempt.get('job_id') and attempt.get('step_progress_known')):
        return []
    from .agent_service import _agent_text_has_concrete_environment_evidence
    logs = attempt.get('result') or {}
    if (logs.get('business_executed') is False or attempt.get('block_code')
            or _agent_text_has_concrete_environment_evidence((logs.get('stderr') or '') + '\n' + (logs.get('stdout') or ''))):
        return []
    steps = attempt['steps']
    if len({s['step_id'] for s in steps}) != len(steps):
        return []
    return [s['step_id'] for s in steps if s['status']=='failed']


def _rule(target, attempt):
    failed = _failed_steps(attempt)
    lines = set(((attempt.get('result') or {}).get('stderr') or '').splitlines())
    matches = [rule for rule in target['rules'] if rule['case_id']==attempt['case_id'] and
               rule['case_revision'] == attempt['case_revision'] and failed == [rule['step_id']] and rule['diagnostic'] in lines]
    return matches[0] if len(matches)==1 else None


def _assigned_developer(target, requirement, headers):
    routing = target['developer_assignment']
    project_key = target['project_key']
    item = requirement['requirement_id']
    if requirement['source'] != 'feishu-project:' + project_key or not re.fullmatch(r'[1-9][0-9]{0,18}',item):
        return None
    kind = routing['requirement_type']
    reply = project.project_post(f'/open_api/{project_key}/work_item/{kind}/query', {
        'work_item_ids':[int(item)], 'fields':[routing['developer_field']]}, headers=headers)
    rows = reply.get('data')
    if not isinstance(rows,list) or len(rows)!=1 or not isinstance(rows[0],dict):
        return None
    row = rows[0]
    if (row.get('project_key'),row.get('work_item_type_key'),str(row.get('id'))) != (project_key,kind,item):
        return None
    from .feishu_requirement_sync import _value
    fields = row.get('fields')
    value = _value(fields,routing['developer_field']) if isinstance(fields,list) else None
    if 'developer_role' in routing:
        if not isinstance(value,list):
            return None
        roles = [role for role in value if isinstance(role,dict) and role.get('role') == routing['developer_role']]
        if len(roles) != 1 or roles[0].get('exist') is False or not isinstance(roles[0].get('owners'),list):
            return None
        value = roles[0]['owners']
    if isinstance(value,list) and len(value)==1:
        value = value[0]
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',value):
        return None
    return {'field_key':routing['assignee_field'],
            'field_value':[value] if routing.get('assignee_field_type') == 'multi_user' else value}


def _find_issue(target, stored_title, headers):
    prefix = '/open_api/'+target['project_key']+'/work_item/'
    reply = project.project_post(prefix+'filter', {'work_item_name':stored_title, 'work_item_type_keys':[target['work_item_type_key']],
                                 'page_num':1,'page_size':2}, headers=headers)
    rows = reply.get('data')
    page = reply.get('pagination', {})
    if (isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], dict)
            and isinstance(page, dict) and page.get('total', 1) == 1
            and rows[0].get('project_key', target['project_key']) == target['project_key']
            and rows[0].get('name') == stored_title
            and rows[0].get('work_item_type_key') == target['work_item_type_key']):
        return rows[0].get('id')
    return None


def _deliver(db, target, key, title, description, requirement):
    db.execute('INSERT OR IGNORE INTO ui_defect_receipts(tracking_key,title,description,status) VALUES(?,?,?,?)',
               (key,title,description,'draft'))
    def receipt():
        return dict(db.execute('SELECT tracking_key,status,issue_id,detail FROM ui_defect_receipts WHERE tracking_key=?', (key,)).fetchone())
    prior = receipt()
    if prior['status']=='submitted':
        return prior
    def update(status, detail, issue_id=None):
        # A slower preflight must not reopen a delivery already claimed by another request.
        preflight = status in ('owner_unresolved', 'requirement_unresolved')
        db.execute("""UPDATE ui_defect_receipts SET status=?, detail=?, issue_id=?
                      WHERE tracking_key=? AND status!='submitted' AND (NOT ? OR status!='receipt_unknown')""",
                   (status, detail, issue_id, key, preflight))
        return receipt()
    missing = project.missing_credentials()
    if missing:
        if prior['status']=='receipt_unknown':
            return prior
        db.execute("UPDATE ui_defect_receipts SET status='configuration_required',detail=? WHERE tracking_key=? AND status NOT IN ('submitted','receipt_unknown')",
                   (','.join(missing),key))
        return receipt()
    try:
        headers = project.project_headers()
    except project.ProjectUnavailable as exc:
        return {**receipt(), 'detail':str(exc)}
    assigned = []
    if prior['status'] != 'receipt_unknown' and 'requirement_link_field' in target:
        item = requirement['requirement_id']
        if (requirement['source'] != 'feishu-project:' + target['project_key']
                or not re.fullmatch(r'[1-9][0-9]{0,18}',item) or int(item) >= 2**63):
            return update('requirement_unresolved','requirement_link_unavailable')
        assigned.append({'field_key':target['requirement_link_field'],'field_value':int(item)})
    if prior['status'] != 'receipt_unknown' and 'developer_assignment' in target:
        try:
            owner_field = _assigned_developer(target,requirement,headers)
        except (project.ProjectRejected, project.ProjectUnavailable):
            owner_field = None
        if owner_field is None:
            return update('owner_unresolved','requirement_developer_unavailable')
        assigned.append(owner_field)
    claimed = db.execute("UPDATE ui_defect_receipts SET status='receipt_unknown',detail='create_started' WHERE tracking_key=? AND status IN ('draft','configuration_required','rejected','owner_unresolved','requirement_unresolved')",(key,)).rowcount
    prefix = '/open_api/'+target['project_key']+'/work_item/'
    try:
        if claimed:
            stored = db.execute('SELECT title,description FROM ui_defect_receipts WHERE tracking_key=?',(key,)).fetchone()
            fields = [{'field_key':target['evidence_field'],'field_value':stored['description']}]
            body = {'name':stored['title'], 'work_item_type_key':target['work_item_type_key'],
                    'required_mode':1, 'field_value_pairs':fields + assigned + target.get('field_value_pairs', [])}
            if 'template_id' in target:
                body['template_id'] = target['template_id']
            item_id = project.project_post(prefix+'create', body, headers=headers).get('data')
        elif receipt()['status']=='receipt_unknown':
            # A previous process may have crashed after committing remotely. Query only.
            stored_title = db.execute('SELECT title FROM ui_defect_receipts WHERE tracking_key=?',(key,)).fetchone()[0]
            item_id = _find_issue(target, stored_title, headers)
        else:
            return receipt()
        if type(item_id) is int and 0 < item_id < 2**63:
            return update('submitted','',item_id)
        if claimed:
            return update('receipt_unknown','feishu_missing_issue_id')
        return receipt()
    except project.ProjectRejected as exc:
        return update('rejected',str(exc)) if claimed else receipt()
    except project.ProjectUnavailable as exc:
        if claimed:
            detail = str(exc)
            if not re.fullmatch(r'feishu_(?:http_[1-5]\d{2}(?:_business_-?\d{1,10})?|invalid_receipt|response_unavailable)',detail):
                detail = 'feishu_response_unavailable'
            return update('receipt_unknown',detail)
        return receipt()


def _investigate(actor, batch_id):
    from . import failure_analysis_tasks as investigations
    try:
        task = investigations.latest(actor, 'ui', batch_id)
        if not task:
            request = str(uuid.uuid5(uuid.NAMESPACE_URL, 'requirement-defect-review:' + batch_id))
            task = investigations.start(actor, {'source':'ui', 'run_id':batch_id, 'request_id':request})
        return {key: task[key] for key in ('id', 'status')}
    except investigations.Busy:
        return {'status':'busy'}


def _tracking_key(target, batch, requirement, attempt, step_id, signature):
    build = (batch.get('selection') or {}).get('expected_build') or {}
    scope = ('mobile-qa' if build.get('environment')=='qa' and
             re.fullmatch(r'om_[A-Za-z0-9]+',str(build.get('build_id',''))) else requirement['revision'])
    fingerprint = [batch['app_id'],requirement['source'],requirement['requirement_id'],scope,
                   target['project_key'],target['work_item_type_key'],attempt['platform'],attempt['case_id'],
                   attempt['case_revision'],step_id,signature]
    return hashlib.sha256(json.dumps(fingerprint,ensure_ascii=False).encode()).hexdigest()


def _assertion(batch, attempt):
    from .ui_attempt_progress import stable_step_ids
    import yaml

    failed = _failed_steps(attempt)
    if len(failed) != 1:
        return None
    snapshot = next((s for s in batch['snapshots'] if s['snapshot_id']==attempt['snapshot_id']), None)
    if not snapshot or (snapshot['case_id'],snapshot['case_revision']) != (attempt['case_id'],attempt['case_revision']):
        return None
    source = snapshot['source_yaml']
    steps = stable_step_ids(attempt['case_id'], attempt['case_revision'], source)
    if not steps:
        return None
    for ids, task in zip(steps, yaml.safe_load(source)['tasks']):
        for step_id, action in zip(ids, task.get('flow') or []):
            if step_id != failed[0] or not isinstance(action, dict):
                continue
            expected = action.get('aiAssert')
            if isinstance(expected,str) and expected.strip():
                name = (snapshot.get('metadata') or {}).get('task_name') or attempt['case_id']
                return dict(step_id=step_id, expected=expected.strip()[:500], case_name=name,
                            attempt_id=attempt['attempt_id'], platform=attempt['platform'])
    return None


def _issue_link(item, target):
    if item.get('issue_id') and target.get('project_slug'):
        return {**item, 'issue_url':('https://project.feishu.cn/' + target['project_slug'] + '/' +
                                   target['work_item_type_key'] + '/detail/' + str(item['issue_id']))}
    return item


def report_matches_attempt(batch, report, attempt):
    snapshot = report.get('snapshot') or {}
    build = (batch.get('selection') or {}).get('expected_build') or {}
    resolution = attempt.get('target_resolution') or {}
    if (build.get('platform', attempt.get('platform')) != attempt.get('platform')
            or resolution.get('target_package', build.get('package')) != build.get('package')
            or report.get('error') or batch.get('report_error')):
        return False
    if 'ui_batch_id' in report or 'report_status' in batch or 'report_revision' in batch:
        if (report.get('ui_batch_id') != batch['ui_batch_id'] or batch.get('report_status') != 'ready'
                or batch.get('report_revision') != report.get('report_revision')
                or any(snapshot.get(k) != batch.get(k) for k in
                       ('ui_batch_id', 'owner_user_id', 'app_id', 'selection', 'status'))):
            return False
    elif 'attempts' not in snapshot and 'status' not in batch:
        # Older attachment-only reports have no batch or attempt metadata.
        return True
    matches = [a for a in snapshot.get('attempts', []) if a.get('attempt_id') == attempt['attempt_id']]
    fields = ('case_id', 'case_revision', 'attempt_no', 'job_id', 'platform', 'runner_id', 'device_id',
              'status', 'started_ns', 'finished_ns', 'block_code', 'steps', 'result')
    return len(matches) == 1 and all(matches[0].get(k) == attempt.get(k) for k in fields)


def _review_context(actor, batch_id):
    from .ui_batch_report_service import get_ui_batch_report
    from .ui_batch_notification_service import _report_url

    batch = get_ui_batch(actor,batch_id)
    if not batch:
        raise FileNotFoundError('batch_not_found')
    profile = require_ui_actor(actor,permission='ui.view',app_id=batch['app_id'])
    if batch['owner_user_id'] != profile['user_id']:
        raise AccessDenied('requirement_batch_owner_required')
    requirement = requirement_for_batch(batch)
    build = (batch.get('selection') or {}).get('expected_build') or {}
    if (not requirement or not batch['execution_settled'] or batch.get('stop_pending')
            or build.get('environment') != 'qa'):
        return batch, {}, {}, None, {}, 'ineligible'
    target = _config(batch['app_id'])
    if (not target or not target.get('requirement_link_field') or not target.get('developer_assignment')
            or requirement['source'] != 'feishu-project:' + target['project_key']):
        return batch, requirement, {}, None, {}, 'configuration_required'
    if not _latest_attempts(batch):
        return batch, requirement, target, None, {}, 'no_failed_attempts'
    report = get_ui_batch_report(actor,batch_id)
    revision = report.get('report_revision')
    if report.get('status') != 'ready' or not re.fullmatch(r'[a-f0-9]{64}', str(revision or '')):
        return batch, requirement, target, None, {}, 'report_not_ready'
    try:
        _report_url(batch_id, revision)
    except ValueError:
        return batch, requirement, target, revision, {}, 'report_link_unconfigured'
    snapshot = report.get('snapshot') or {}
    evidence = {a.get('attempt_id') for a in snapshot.get('artifacts',[]) if a.get('kind') in {'png','jpg','html'}}
    candidates = {}
    for attempt in _latest_attempts(batch):
        attempt_id = attempt['attempt_id']
        if attempt_id not in evidence or not report_matches_attempt(batch, report, attempt):
            continue
        assertion = _assertion(batch,attempt)
        if assertion:
            candidates[attempt_id] = attempt, assertion
    return batch, requirement, target, revision, candidates, 'ready' if candidates else 'needs_evidence'


def _approval(db, batch_id, attempt_id):
    return db.execute('SELECT * FROM ui_defect_approvals WHERE batch_id=? AND attempt_id=?',
                      (batch_id,attempt_id)).fetchone()


def _approved_review(db,batch_id):
    rows = db.execute('''SELECT a.attempt_id, a.step_id, a.retest_status, a.tracking_key, r.issue_id,
        COALESCE(r.status,'draft') status, r.detail FROM ui_defect_approvals a
        LEFT JOIN ui_defect_receipts r ON r.tracking_key=a.tracking_key WHERE a.batch_id=?''',(batch_id,))
    return {r['attempt_id']:dict(r) for r in rows}


def report_defects(actor,batch_id):
    batch, _, target, revision, candidates, status = _review_context(actor,batch_id)
    review = batch_review(batch) or {}
    try:
        require_ui_actor(actor,permission='platform.notify',app_id=batch['app_id'])
        can_submit = bool(target)
    except AccessDenied:
        can_submit = False
    return dict(status=status,report_revision=revision, can_submit=can_submit,
                candidates=[data for _,data in candidates.values()],
                attempts=[_issue_link(item,target) for item in review.get('attempts',[])])


def confirm_report_defect(actor,batch_id,body):
    from .ui_batch_notification_service import _report_url

    if (not isinstance(body,dict) or set(body) != {'attempt_id','report_revision','actual','confirmed'}
            or body['confirmed'] is not True):
        raise ValueError('defect_confirmation_required')
    actual = body['actual']
    if (not isinstance(actual,str) or not 2 <= len(actual.strip()) <= 500 or not actual.strip().replace('\n',' ').isprintable()
            or re.search(r'(?i)bearer\s|(?:token|password|密码|密钥|cookie)\s*[:：=]',actual)):
        raise ValueError('defect_actual_invalid')
    batch, requirement, target, revision, candidates, status = _review_context(actor,batch_id)
    require_ui_actor(actor,permission='platform.notify',app_id=batch['app_id'])
    if revision != body['report_revision']:
        raise ValueError('defect_report_changed')
    attempt_id = body['attempt_id']
    if not isinstance(attempt_id,str) or attempt_id not in candidates:
        raise ValueError('defect_evidence_required')
    attempt, evidence = candidates[attempt_id]
    step = evidence['step_id']
    build = batch['selection']['expected_build']
    rule = _rule(target,attempt)
    signature = rule['diagnostic'] if rule else 'reviewed-business-assertion'
    key = _tracking_key(target,batch,requirement,attempt,step,signature)
    title = f"{evidence['case_name'][:85]} · 业务断言失败 [QA-{key[:20]}]"
    description = '\n'.join((
        f"需求 {requirement['requirement_id']}，应用 {batch['app_id']}，{attempt['platform']}",
        f"QA 构建 {build['build_id']}，{build['package']} {build['version_name']} ({build['version_code']})",
        f"用例 {attempt['case_id']}，版本 {attempt['case_revision']}，失败断言 {step}",
        f"预期 {evidence['expected']}", f"实际 {actual.strip()}", f"执行尝试 {attempt_id}",
        f"报告 {_report_url(batch_id, revision)}"))
    with closing(_connect()) as db:
        db.execute('''INSERT OR IGNORE INTO ui_defect_approvals(batch_id,attempt_id,tracking_key,project,kind,requirement_id,
                    platform,case_id,revision,step_id,title,description) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''',
                   (batch_id,attempt_id,key,target['project_key'],target['work_item_type_key'],
                    requirement['requirement_id'],attempt['platform'],attempt['case_id'],attempt['case_revision'],
                    step,title,description))
        approval = _approval(db,batch_id,attempt_id)
        db.execute('UPDATE ui_defect_reviews SET retry_after=0 WHERE batch_id=?',(batch_id,))
        receipt = _approved_delivery(db,target,requirement,approval,batch,attempt)
    return _issue_link({**receipt,'attempt_id':attempt_id,'step_id':step},target)


def _approved_delivery(db,target,requirement,approval,batch,attempt):
    if ((approval['project'], approval['kind'], approval['requirement_id']) != (
            target['project_key'], target['work_item_type_key'], requirement['requirement_id'])
            or approval['batch_id'] != batch['ui_batch_id']
            or any(approval[k] != attempt[k] for k in ('attempt_id', 'platform', 'case_id'))
            or approval['revision'] != attempt['case_revision'] or _failed_steps(attempt) != [approval['step_id']]):
        return {'status':'configuration_required'}
    receipt = _deliver(db,target,approval['tracking_key'],approval['title'],approval['description'],requirement)
    if receipt['status'] == 'submitted':
        bound = approval['retest_status']=='bound'
        if not bound:
            from .mobile_notice_retest import bind_report_issue
            try:
                bound = bind_report_issue(target,requirement,batch,attempt,receipt['issue_id'])
            except (ValueError,OSError,sqlite3.Error):
                bound = False
        receipt['retest_status'] = 'bound' if bound else 'build_receipt_pending'
        db.execute("UPDATE ui_defect_approvals SET retest_status=? WHERE batch_id=? AND attempt_id=? AND retest_status!='bound'",
                   (receipt['retest_status'],approval['batch_id'],approval['attempt_id']))
    return receipt


def reviewed_step(project_key, kind, issue, requirement_id, platform, case):
    if not case:
        return None
    path = UiExecutionStore().path
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=3)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='ui_defect_approvals'").fetchone():
            return None
        rows = db.execute('''SELECT DISTINCT a.requirement_id,a.platform,a.case_id,a.revision,a.step_id
            FROM ui_defect_approvals a JOIN ui_defect_receipts r USING(tracking_key)
            WHERE a.project=? AND a.kind=? AND r.issue_id=? AND r.status='submitted' ''',
            (project_key,kind,issue)).fetchall()
    if not rows:
        return None
    # False is a contradictory approval. Never substitute an automatic rule.
    if len(rows) != 1 or rows[0][:4] != (requirement_id, platform, *case):
        return False
    return rows[0][4] or False


def process_ui_batch(actor, batch_id):
    batch = get_ui_batch(actor,batch_id)
    if not batch or batch['owner_user_id']!=actor.get('user_id'):
        raise PermissionError('requirement_batch_owner_required')
    requirement = requirement_for_batch(batch)
    if not requirement or not batch['execution_settled']:
        return {'status':'ineligible','attempts':[]}
    attempts = _latest_attempts(batch)
    if not attempts:
        return {'status':'no_failed_attempts','attempts':[]}
    investigation = _investigate(actor, batch_id)
    target = _config(batch['app_id'])
    if not target or ((batch.get('selection') or {}).get('expected_build') and not target.get('developer_assignment')):
        return {'status':'configuration_required','detail':_CONFIG,'attempts':[], 'investigation':investigation}
    require_ui_actor(actor,permission='platform.notify',app_id=batch['app_id'])
    results = []
    with closing(_connect()) as db:
        for attempt in attempts:
            approval = _approval(db,batch_id,attempt['attempt_id'])
            if approval:
                receipt = _approved_delivery(db,target,requirement,approval,batch,attempt)
                results.append(_issue_link({'attempt_id':attempt['attempt_id'],'step_id':approval['step_id'],**receipt},target))
                continue
            rule = _rule(target,attempt)
            if not rule:
                results.append({'attempt_id':attempt['attempt_id'],'status':'needs_evidence'})
                continue
            key = _tracking_key(target,batch,requirement,attempt,rule['step_id'],rule['diagnostic'])
            title = f"{rule['title'][:100]} [QA-{key[:20]}]"
            description = '\n'.join((f"需求 {requirement['source']} / {requirement['requirement_id']} / {requirement['revision']}",
                f"平台 {attempt['platform']}，应用 {batch['app_id']}",f"用例 {attempt['case_id']}，版本 {attempt['case_revision']}",
                f"预期 {rule['expected']}",f"实际 {rule['diagnostic']}",f"失败步骤 {rule['step_id']}",
                f"运行 {batch_id}，尝试 {attempt['attempt_id']}，Runner 任务 {attempt['job_id']}",
                f"工作台 /task-manager.html?ui_batch={batch_id}"))
            build = (batch.get('selection') or {}).get('expected_build')
            if build:
                description += f"\nQA 构建 {build['build_id']}，{build['package']} {build['version_name']} ({build['version_code']})"
            receipt = _deliver(db,target,key,title,description,requirement)
            if receipt['status']=='submitted' and rule.get('h5_module'):
                from .h5_defect_retest import remember
                if requirement['source']=='feishu-project:'+target['project_key']:
                    remember(target,receipt['issue_id'],requirement['requirement_id'],rule['h5_module'],
                             batch,attempt,rule['step_id'])
            results.append({'attempt_id':attempt['attempt_id'], **receipt})
    states = {r['status'] for r in results}
    return {'status':next(iter(states)) if len(states)==1 else 'mixed','attempts':results, 'investigation':investigation}


def batch_review(batch):
    """Expose only the status of an intake batch already authorized by its caller."""
    with closing(_connect()) as db:
        row = db.execute('SELECT result FROM ui_defect_reviews WHERE batch_id=?',(batch['ui_batch_id'],)).fetchone()
        reviewed = _approved_review(db,batch['ui_batch_id'])
        if not reviewed:
            return json.loads(row[0]) if row else None
        result = json.loads(row[0]) if row else {}
        attempts = {a['attempt_id']:a for a in result.get('attempts',[])}
        attempts.update(reviewed)
        states = {attempt['status'] for attempt in attempts.values()}
        return {**result,'attempts':list(attempts.values()),'status':next(iter(states)) if len(states)==1 else 'mixed'}


def _next_batch(db):
    return db.execute('''SELECT b.ui_batch_id, b.owner_username, b.owner_user_id,
        (SELECT MAX(a.finished_ns) FROM case_attempts a WHERE a.ui_batch_id=b.ui_batch_id) AS last_finish
        FROM batches b LEFT JOIN ui_defect_reviews r ON r.batch_id=b.ui_batch_id
        WHERE b.execution_settled=1 AND b.idempotency_key GLOB 'requirement-*'
        AND (r.batch_id IS NULL OR r.finished!=last_finish OR r.retry_after<=?)
        ORDER BY COALESCE(r.retry_after,0),b.created_ns LIMIT 1''',(time.time_ns(),)).fetchone()


def _scan_one():
    with closing(_connect()) as db:
        row = _next_batch(db)
        if not row:
            return
        try:
            actor = actor_from_trusted_username(row['owner_username'])
            if actor.get('kind')!='user' or actor.get('user_id')!=row['owner_user_id']:
                raise PermissionError()
            with actor_context(actor):
                review = process_ui_batch(actor,row['ui_batch_id'])
        except PermissionError:
            review = {'status':'permission_required','attempts':[]}
        except ValueError:
            review = {'status':'configuration_required','detail':'feishu_defect_config_invalid','attempts':[]}
        states = {review['status'], *(a['status'] for a in review['attempts'])}
        analyzing = (review.get('investigation') or {}).get('status') in ('queued','running','busy')
        final = states <= {'submitted','no_failed_attempts','mixed'} and not analyzing and not any(
            a.get('retest_status')=='build_receipt_pending' for a in review['attempts'])
        # Recheck after restored credentials, corrected evidence rules, or a lost receipt.
        due = 2**63-1 if final else time.time_ns()+(60 if analyzing else 600)*10**9
        db.execute('INSERT OR REPLACE INTO ui_defect_reviews VALUES(?,?,?,?)',
                   (row['ui_batch_id'],row['last_finish'] or 0,due,json.dumps(review,ensure_ascii=False)))


def tick_defect_worker():
    global _WORKER
    if _WORKER and _WORKER.is_alive():
        return
    def run():
        try:
            _scan_one()
        except Exception:
            import logging
            logging.getLogger(__name__).error('Feishu Project defect scan unavailable')
    _WORKER = threading.Thread(target=run,name='feishu-project-defects',daemon=True)
    _WORKER.start()
