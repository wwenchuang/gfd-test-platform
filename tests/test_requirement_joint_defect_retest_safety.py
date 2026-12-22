"""Local only. No real issue, target, Runner or release is touched."""
from contextlib import closing
from copy import deepcopy
import json
import sqlite3

import pytest

from task_server.services import feishu_project_defects as defects, mobile_build_groups, mobile_notice_retest
from task_server.services import requirement_defect_retest as retest, ui_batch_report_service as reports
from test_feishu_project_defects import ACTOR, BATCH, REV, flow, reviewed
from test_mobile_defect_retest import CFG, POLICY, SCOPE, TARGET, auto, fixture, run, statuses


CASE = ('case', 'a' * 64)
BUILD = auto.build_context(SCOPE)
BID = 'uib_' + 'b' * 32


@pytest.fixture
def proof(tmp_path, monkeypatch):
    monkeypatch.setenv('TASK_UI_EXECUTION_DB', str(tmp_path / 'ui.sqlite'))
    monkeypatch.setenv('TASK_PUBLIC_BASE_URL', 'https://example.test')
    attempt = dict(case_id=CASE[0], case_revision=CASE[1], platform='android', device_id='device',
                   runner_id='runner', attempt_no=1, attempt_id='try1', job_id='job1', status='passed',
                   stop_confirmed=1, started_ns=11, finished_ns=20, step_progress_known=True,
                   steps=[dict(step_id='step', status='passed')], result=dict(business_executed=True))
    batch = dict(owner_user_id='owner', app_id='app', ui_batch_id=BID, execution_settled=True, status='passed',
                 selection=dict(expected_build=BUILD.copy()), case_attempts=[attempt],
                 report_status='ready', report_revision='e'*64)
    snapshot = deepcopy({k: batch[k] for k in ('owner_user_id', 'app_id', 'ui_batch_id', 'selection', 'status')})
    snapshot.update(attempts=[deepcopy(attempt)], artifacts=[dict(attempt_id='try1', kind='png')])
    report = dict(ui_batch_id=BID, status='ready', report_revision='e'*64, snapshot=snapshot)
    events = []
    monkeypatch.setattr(retest, 'require_ui_actor', lambda *a, **k: None)
    monkeypatch.setattr(retest, 'original_case', lambda *a: CASE)
    monkeypatch.setattr(defects, '_config', lambda app: TARGET)
    monkeypatch.setattr(reports, 'get_ui_batch_report', lambda *a: report)
    monkeypatch.setattr(retest, '_state', lambda *a: 'CLOSED' if 'transition' in events else 'READY')
    monkeypatch.setattr(retest, '_keep_evidence', lambda *a: events.append('comment') or 8)
    monkeypatch.setattr(retest.project, 'project_post', lambda *a, **kw: events.append('transition'))
    from task_server.services import delivery_knowledge
    monkeypatch.setattr(delivery_knowledge, 'capture_retest', lambda *a: events.append('indexed'))

    def close(*others):
        return retest.close_verified({}, CFG, {'id': '10'}, POLICY, BUILD, 528, 900, [batch, *others], {})
    return close, batch, report, events


@pytest.mark.parametrize('change', [
    'attempt_tie', 'device_empty', 'later_revision', 'expired_job', 'duplicate_step', 'wrong_package',
    'wrong_platform', 'block_code', 'pending_stop', 'old_revision', 'other_batch', 'other_app', 'other_owner',
    'missing_attempt', 'duplicate_attempt', 'other_job', 'other_device', 'other_step', 'other_build', 'preflight',
])
def test_mismatched_execution_or_archived_proof_blocks_before_comment(proof, change):
    close, batch, report, events = proof
    attempt = batch['case_attempts'][0]
    frozen = report['snapshot']['attempts'][0]
    if change == 'attempt_tie':
        batch['case_attempts'].append(dict(attempt, status='failed', attempt_id='try2', job_id='job2'))
    if change == 'device_empty':
        attempt['device_id'] = ''
    if change == 'later_revision':
        batch['case_attempts'].append(dict(attempt, attempt_no=2, case_revision='other', status='failed'))
    if change == 'expired_job':
        attempt['finished_ns'] = 1
    if change == 'duplicate_step':
        attempt['steps'].append(dict(step_id='step', status='failed'))
    if change == 'wrong_package':
        attempt['target_resolution'] = {'target_package': 'other'}
    if change == 'wrong_platform':
        batch['selection']['expected_build']['platform'] = 'ios'
    if change == 'block_code':
        attempt['block_code'] = 'setup_error'
    if change == 'pending_stop':
        batch['stop_pending'] = True
    if change == 'old_revision':
        report['report_revision'] = 'd'*64
    if change == 'other_batch':
        report['ui_batch_id'] = 'other'
    if change == 'other_app':
        report['snapshot']['app_id'] = 'other'
    if change == 'other_owner':
        report['snapshot']['owner_user_id'] = 'other'
    if change == 'missing_attempt':
        report['snapshot'].pop('attempts')
    if change == 'duplicate_attempt':
        report['snapshot']['attempts'].append(frozen.copy())
    if change == 'other_job':
        frozen['job_id'] = 'another'
    if change == 'other_device':
        frozen['device_id'] = 'another'
    if change == 'other_step':
        frozen['steps'][0]['status'] = 'failed'
    if change == 'other_build':
        report['snapshot']['selection']['expected_build']['build_id'] = 'old'
    if change == 'preflight':
        frozen['result']['business_executed'] = False
    assert close()['status'] != 'defect_closed'
    assert not events


def test_conflicting_batches_cannot_borrow_the_first_pass(proof):
    close, batch, _, events = proof
    second = deepcopy(batch)
    second['ui_batch_id'] = 'another'
    second['case_attempts'][0]['status'] = 'failed'
    assert close(second)['status'] == 'defect_reproduction_not_verified'
    assert not events


def test_real_shape_positive_receipt_identifies_attempt_and_indexes_once(proof):
    close, _, _, events = proof
    receipt = close()
    assert receipt['verified_retest_attempt'] == 'try1'
    assert receipt['report_revision'] == 'e'*64
    assert close()['status'] == 'defect_closed'
    assert events == ['comment', 'transition', 'indexed']


@pytest.mark.parametrize('story,platform,revision,number', [
    ('11', 'android', CASE[1], 511), ('10', 'ios', CASE[1], 515), ('10', 'android', 'b'*64, 530)])
def test_conflicting_original_is_not_hidden_by_scope_or_build_filter(monkeypatch, tmp_path, story, platform, revision, number):
    path = tmp_path / 'original.sqlite'
    monkeypatch.setattr(mobile_build_groups, 'DATABASE', path)
    with closing(sqlite3.connect(path)) as db:
        mobile_notice_retest.schema(db)
        for item, os_, rev, build in [('10', 'android', CASE[1], 521), (story, platform, revision, number)]:
            mobile_notice_retest.bind_issue(db, ('owner','project','issue',item,os_,'case',rev),900,build,'old')
    assert retest.original_case(CFG, TARGET, '10', 'android', 900, 528) is None


def test_prior_comment_for_another_attempt_is_not_accepted_as_evidence(monkeypatch, tmp_path):
    path = tmp_path / 'comments.sqlite'
    monkeypatch.setattr(mobile_build_groups, 'DATABASE', path)
    with closing(sqlite3.connect(path)) as db, db:
        mobile_notice_retest.schema(db)
        db.execute("INSERT INTO mobile_retest_comments VALUES('project',900,?,'attempt one',42)", (BID,))
    assert retest._keep_evidence(CFG, TARGET, 900, BID, 'attempt one') == 42
    assert not retest._keep_evidence(CFG, TARGET, 900, BID, 'attempt two')


@pytest.mark.parametrize('change', ['newer', 'wrong_job', 'old_install', 'duplicate_receipt', 'wrong_batch', 'wrong_key', 'wrong_runner'])
def test_auto_close_must_use_current_fix_and_own_install(monkeypatch, change):
    db, batches, _, _ = fixture(monkeypatch)
    with closing(db):
        run(db)
        batch = batches['retest']
        batch['execution_settled'] = True
        a = batch['case_attempts'][0]
        a.update(case_id='case', case_revision=CASE[1], runner_id=SCOPE['runner'], attempt_no=1)
        if change == 'newer':
            scope = dict(SCOPE, message_id='newer', build='529')
            with db:
                db.execute("INSERT INTO mobile_release_runs VALUES (?,?,?,?,?,?,?)",
                           ('newer', 'owner', json.dumps(scope), 'queued', None, None, None))
        if change == 'wrong_job':
            batch['case_attempts'].append(dict(a, job_id='another', attempt_no=2, result={}))
        if change == 'old_install':
            batch['case_attempts'].append(dict(a, job_id='other', case_id='other', result=a.pop('result')))
        if change == 'duplicate_receipt':
            a['result']['stdout'] += '\n' + a['result']['stdout']
        if change == 'wrong_batch':
            batch['ui_batch_id'] = 'another'
        if change == 'wrong_key':
            batch['idempotency_key'] = 'unrelated'
        if change == 'wrong_runner':
            a['runner_id'] = 'other'
        calls = []
        monkeypatch.setattr(retest, 'close_verified', lambda *a: calls.append('closed') or {'status': 'defect_closed'})
        run(db)
        assert not calls and statuses(db) != ['defect_closed']


@pytest.mark.parametrize('field,value', [('platform','ios'), ('job_id','other'), ('case_id','other'), ('device_id','other')])
def test_manual_filing_never_borrows_an_archived_attempt(reviewed, field, value):
    _, attempt, report, body, calls = reviewed
    report['snapshot']['attempts'] = [{**attempt, field: value}]
    with pytest.raises(ValueError, match='defect_evidence_required'):
        defects.confirm_report_defect(ACTOR, BATCH, body)
    assert not calls


def test_conflicting_approvals_do_not_fall_back_to_a_configured_step(reviewed):
    _, _, _, body, _ = reviewed
    issue = defects.confirm_report_defect(ACTOR, BATCH, body)['issue_id']
    with closing(defects._connect()) as db, db:
        db.execute("""INSERT INTO ui_defect_approvals
          SELECT batch_id,'other',tracking_key,project,kind,requirement_id,platform,case_id,revision,'other-step',
                 title,description,retest_status FROM ui_defect_approvals""")
    target = dict(work_item_type_key='issue', rules=[dict(case_id='order', case_revision=REV, step_id='fallback')])
    assert not retest.original_assertion(dict(project_key='qa'), target, '71', 'android', issue, ('order', REV))


@pytest.mark.parametrize('change', ['tied_attempt', 'conflicting_step', 'target_package', 'target_platform'])
def test_manual_filing_rejects_inconsistent_runner_identity(reviewed, change):
    batch, attempt, _, body, calls = reviewed
    if change == 'tied_attempt':
        batch['case_attempts'].append(dict(attempt, status='passed', attempt_id='other'))
    if change == 'conflicting_step':
        attempt['steps'].append(dict(attempt['steps'][0], status='passed'))
    if change == 'target_package':
        attempt['target_resolution'] = {'target_package': 'other'}
    if change == 'target_platform':
        batch['selection']['expected_build']['platform'] = 'ios'
    with pytest.raises(ValueError):
        defects.confirm_report_defect(ACTOR, BATCH, body)
    assert not calls


@pytest.mark.parametrize('override', [{'project_key': 'other'}, {'project_key': 'qa', 'total': 2}])
def test_recovered_issue_must_be_unique_in_original_project(flow, monkeypatch, override):
    _, _, calls = flow
    def post(path, payload, headers=None):
        if path.endswith('/plugin_token'):
            return {'error': {'code': 0}, 'data': {'token': 'test'}}
        if path.endswith('/create'):
            calls.append('create')
            return {'err_code': 0, 'data': None}
        assert path.endswith('/filter')
        row = dict(id=777, name=payload['work_item_name'], project_key=override['project_key'],
                   work_item_type_key='issue')
        return {'err_code': 0, 'data': [row], 'pagination': {'total': override.get('total', 1)}}
    monkeypatch.setattr(defects.project, '_post', post)
    for _ in range(2):
        assert defects.process_ui_batch(ACTOR, BATCH)['status'] == 'receipt_unknown'
    assert calls == ['create']


def test_report_replaced_after_comment_does_not_close(proof, monkeypatch):
    close, _, report, events = proof
    def replace(*args):
        events.append('comment')
        report['report_revision'] = 'b'*64
        return 1
    monkeypatch.setattr(retest, '_keep_evidence', replace)
    assert close()['status'] != 'defect_closed'
    assert events == ['comment']


@pytest.mark.parametrize('links', [[], [10, 10], [11], [False]])
def test_changed_or_unreadable_story_link_cannot_authorize_a_transition(monkeypatch, links):
    target = dict(TARGET, requirement_link_field='story')
    fields = [dict(field_key='story', field_value=i) for i in links]
    row = dict(id=900, project_key='project', work_item_type_key='issue', fields=fields,
               work_item_status=dict(state_key='READY'))
    monkeypatch.setattr(retest.project, 'project_post', lambda *a, **kw: dict(data=[row]))
    with pytest.raises(ValueError, match='defect_identity_unverified'):
        retest.read_issue(CFG, target, 900, {}, fields=('work_item_status',), story_id='10')
    row['fields'] = [dict(field_key='story', field_value=10)]
    assert retest.read_issue(CFG, target, 900, {}, fields=('work_item_status',), story_id='10') == row
