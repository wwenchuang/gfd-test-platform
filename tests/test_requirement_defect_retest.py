from task_server.services import (
    feishu_project_defects, requirement_defect_retest as retest, ui_batch_report_service,
)


CFG = dict(user_id='user', project_key='project', app_id='app')
BUILD = dict(environment='qa', platform='android', build_id='new-build', version_name='2',
             version_code='8', package='app')


def test_closure_requires_passing_original_assertion_and_persisted_evidence(monkeypatch):
    story = {'id': 12}
    issue = 900
    policy = {'defect_close': {'from_state': 'RESOLVED', 'closed_state': 'CLOSED', 'transition_id': 42}}
    state = ['RESOLVED']
    events = []
    proof = ('case', 'case-revision')
    batch = {'execution_settled': True, 'owner_user_id': 'user', 'app_id': 'app',
             'ui_batch_id': 'uib_' + '1'*32, 'selection': {'expected_build': BUILD},
             'case_attempts': [dict(case_id=proof[0], case_revision=proof[1], platform='android',
                                    device_id='test-device', attempt_no=1, attempt_id='attempt',
                                    status='passed', stop_confirmed=True, job_id='test-job', started_ns=1,
                                    finished_ns=2, step_progress_known=True,
                                    steps=[{'step_id': 'assertion', 'status': 'passed'}])]}
    report = {'status': 'ready', 'report_revision': 'a'*64, 'snapshot': {'artifacts': []}}
    monkeypatch.setattr(retest, 'require_ui_actor', lambda *a, **k: None)
    monkeypatch.setattr(retest, 'original_case', lambda *a: proof)
    monkeypatch.setattr(retest, '_state', lambda *a: state[0])
    monkeypatch.setattr(feishu_project_defects, '_config', lambda *a: {
        'project_key': 'project', 'work_item_type_key': 'issue',
        'rules': [dict(case_id=proof[0], case_revision=proof[1], step_id='assertion')],
    })
    monkeypatch.setattr(ui_batch_report_service, 'get_ui_batch_report', lambda *a: report)
    def store_evidence(*args):
        expected = f"/task-manager.html?ui_batch={batch['ui_batch_id']}&report_revision={report['report_revision']}&ui_attempt=attempt"
        assert expected in args[-1]
        events.append('comment_verified')
        return 6
    monkeypatch.setattr(retest, '_keep_evidence', store_evidence)

    def project_write(path, body, *, headers):
        assert path.endswith('/workflow/issue/900/node/state_change')
        assert body == {'transition_id': 42}
        events.append('close')
        state[0] = 'CLOSED'

    monkeypatch.setattr(retest.project, 'project_post', project_write)

    def run():
        return retest.close_verified({}, CFG, story, policy, BUILD, 524, issue, [batch], {})

    assert run()['status'] == 'defect_retest_evidence_pending'
    assert events == []
    report['snapshot']['artifacts'] = [dict(attempt_id='attempt', kind='png')]
    batch['case_attempts'][0]['steps'][0]['status'] = 'failed'
    assert run()['status'] == 'defect_reproduction_not_verified'
    assert events == []
    batch['case_attempts'][0]['steps'][0]['status'] = 'passed'
    assert run()['status'] == 'defect_closed'
    assert events == ['comment_verified', 'close']
    assert run()['status'] == 'defect_closed'
    assert events == ['comment_verified', 'close']
