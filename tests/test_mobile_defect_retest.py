import json
import sqlite3

from task_server.services import (
    feishu_project_defects, mobile_defect_retest as auto, mobile_notice_retest,
    mobile_release_replay, requirement_defect_retest as retest,
    ui_execution_service as execution,
)

CFG = dict(user_id='owner', username='tester', project_key='project', app_id='app')
TARGET = dict(project_key='project', work_item_type_key='issue', rules=[
    dict(case_id='case', case_revision='a' * 64, step_id='step')])
POLICY = {'defect_retest_source': 'app', 'defect_close': {
    'from_state': 'READY', 'closed_state': 'CLOSED', 'transition_id': 2}}
SCOPE = dict(requirement_id='10', platform='android', build='528', message_id='build-528',
             device='test-device', runner='test-runner', package='app', version='2', code='60',
             revision='scope-revision', source_id='source', url='https://www.pgyer.com/QAExample')
PROOF = dict(verified=True, mode='upgrade', message_id='build-528', build='528',
             device='test-device', package='app', version='2', code='60', job_id='install-job')


def fixture(monkeypatch):
    db = sqlite3.connect(':memory:')
    mobile_notice_retest.schema(db)
    mobile_release_replay.schema(db)
    with db:
        db.execute('INSERT INTO mobile_release_issues VALUES (?,?,?,?,?,?,?,?,?)',
                   ('owner', 'project', 'issue', '10', 'android', 'case', 'a'*64, 900, 524))
        db.execute('INSERT INTO mobile_issue_sources VALUES (?,?,?,?,?,?,?,?)',
                   ('owner', 'project', 'issue', 900, 'android', 'case', 'a'*64, 'original'))
        db.execute('INSERT INTO mobile_release_runs VALUES (?,?,?,?,?,?,?)',
                   ('build-528', 'owner', json.dumps(SCOPE), 'passed', 'install', None, json.dumps(PROOF)))
    base_batch = dict(execution_settled=True, app_id='app', owner_user_id='owner',
                      selection={'expected_build': auto.build_context(SCOPE)},
                      case_attempts=[{'job_id': 'install-job', 'device_id': 'test-device', 'platform': 'android',
                                      'result': {'stdout': 'WORKBENCH_OVERLAY ' + json.dumps(PROOF)}}])
    source = dict(owner_user_id='owner', app_id='app', selection={'test_data_refs': ['fixture']},
                  snapshots=[{'case_id': 'case', 'case_revision': 'a'*64,
                              'metadata': {'app_package': 'app'}, 'source_yaml': 'frozen'}])
    batches = {'install': base_batch, 'original': source}
    calls = []
    issue = dict(state='READY', name='Native test defect')
    monkeypatch.setattr(feishu_project_defects, '_config', lambda app: TARGET)
    monkeypatch.setattr(auto, 'require_ui_actor', lambda *a, **k: None)
    monkeypatch.setattr(auto, 'project_record', lambda *a: issue)
    monkeypatch.setattr(execution, 'get_ui_batch', lambda actor, bid: batches.get(bid))

    def dispatch(actor, request, key):
        calls.append((request, key))
        asset = auto.requirement_scripts.active_assets.get()['case']
        assert asset['yaml_content'] == 'frozen'
        selected = {'owner_user_id': 'owner', 'selection': request}
        attempt = {**request['targets'][0], 'target_resolution': {'target_package': 'app'}}
        proof = mobile_release_replay.install_spec(SCOPE, selected, attempt, {'metadata': asset})
        assert proof['message_id'] == 'build-528'
        batches['retest'] = {**base_batch, 'ui_batch_id': 'retest', 'execution_settled': False}
        return batches['retest']

    monkeypatch.setattr(execution, 'create_ui_batch', dispatch)
    from task_server.services import feishu_build_plan
    monkeypatch.setattr(feishu_build_plan, 'freeze_script_plan', lambda owner,app,rev,create: create(None))
    return db, batches, calls, issue


def run(db, policy=POLICY):
    auto.reconcile(db, {}, CFG, TARGET, {'10': policy}, {})


def statuses(db):
    return [row[0] for row in db.execute('SELECT status FROM mobile_defect_retests')]


def test_ready_defect_dispatches_original_once_and_closes_when_verified(monkeypatch):
    db, batches, calls, issue = fixture(monkeypatch)
    writes = []

    def close(actor, cfg, story, policy, build, sequence, issue_id, evidence, headers):
        writes.append((issue_id, evidence[0]['ui_batch_id']))
        assert evidence == [batches['retest']]
        return {'status': 'defect_closed'}

    monkeypatch.setattr(retest, 'close_verified', close)
    run(db)
    run(db)
    assert len(calls) == 1
    assert calls[0][0]['cases'] == [{'case_id': 'case', 'revision': 'a'*64}]
    assert calls[0][0]['targets'] == [dict(device_id='test-device', runner_id='test-runner', platform='android')]
    assert calls[0][0]['expected_build']['build_id'] == 'build-528'
    assert calls[0][0]['test_data_refs'] == ['fixture']
    assert writes == []
    batches['retest']['execution_settled'] = True
    run(db)
    run(db)
    assert writes == [(900, 'retest')]
    assert statuses(db) == ['defect_closed']


def test_feishu_current_state_controls_dispatch(monkeypatch):
    db, batches, calls, issue = fixture(monkeypatch)
    issue['state'] = 'DEVELOPMENT'
    run(db)
    issue['state'] = 'CLOSED'
    run(db)
    assert calls == []
    assert statuses(db) == ['defect_closed']


def test_h5_cannot_use_app_install_as_deployment_proof(monkeypatch):
    db, batches, calls, issue = fixture(monkeypatch)
    issue['name'] = '[H5] 拖拉操作'
    run(db)
    assert calls == []
    assert statuses(db) == ['awaiting_h5_release']


def test_no_install_proof_no_dispatch(monkeypatch):
    db, batches, calls, issue = fixture(monkeypatch)
    batches['install']['case_attempts'][0]['job_id'] = 'different-job'
    run(db)
    assert calls == []
    assert statuses(db) == ['awaiting_fix_installation']


def test_failed_original_assertion_does_not_repeat_on_same_fix(monkeypatch):
    db, batches, calls, issue = fixture(monkeypatch)
    run(db)
    batches['retest']['execution_settled'] = True
    monkeypatch.setattr(retest, 'close_verified',
                        lambda *a: dict(status='defect_reproduction_not_verified'))
    run(db)
    run(db)
    assert len(calls) == 1
    assert statuses(db) == ['defect_reproduction_not_verified']


def test_fix_retest_must_have_its_own_verified_install(monkeypatch):
    db, batches, calls, _ = fixture(monkeypatch)
    run(db)
    batches['retest']['execution_settled'] = True
    batches['retest']['case_attempts'] = [dict(job_id='retest-job', device_id='test-device', platform='android')]
    monkeypatch.setattr(retest, 'close_verified', lambda *a: (_ for _ in ()).throw(AssertionError()))
    run(db)
    assert len(calls) == 1
    assert statuses(db) == ['defect_fix_install_unverified']


def test_filing_receipt_records_original_source_without_new_release(monkeypatch):
    db, _, _, _ = fixture(monkeypatch)
    batch = dict(execution_settled=True, owner_user_id='owner', app_id='app', ui_batch_id='old-batch',
                 selection={'expected_build': {'environment': 'qa', 'build_id': 'old-message'}},
                 case_attempts=[dict(attempt_id='first', platform='android', attempt_no=1,
                                     status='failed', case_id='other-case', case_revision='b'*64)])
    scope = dict(SCOPE, message_id='old-message', build='517')
    mobile_notice_retest.observe(db, CFG, scope, batch,
                                 {'attempts': [{'attempt_id': 'first', 'status': 'submitted', 'issue_id': 901}]},
                                 TARGET)
    assert db.execute('SELECT batch FROM mobile_issue_sources WHERE issue=901').fetchone() == ('old-batch',)


def test_new_fix_waits_for_dispatched_retest(monkeypatch):
    db, _, calls, _ = fixture(monkeypatch)
    run(db)
    newer = dict(SCOPE, message_id='build-529', build='529')
    with db:
        db.execute('INSERT INTO mobile_release_runs VALUES (?,?,?,?,?,?,?)',
                   ('build-529', 'owner', json.dumps(newer), 'queued', None, None, None))
    run(db)
    assert len(calls) == 1
    assert list(db.execute('SELECT message FROM mobile_defect_retests')) == [('build-528',)]


def test_verified_report_comment_is_written_before_original_transition(tmp_path, monkeypatch):
    from task_server.services import mobile_build_groups, ui_batch_report_service

    in_memory, batches, _, issue = fixture(monkeypatch)
    target_path = tmp_path / 'builds.sqlite'
    with sqlite3.connect(target_path) as db:
        in_memory.backup(db)
        run(db)
        monkeypatch.setattr(mobile_build_groups, 'DATABASE', target_path)
        monkeypatch.setattr(retest, 'require_ui_actor', lambda *a, **k: None)
        monkeypatch.setattr(retest, '_state', lambda *a: issue['state'])
        monkeypatch.setenv('TASK_PUBLIC_BASE_URL', 'https://workbench.example.test')
        batch = batches['retest']
        batch.update(execution_settled=True)
        attempt = batch['case_attempts'][0]
        attempt.update(case_id='case', case_revision='a'*64, status='passed', attempt_no=1,
                       attempt_id='attempt', stop_confirmed=True, step_progress_known=True,
                       started_ns=1, finished_ns=2, steps=[dict(step_id='step', status='passed')])
        report = dict(status='ready', report_revision='c'*64,
                      snapshot={'artifacts': [dict(attempt_id='attempt', kind='png')]})
        monkeypatch.setattr(ui_batch_report_service, 'get_ui_batch_report', lambda *a: report)
        monkeypatch.setattr(retest.project, 'project_headers', lambda: {})
        writes = []

        def post(path, body, *, headers):
            writes.append(path)
            if path.endswith('comment/create'):
                assert 'https://workbench.example.test/task-manager.html?ui_batch=retest&report_revision=' in body['content']
                assert '原失败断言 step 已验证' in body['content']
                return {'data': 9}
            assert path == '/open_api/project/workflow/issue/900/node/state_change'
            assert body == {'transition_id': 2}
            issue['state'] = 'CLOSED'

        monkeypatch.setattr(retest.project, 'project_post', post)
        run(db)
        run(db)
        assert statuses(db) == ['defect_closed']
        assert writes == ['/open_api/project/work_item/issue/900/comment/create',
                          '/open_api/project/workflow/issue/900/node/state_change']
