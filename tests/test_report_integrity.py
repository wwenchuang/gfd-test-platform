"""Offline release integrity checks at the archive, report and confirmation boundaries."""
from contextlib import closing
import copy
import json

import pytest

from test_requirement_command_jobs import workflow
from test_review_report_evidence import CFG, NEW, REGRESSION, SCOPE, SMOKE, batch, run_command, summarize
from test_visual_regression import env
from task_server.services import (
    feishu_project_defects, my_test_versions as versions, operation_attribution as actors,
    requirement_command_jobs as jobs, requirement_qa_report as qa, requirement_version_report as version,
    ui_batch_report_service as reports, ui_execution_service as execution,
)


@pytest.mark.parametrize('failed', [True, False])
@pytest.mark.parametrize('bound', [True, False])
@pytest.mark.parametrize('reverse', [True, False])
def test_build_number_outranks_rerun_time_and_row_order(failed, bound, reverse):
    rows = {SMOKE: batch(SMOKE, 8), REGRESSION: batch(REGRESSION, 9), NEW: batch(NEW, 1)}
    rows[NEW]['selection']['expected_build'].update(build_id='msg-526', version_code='61')
    rows[NEW]['status'] = rows[NEW]['case_attempts'][0]['status'] = 'failed'
    new = dict(SCOPE, build='526', message_id='msg-526', code='61')
    releases = [(SCOPE, 'passed', SMOKE, REGRESSION, True),
                (new, 'failed' if failed else 'queued', NEW if failed else None, None, failed)]
    if reverse:
        releases.reverse()
    report = qa.summarize(CFG, 'owner', '7', '102', ['android'], releases,
                          run_command() if bound else {}, rows.get)
    assert not report['accepted']
    if bound:
        assert report['execution_source_conflict']
    else:
        assert report['platforms'][0]['build'] == '526'
    android = summarize(releases, rows)['coverage']['7']['android']
    assert android['build'] == '526'
    assert android['phases']['smoke']['status'] == ('failed' if failed else 'missing')
    assert android['phases']['regression']['status'] == 'missing'
    assert android['references'][0]['phases']['regression']['id'] == REGRESSION


def test_newer_success_not_invalidated_by_older_build_replay():
    older = dict(SCOPE, build='520', message_id='older', code='57')
    rows = {SMOKE: batch(SMOKE, 1), REGRESSION: batch(REGRESSION, 2), NEW: batch(NEW, 9)}
    rows[NEW]['selection']['expected_build'].update(build_id='older', version_code='57')
    rows[NEW]['status'] = rows[NEW]['case_attempts'][0]['status'] = 'failed'
    releases = [(older, 'failed', NEW, None, True), (SCOPE, 'passed', SMOKE, REGRESSION, True)]
    for command in ({}, run_command()):
        evidence = qa.summarize(CFG, 'owner', '7', '102', ['android'], releases, command, rows.get)
        assert evidence['accepted'] and evidence['platforms'][0]['installed']


def test_unordered_conflict_never_silently_picks_a_pass():
    rows = {SMOKE: batch(SMOKE), REGRESSION: batch(REGRESSION)}
    releases = [(SCOPE, 'passed', SMOKE, REGRESSION, True),
                (dict(SCOPE, build=None, message_id='different'), 'queued', None, None, False)]
    assert not qa.summarize(CFG, 'owner', '7', '102', ['android'], releases, {}, rows.get)['accepted']
    assert summarize(releases, rows)['issues']


@pytest.mark.parametrize('cause', ['missing', 'unclosed', 'no_execution'])
def test_manual_pass_is_separate_from_evidence(cause):
    row = dict(title='模型', acceptance=dict(stage='验收完成', testing_complete=True),
               cases=dict(status='missing', count=0) if cause == 'missing' else dict(status='ready', count=1))
    defects = dict(status='ready', count=int(cause == 'unclosed'), states={'已关闭': 0})
    cell = dict(verified=1, missing=0, unverified=0, incomplete=0, failed_batches=0,
                case_counts=dict(passed=1, failed=0, blocked=0, not_run=0, incomplete=0))
    data = dict(summary={p: dict(smoke=cell, regression=cell) for p in ('android', 'ios')}, issues=[])
    result = version._conclusion([row], defects, requested='通过', execution=None if cause == 'no_execution' else data)
    assert result['manual_verdict'] == '通过'
    assert result['verdict'] == '待确认' and result['pending']


def test_verified_snapshot_required_for_release_and_summary(env, monkeypatch):
    actor = actors.current_actor()
    ids = [env.add(1), env.add(2)]
    with closing(reports._connect()) as db, db:
        db.execute('UPDATE batches SET selection_json=?', (json.dumps(batch(SMOKE)['selection']),))

    def read():
        return qa.summarize(CFG, 'u', '7', '102', ['android'], [(SCOPE, 'passed', *ids, True)], {},
                            lambda bid: execution.get_ui_batch(actor, bid))

    assert not read()['accepted']
    assert reports.get_ui_batch_summary(actor, ids[0])['status'] != 'ready'
    monkeypatch.setattr(reports, '_render_docx', lambda _: b'offline')
    for bid in ids:
        assert reports.build_ui_batch_report(actor, bid)['status'] == 'ready'
    assert read()['accepted']
    phase = read()['platforms'][0]['regression']
    assert phase['report_revision'] == reports.get_ui_batch_report(actor, ids[1])['report_revision']
    with closing(reports._connect()) as db, db:
        db.execute('UPDATE ui_report_snapshots SET snapshot_json=? WHERE ui_batch_id=?', ('{}', ids[1]))
    assert not read()['accepted']
    assert reports.get_ui_batch_summary(actor, ids[1])['status'] != 'ready'
    with pytest.raises(ValueError, match='report_not_ready'):
        reports.download_ui_batch_report(actor, ids[1], 'md', phase['report_revision'])


@pytest.mark.parametrize('status', ['failed', 'passed'])
def test_legacy_preflight_never_counts_as_executed(status):
    attempt = dict(status=status, case_id='a', job_id='job', platform='ios',
                   result={'stderr': '环境预检阻塞：无法确认当前应用。业务冒烟未执行。'})
    sample = dict(status=status, case_attempts=[attempt], snapshots=[dict(case_id='a', case_name='搜索')])
    assert versions.batch_outcome(sample) == 'preflight_blocked'
    counts, _, _, titles = qa._case_evidence(sample, [attempt])
    assert counts['blocked'] == 1 and not titles
    attempt['result']['stderr'] = '业务断言失败，页面内容包含' + attempt['result']['stderr']
    assert versions.batch_outcome(sample) == status


@pytest.mark.parametrize('change', ['batch', 'revision', 'build', 'details', 'unchanged'])
def test_confirmation_rechecks_linked_report_per_platform(workflow, tmp_path, monkeypatch, change):
    workflow.story['fields'].append(dict(field_key='planning_version', field_value=[52]))
    command = dict(workflow.run(), app_id='app', build_sequence='524')
    assert command['status'] == 'completed'
    monkeypatch.setattr(jobs.designs, '_root', lambda: tmp_path)
    monkeypatch.setattr(feishu_project_defects, 'batch_review', lambda _: {})
    monkeypatch.setattr(versions, '_release_rows', lambda _: [])
    monkeypatch.setenv('MIDSCENE_QA_REPORT_BASE_URL', 'https://example.invalid')
    workflow.policy['qa_report'] = dict(node_id='qa', link_field='qa_link')
    # This fixture covers both UI platforms and has no service-side change.
    workflow.policy.update(planning_version_id='52', joint_api=dict(
        planning_version_id='52', applicable=False, reason='仅本地布局'))
    monkeypatch.setattr(jobs.project, 'project_post', lambda *a, **kw: {'data': []})
    seed = dict(selection={'planning_version_id': '52', 'finish_qa': True})
    row = dict(workflow.row, id='f'*64, result=json.dumps(seed))
    calls = []

    def publish(*_):
        calls.append(1)
        return dict(status='qa_completed', feishu_finished_at=9999)

    monkeypatch.setattr(jobs.qa_report, 'publish', publish)

    def advance():
        return jobs._advance_qa_report(row, workflow.cfg, {'user_id': 'owner'}, workflow.policy, execution_receipt=command)

    linked = copy.deepcopy(advance())
    assert linked['status'] == 'qa_report_publish_pending'
    ios = linked['qa_report']['platforms'][1]
    if change == 'batch':
        ios['regression']['id'] = 'ios-reg-old'
    elif change == 'revision':
        ios['smoke']['report_revision'] = 'b'*64
    elif change == 'build':
        ios['build'] = '520'
    elif change == 'details':
        linked['details_revision'] = 'different'
    row['result'] = json.dumps(dict(seed, **linked, feishu_report_submitted=True))
    result = advance()
    assert result['qa_report'] == linked['qa_report']
    if change == 'unchanged':
        assert calls == [1] and result['status'] == 'qa_completed'
    else:
        assert not calls and result['status'] == 'qa_report_incomplete'
        assert result['feishu_report_submitted'] and result['evidence_changed']


def test_platform_design_remains_valid_and_absent_mobile_phases_remain_unknown():
    row = dict(title='模型', acceptance=dict(stage='验收完成', testing_complete=True),
               cases=dict(status='platform_design', count=1))
    defects = dict(status='ready', count=0, states={})
    cell = dict(verified=1, missing=0, unverified=0, incomplete=0, failed_batches=0,
                case_counts=dict(passed=1, failed=0, blocked=0, not_run=0, incomplete=0))
    data = dict(summary={p: dict(smoke=cell, regression=cell) for p in ('android', 'ios')}, issues=[])
    assert version._conclusion([row], defects, requested='通过', execution=data)['verdict'] == '通过'
    data['summary'].pop('ios')
    assert version._conclusion([row], defects, requested='通过', execution=data)['verdict'] == '待确认'


def test_online_debug_receipt_cannot_substitute_for_an_official_mobile_run():
    from task_server.services import requirement_version_execution as matrix
    rows = {SMOKE: batch(SMOKE), REGRESSION: batch(REGRESSION)}
    debug = dict(run_command(), api_execution_type='debug', api_execution_source='online_debug',
                 api_evidence_verified=True)
    assert not qa.summarize(CFG, 'owner', '7', '102', ['android'], [], debug, rows.get)['accepted']
    result = matrix.summarize('owner', 'space', '102', '2.0.5', ['7'], {'app': dict(android='app')},
                              [], [('7', 'app', debug)], rows.get)
    assert not result['summary']['android']['regression']['verified']
