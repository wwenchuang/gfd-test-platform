"""Close an explicitly requested QA defect only after its original assertion passes."""
from contextlib import closing
import re
import sqlite3

from . import feishu_project_client as project
from .ui_execution_contract import require_ui_actor
from .ui_business_outcome import is_preflight_blocked


def original_case(cfg, target, story, platform, issue, sequence):
    from .mobile_build_groups import DATABASE
    if type(sequence) is not int or not DATABASE.exists():
        return None
    with closing(sqlite3.connect(DATABASE.as_uri() + '?mode=ro', uri=True, timeout=3)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='mobile_release_issues'").fetchone():
            return None
        rows = db.execute('''SELECT item,platform,case_id,revision,original_build FROM mobile_release_issues
                             WHERE owner=? AND project=? AND kind=? AND issue=?''',
                          (cfg['user_id'], cfg['project_key'], target['work_item_type_key'], issue)).fetchall()
    if len(rows) != 1:
        return None
    item, os, case_id, revision, original = rows[0]
    if (item, os) == (story, platform) and type(original) is int and 0 < original < sequence:
        return case_id, revision


def passing_attempt(batch, cfg, build, case, step):
    if (not batch or not batch.get('execution_settled') or batch.get('stop_pending')
            or batch.get('owner_user_id') != cfg['user_id'] or batch.get('app_id') != cfg['app_id']):
        return None
    expected = (batch.get('selection') or {}).get('expected_build') or {}
    if (expected.get('platform', build['platform']) != build['platform']
            or any(not build.get(k) or expected.get(k) != build[k] for k in
                   ('environment', 'build_id', 'version_name', 'version_code', 'package'))):
        return None
    matches = [a for a in batch['case_attempts'] if a.get('case_id') == case[0]]
    if (not matches or len({a.get('device_id') for a in matches}) != 1
            or any(a.get('case_revision') != case[1] or a.get('platform') != build['platform']
                   or type(a.get('attempt_no')) is not int or a['attempt_no'] <= 0 for a in matches)
            or any(len({a.get(k) for a in matches}) != len(matches)
                   for k in ('attempt_id', 'attempt_no', 'job_id'))):
        return None
    attempt = max(matches, key=lambda a: a['attempt_no'])
    resolution = attempt.get('target_resolution') or {}
    start, end = attempt.get('started_ns'), attempt.get('finished_ns')
    if (attempt.get('status') == 'passed' and not is_preflight_blocked(attempt)
            and not attempt.get('block_code') and attempt.get('device_id') and attempt.get('attempt_id')
            and resolution.get('target_package', build['package']) == build['package']
            and attempt.get('stop_confirmed') and attempt.get('job_id') and attempt.get('step_progress_known')
            and type(start) is int and type(end) is int and 0 < start < end
            and [s.get('status') for s in attempt.get('steps', ()) if s.get('step_id') == step] == ['passed']):
        return attempt


def read_issue(cfg, target, issue, headers, *, fields, story_id=None):
    link = target.get('requirement_link_field') if story_id is not None else None
    if link and link not in fields:
        fields = [*fields, link]
    key, kind = cfg['project_key'], target['work_item_type_key']
    rows = project.project_post(f'/open_api/{key}/work_item/{kind}/query',
                                {'work_item_ids': [issue], 'fields': list(fields)}, headers=headers)['data']
    if (not isinstance(rows, list) or len(rows) != 1
            or not isinstance(rows[0], dict)
            or (rows[0].get('id'), rows[0].get('project_key'), rows[0].get('work_item_type_key')) != (issue, key, kind)):
        raise ValueError('defect_identity_unverified')
    if link:
        from .feishu_requirement_sync import _value
        values = rows[0].get('fields')
        linked = _value(values, link) if isinstance(values, list) else None
        if type(linked) not in (str, int) or str(linked) != str(story_id):
            raise ValueError('defect_identity_unverified')
    return rows[0]


def _state(cfg, target, issue, headers, story_id):
    row = read_issue(cfg, target, issue, headers, fields=('work_item_status',), story_id=story_id)
    return (row.get('work_item_status') or {}).get('state_key')


def close_rule(policy):
    review = policy.get('defect_close')
    if (isinstance(review, dict)
            and all(isinstance(review.get(k), str) and re.fullmatch(r'[A-Za-z0-9_-]{1,80}', review[k])
                    for k in ('from_state', 'closed_state')) and review['from_state'] != review['closed_state']
            and type(review.get('transition_id')) is int and review['transition_id'] > 0):
        return review
    return None


def _keep_evidence(cfg, target, issue, batch_id, content):
    from . import mobile_notice_retest
    from .mobile_build_groups import DATABASE
    with closing(sqlite3.connect(DATABASE.as_uri() + '?mode=rw', uri=True, timeout=3)) as db:
        mobile_notice_retest.schema(db)
        key = (cfg['project_key'], issue, batch_id)
        query = 'SELECT text,receipt FROM mobile_retest_comments WHERE project=? AND issue=? AND batch=?'
        prior = db.execute(query, key).fetchone()
        if prior and prior[0] != content:
            return None
        receipt = mobile_notice_retest.write_once(db, cfg['project_key'], target['work_item_type_key'],
                                                 issue, batch_id, content)
        if type(receipt) is int and receipt > 0 and db.execute(query, key).fetchone() == (content, receipt):
            return receipt


def original_assertion(cfg, target, story, platform, issue, case):
    if not case:
        return None
    from .feishu_project_defects import reviewed_step
    approved = reviewed_step(cfg['project_key'],target['work_item_type_key'],issue,str(story),platform,case)
    if approved is False:
        return None
    if approved:
        return approved
    rules = {r['step_id'] for r in target['rules'] if (r['case_id'], r['case_revision']) == case}
    return next(iter(rules)) if len(rules)==1 else None


def close_verified(actor, cfg, story, policy, build, sequence, issue, batches, headers):
    from . import feishu_project_defects

    result = {'issue_id': issue}
    target = feishu_project_defects._config(cfg['app_id'])
    if not target or target['project_key'] != cfg['project_key'] or build.get('environment') != 'qa':
        return dict(result, status='defect_scope_unverified')
    require_ui_actor(actor, permission='platform.notify', app_id=cfg['app_id'])
    case = original_case(cfg, target, str(story['id']), build['platform'], issue, sequence)
    step = original_assertion(cfg,target,story['id'],build['platform'],issue,case)
    if not step:
        return dict(result, status='defect_retest_binding_missing')
    candidates = [b for b in batches if b and any(a.get('case_id') == case[0] for a in b.get('case_attempts', []))]
    attempt = passing_attempt(candidates[0], cfg, build, case, step) if len(candidates) == 1 else None
    if not attempt:
        return dict(result, status='defect_reproduction_not_verified')
    batch = candidates[0]
    label = f"{build['platform']} {build['version_name']} Build {sequence}"
    return finish(actor,cfg,target,story['id'],policy,issue,batch['ui_batch_id'],attempt,step,label,headers,batch=batch)


def finish(actor, cfg, target, story_id, policy, issue, batch_id, attempt, step, label, headers, *, batch=None):
    from . import ui_batch_report_service, feishu_project_defects

    result = {'issue_id': issue}
    report = ui_batch_report_service.get_ui_batch_report(actor, batch_id)
    snapshot = report.get('snapshot') or {}
    if (report.get('status') != 'ready' or not re.fullmatch(r'[a-f0-9]{64}', str(report.get('report_revision', '')))
            or (batch and not feishu_project_defects.report_matches_attempt(batch, report, attempt))
            or not any(a.get('attempt_id') == attempt['attempt_id'] and a.get('kind') in {'png', 'jpg', 'html'}
                       for a in snapshot.get('artifacts', []))):
        return dict(result, status='defect_retest_evidence_pending', retest_batch=batch_id)

    result.update(retest_batch=batch_id, report_revision=report['report_revision'])
    review = close_rule(policy)
    if not review:
        return dict(result, status='defect_close_mapping_required')
    state = _state(cfg, target, issue, headers, story_id)
    if state == review['closed_state']:
        return dict(result, status='defect_closed')
    if state != review['from_state']:
        return dict(result, status='defect_waiting_for_resolution')
    attempt_id = attempt.get('attempt_id')
    if not isinstance(attempt_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', attempt_id):
        return dict(result, status='defect_retest_evidence_pending')
    link = f"/task-manager.html?ui_batch={batch_id}&report_revision={report['report_revision']}"
    if policy.get('defect_retest_source') or policy.get('h5_retest_module'):
        from .ui_batch_notification_service import _report_url
        try:
            link = _report_url(batch_id, report['report_revision'])
        except ValueError:
            return dict(result, status='defect_report_link_unconfigured')
    link += f"&ui_attempt={attempt_id}"
    content = (f"QA 复测通过。需求 {story_id}，{label}。\n"
               f"原失败断言 {step} 已验证。设备 {attempt['device_id']}。\n"
               f"工作台报告 {link}\n"
               f"报告版本 {report['report_revision']}")
    if not _keep_evidence(cfg, target, issue, batch_id, content):
        return dict(result, status='defect_evidence_writeback_pending')
    # A report may be replaced while Feishu is acknowledging the comment.
    if batch:
        current = ui_batch_report_service.get_ui_batch_report(actor, batch_id)
        if (current.get('status') != 'ready' or current.get('report_revision') != result['report_revision']
                or not feishu_project_defects.report_matches_attempt(batch, current, attempt)):
            return dict(result, status='defect_retest_evidence_pending')
    # Read the original issue again after saving the evidence, before transitioning.
    state = _state(cfg, target, issue, headers, story_id)
    if state == review['from_state']:
        key, kind = cfg['project_key'], target['work_item_type_key']
        project.project_post(f'/open_api/{key}/workflow/{kind}/{issue}/node/state_change',
                             {'transition_id': review['transition_id']}, headers=headers)
        state = _state(cfg, target, issue, headers, story_id)
    if state == review['closed_state']:
        result['verified_retest_attempt'] = attempt['attempt_id']
        try:
            from . import delivery_knowledge
            delivery_knowledge.capture_retest(cfg, story_id, issue, report, attempt['attempt_id'], label)
        except Exception:
            # Never retry a Feishu transition because the local history index is unavailable.
            print("DELIVERY_KNOWLEDGE index_pending", flush=True)
    return dict(result, status='defect_closed' if state == review['closed_state'] else 'defect_close_unverified')
