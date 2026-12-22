import pytest

from task_server.services import requirement_agent_command as command, requirement_qa_report as report


@pytest.mark.parametrize(('text', 'finish'), [
    ('多色线盒的可以出报告了，测试环境测试结束了', True),
    ('给多色线盒出一份 QA 报告', False),
    ('多色线盒测试环境测试结束了，出报告即可，别标记完成', False),
    ('多色线盒可以出报告了吗？测试环境测试结束了', False),
    ('多色线盒等测试环境测试结束了再出报告', False),
])
def test_report_command_requires_explicit_completion(text, finish):
    assert command.parse_command(text, model=lambda _: dict(intent='qa_report', requirement='多色线盒')) == (
        'qa_report', '多色线盒', {'finish_qa': finish}
    )


def fixture(status=('passed', 'failed')):
    context = {'project_key': 'space', 'app_id': 'app', 'work_item_type_key': 'story'}
    scope = {'requirement_id': '7', 'proof': {'project_key': 'space', 'planning_version_ids': ['102']},
             'package': 'app', 'platform': 'android', 'version': '2.0.5', 'build': 524, 'message_id': 'msg'}
    batches = {}
    for phase, outcome in zip(('smoke', 'regression'), status):
        batches[phase] = dict(
            owner_user_id='owner', app_id='app', status=outcome, execution_settled=True, report_status='ready', report_revision='a'*64, finished_ns=1_000_000,
            selection={'expected_build': {'environment': 'qa', 'build_id': 'msg', 'version_name': '2.0.5',
                                          'package': 'app'}},
            case_attempts=[{'status': outcome, 'platform': 'android', 'job_id': 'job'}],
        )
    return context, [(scope, 'installed', 'smoke', 'regression', True)], batches


def test_report_keeps_failure_and_missing_ios_visible():
    cfg, rows, batches = fixture()
    evidence = report.summarize(cfg, 'owner', '7', '102', ['android', 'ios'], rows, {}, batches.get)
    assert evidence['accepted'] is False
    assert evidence['platforms'][0]['regression']['status'] == 'failed'
    assert evidence['platforms'][1]['smoke']['status'] == 'not_run'


def test_report_refuses_different_build():
    cfg, rows, batches = fixture(('passed', 'passed'))
    batches['regression']['selection']['expected_build']['build_id'] = 'other'
    evidence = report.summarize(cfg, 'owner', '7', '102', ['android'], rows, {}, batches.get)
    assert evidence['accepted'] is False
    assert evidence['platforms'][0]['regression']['status'] == 'unverified'


def test_report_counts_latest_case_results_and_distinguishes_preflight_from_failure():
    cfg, rows, batches = fixture()
    batch = batches['regression']
    sample = {'platform':'android', 'runner_id':'phone', 'device_id':'device', 'job_id':'job'}
    batch['snapshots'] = [dict(case_id=key, metadata={'task_name':title}) for key, title in
                          [('retry', '列表筛选'), ('preflight', '打开详情'), ('failed', '核对卡片')]]
    batch['case_attempts'] = [
        dict(sample, case_id='retry', attempt_no=1, status='failed'),
        dict(sample, case_id='retry', attempt_no=2, status='passed'),
        dict(sample, case_id='preflight', status='failed', block_code='fixture_preflight',
             block_message='测试设备未就绪', result={'business_executed':False}),
        dict(sample, case_id='failed', status='failed'),
        dict(sample, case_id='waiting', job_id=None, status='queued'),
    ]
    evidence = report.summarize(cfg, 'owner', '7', '102', ['android'], rows, {}, batches.get)
    regression = evidence['platforms'][0]['regression']
    assert regression['case_counts'] == dict(passed=1, failed=1, blocked=1, not_run=1, incomplete=0)
    assert regression['executed_titles'] == ['列表筛选', '核对卡片']
    assert regression['concerns'][0] == dict(title='打开详情', status='blocked', reason='测试设备未就绪')
    assert regression['status'] == 'failed' and evidence['accepted'] is False


def test_report_link_is_read_back_before_confirm_and_replay_is_read_only(monkeypatch):
    cfg, rows, batches = fixture(('passed', 'passed'))
    outcome = report.summarize(cfg, 'owner', '7', '102', ['android'], rows, {}, batches.get)
    assert outcome['accepted'] is True
    item = dict(id=7, workflow_infos={'workflow_nodes': [{'id': 'qa', 'name': 'QA测试环境验证'}]},
                current_nodes=[{'id': 'qa', 'owners': ['owner']}],
                fields=[{'field_key': 'planning_version', 'field_value': [102]}])
    writes = []
    rule = dict(node_id='qa', link_field='report_field')
    url = 'https://workbench.example/task-manager.html?requirement_command=report'
    headers = {'X-USER-KEY': 'owner'}

    def link(path, body, **kwargs):
        writes.append('link')
        item['fields'].append({'field_key': 'report_field', 'field_value': url})

    def confirm(path, body, **kwargs):
        assert writes == ['link']
        assert item['fields']
        writes.append('confirm')
        item['workflow_infos']['workflow_nodes'][0]['actual_finish_time'] = 1324
        item['current_nodes'].clear()

    monkeypatch.setattr(report.project, 'project_put_item', link)
    monkeypatch.setattr(report.project, 'project_post', confirm)
    assert report.publish(cfg, '7', rule, url, '102', lambda: item, headers) == {
        'status': 'qa_report_link_pending',
    }
    for _ in range(2):
        assert report.publish(cfg, '7', rule, url, '102', lambda: item, headers) == {
            'status': 'qa_completed', 'feishu_finished_at': 1324,
        }
    assert writes == ['link', 'confirm']


def test_report_accepts_configured_ios_package_and_ignores_other_requirements(monkeypatch):
    cfg, rows, batches = fixture(('passed', 'passed'))
    scope, status, smoke, regression, installed = rows[0]
    rows.insert(0, ({**scope, 'requirement_id': '8', 'platform': 'ios', 'package': 'app.ios',
                     'build': 999}, status, smoke, regression, installed))
    rows[1] = ({**scope, 'platform': 'ios', 'package': 'app.ios'}, status, smoke, regression, installed)
    for batch in batches.values():
        batch['selection']['expected_build']['package'] = 'app.ios'
        batch['case_attempts'][0]['platform'] = 'ios'
    monkeypatch.setattr(report.business_line_service, 'configured_test_application',
                        lambda _: {'platform_mappings': {'ios': 'app.ios'}})
    evidence = report.summarize(cfg, 'owner', '7', '102', ['ios'], rows, {}, batches.get)
    assert evidence['accepted'] is True
    assert evidence['platforms'][0]['build'] == 524


def test_supplement_preserves_automation_outcome_and_deduplicates_defects():
    details = report.normalize_details({
        'coverage': {'android': 'passed', 'pad': 'passed'},
        'note': 'Pad 在 2.0.5 上手工验证',
        'unfiled': {'normal': {'count': 3, 'verified_fixed': 2}},
        'filed': [{'id': '123', 'grade': 'serious'}, {'id': '123', 'grade': 'serious'}],
    })
    combined = report.with_details({'accepted': False, 'issue_ids': ['123', '456']}, details)
    assert combined['accepted'] is False
    assert combined['details']['coverage']['pad'] == 'passed'
    assert combined['defect_statistics'] == {
        'fatal': 0, 'serious': 1, 'normal': 3, 'minor': 0, 'unknown': 1, 'total': 5,
        'filed': 2, 'unfiled': 3, 'verified_fixed': 2,
    }


def test_manual_blocked_scope_prevents_finishing_even_if_automation_passed():
    original = {'accepted': True, 'issue_ids': []}
    blocked = report.with_details(original, report.normalize_details({'coverage': {'pad': 'blocked'}}))
    assert blocked['accepted'] is False
    repaired = report.with_details(blocked, report.normalize_details({'coverage': {'pad': 'passed'}}))
    assert repaired['accepted'] is True
    assert repaired['defect_statistics']['unfiled'] is None


@pytest.mark.parametrize('details', [
    {'coverage': {'ipad': 'made_up'}},
    {'unfiled': {'minor': {'count': 2, 'verified_fixed': 3}}},
    {'unfiled': {'major': {'count': 2, 'verified_fixed': 0}}},
    {'filed': [{'id': '123', 'grade': 'fatal'}, {'id': '123', 'grade': 'minor'}]},
])
def test_detail_validation_preserves_accountable_statistics(details):
    with pytest.raises(ValueError):
        report.normalize_details(details)


def test_closed_snapshot_and_scope_are_protected_when_saving_details(tmp_path, monkeypatch):
    import json
    from task_server.services import requirement_command_jobs as jobs

    monkeypatch.setattr(jobs.designs, '_root', lambda: tmp_path)
    scope = ('qa', '["space", "app"]', '71', '102')
    with jobs.designs._db() as db:
        jobs._schema(db)
        _, revision = jobs._report_details(db, scope)
        prior = {'status': 'qa_report_ready', 'title': '仅测试主入口',
                 'qa_report': {'planning_version_id': '102', 'accepted': True, 'issue_ids': []}}
        db.execute('INSERT INTO requirement_commands VALUES (?,?,?,?,?,?,?)',
                   ('r', *scope[:3], 'qa_report', json.dumps(prior), jobs.TERMINAL_DUE))
    payload = {'coverage': {'pad': 'passed'}, 'unfiled': {'minor': {'count': 2, 'verified_fixed': 2}}}
    with pytest.raises(jobs.designs.Missing):
        jobs.save_qa_report_details('other', 'r', '102', revision, payload)
    with pytest.raises(ValueError, match='计划版本'):
        jobs.save_qa_report_details('qa', 'r', '103', revision, payload)
    result = jobs.save_qa_report_details('qa', 'r', '102', revision, payload)
    assert result['qa_report']['defect_statistics']['verified_fixed'] == 2
    assert jobs.read('qa', 'r')['qa_report']['details']['coverage'] == {'pad': 'passed'}
    with pytest.raises(ValueError, match='另一处更新'):
        jobs.save_qa_report_details('qa', 'r', '102', revision, payload)
    with jobs.designs._db() as db:
        completed = {**result, 'status': 'qa_completed'}
        db.execute("UPDATE requirement_commands SET result=? WHERE id='r'", (json.dumps(completed),))
    with pytest.raises(ValueError, match='已归档'):
        jobs.save_qa_report_details('qa', 'r', '102', result['details_revision'], {})


def test_report_counts_verified_tickets_once_across_current_and_prior_builds():
    cfg, rows, batches = fixture(('passed', 'failed'))
    scope, status, smoke, regression, installed = rows[0]
    rows.extend([({**scope, 'build': 522}, status, None, 'previous', installed),
                 ({**scope, 'requirement_id': '8'}, status, None, 'unrelated', installed)])
    batches['previous'] = dict(batches[regression], ui_batch_id='previous')
    batches['unrelated'] = dict(batches[regression], ui_batch_id='unrelated')
    batches[regression]['ui_batch_id'] = regression
    batches[smoke]['ui_batch_id'] = smoke

    def review(batch):
        issue_ids = {'smoke': [], 'regression': [17], 'previous': [17, 29], 'unrelated': [91]}
        return {'attempts': [{'status': 'submitted', 'issue_id': identifier}
                             for identifier in issue_ids[batch['ui_batch_id']]]}

    combined = report.summarize(cfg, 'owner', '7', '102', ['android'], rows, {}, batches.get, review_batch=review)
    assert combined['issue_ids'] == ['17', '29']
    assert combined['platforms'][0]['build'] == 524


def test_concerns_keep_only_the_selected_attempt_for_each_case_and_device():
    batch = {'snapshots':[dict(case_id='c',case_name='保存图片')]}
    attempt = dict(case_id='c',runner_id='r',device_id='d',job_id='j',status='failed')
    current = dict(attempt,attempt_no=2,attempt_id='exact-two')
    older = dict(attempt,attempt_no=1,attempt_id='older-one')
    for rows in ([older,current],[current,older]):
        _, concerns, _, _ = report._case_evidence(batch, rows)
        assert [row.get('attempt_id') for row in concerns] == ['exact-two']
    for bad in (None,'a&ui_batch=other',' ',123):
        _, concerns, _, _ = report._case_evidence(batch, [dict(current,attempt_id=bad)])
        assert 'attempt_id' not in concerns[0]
