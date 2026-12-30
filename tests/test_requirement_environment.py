"""Exercise instruction parsing and the durable QA-only execution boundary without any devices."""
import json

import pytest

from task_server.services import requirement_command_jobs as jobs


@pytest.mark.parametrize('note', [
    '', '测试账号按白名单处理', '请在测试环境跑', '只测 QA，不要使用线上环境',
    '生产环境强制不生效', '之前线上有问题', '不要用生产环境', '线上环境不测',
    'QA 白名单，线上不生效', '本次禁止线上测试',
])
def test_only_explicit_instructions_can_target_production(note):
    from task_server.services import requirement_environment as env
    assert env.requested(note) == 'qa'


@pytest.mark.parametrize('note', [
    '请使用线上环境测试', '测试环境：正式', '目标环境=生产环境', '在正式环境验证',
    '本次需要线上环境', 'production', '环境：prod', '仅在线上环境执行', '核对展示。\n用线上环境',
])
def test_deliberate_production_instruction_does_not_run_a_qa_build(note):
    from task_server.services import requirement_environment as env
    assert env.requested(note) == 'production'
    assert env.qa_blocker({'test_plan': {'text': note}})['status'] == 'test_environment_mismatch'


@pytest.mark.parametrize('note', [
    'QA和线上环境都要测', '先在测试环境测，再用线上环境测试', '请用预发布环境',
    '能否使用线上环境测试？', '不用测试环境', '使用线上环境测试，禁止生产', '环境：未知',
])
def test_no_implicit_fallback_on_unclear_or_conflicting_instructions(note):
    from task_server.services import requirement_environment as env
    assert env.requested(note) is None


@pytest.mark.parametrize('intent', ['run_tests', 'run_api_tests', 'regress_build'])
def test_qa_is_saved_across_enqueue_and_repeat_without_changing_command_key(tmp_path, monkeypatch, intent):
    monkeypatch.setattr(jobs.designs, '_root', lambda: tmp_path)
    decision = dict(status='prepare_and_run', intent=intent, project='p', app_id='app', title='线上环境说明',
                    requirement_id=42, selection=dict(planning_version_id='11'))
    job = jobs.enqueue('u', decision)
    assert job['test_environment'] == 'qa'
    assert jobs.read('u', job['id'])['test_environment'] == 'qa'
    assert jobs.enqueue('u', dict(decision, test_environment='qa'))['id'] == job['id']
    assert jobs.enqueue('u', dict(decision, selection={'test_environment':'production'}))['status'] == 'test_environment_mismatch'
    assert jobs.enqueue('u', dict(decision, test_environment='h5_pre'))['status'] == 'test_environment_unconfirmed'
    assert jobs.enqueue('u', dict(decision, test_plan={'text':'使用线上环境测试'}))['status'] == 'test_environment_mismatch'
    with jobs.designs._db() as db:
        assert db.execute('select count(*) from requirement_commands').fetchone()[0] == 1


@pytest.mark.parametrize('intent, meta', [
    ('run_tests', {'selection':{'auto_smoke_node':'s'}}),
    ('run_tests', {}), ('regress_build', {}), ('run_api_tests', {}),
    ('design_cases', {'full_lifecycle':True, 'review_node':'completed'}),
])
def test_legacy_task_checked_again_before_automated_or_resumed_execution(tmp_path, monkeypatch, intent, meta):
    monkeypatch.setattr(jobs.designs, '_root', lambda: tmp_path)
    monkeypatch.setattr(jobs, 'advance', lambda *a: pytest.fail('must not execute'))
    monkeypatch.setattr(jobs, '_advance_lifecycle', lambda *a: pytest.fail('must not execute lifecycle'))
    previous = dict(meta, status='queued', test_plan={'text':'请使用线上环境测试'})
    with jobs.designs._db() as db:
        jobs._schema(db)
        db.execute('insert into requirement_commands values(?,?,?,?,?,?,?)',
                   ('old', 'u', json.dumps(['p','app']), '42', intent, json.dumps(previous), 610))
        row = db.execute('select * from requirement_commands').fetchone()
    jobs._tick_claimed(row, 10, [], {'p':{'42':{'required_platforms':['ios']}}})
    with jobs.designs._db() as db:
        data, due = db.execute('select result,due from requirement_commands').fetchone()
    assert json.loads(data)['status'] == 'test_environment_mismatch'
    assert due == jobs.TERMINAL_DUE


def test_missing_receipt_does_not_release_remaining_tests_or_certify_qa(monkeypatch):
    from task_server.services import feishu_build_plan as builds, requirement_qa_report as reports
    from task_server.services import requirement_auto_smoke as smoke, ui_execution_service as ui
    key = 'uib_' + 'a' * 32
    build = dict(package='com.kfb.model', version_name='1', environment='qa', build_id='notice')
    attempt = dict(case_id='c', case_revision='r', status='passed', snapshot_id='s',
                   result={}, platform='android', attempt_no=1, job_id='job')
    batch = dict(owner_user_id='u', app_id=smoke.PHONE, ui_batch_id=key, status='passed', finished_ns=1,
                 selection=dict(runtime_environment='qa', expected_build=build, qa_environment_check_only=True),
                 snapshots=[dict(snapshot_id='s', metadata={})], case_attempts=[attempt], execution_settled=True)
    request = dict(cases=[dict(case_id='c', revision='r')])
    receipt = dict(test_environment='qa', auto_targets=[dict(batches=[key])])
    monkeypatch.setattr(ui, 'get_ui_batch', lambda actor, k:batch)
    def outcomes():
        phase = reports._phase('u', smoke.PHONE, 'android', dict(package=smoke.PHONE, version='1', id='notice'), batch, key)
        live = smoke.current_results(dict(user_id='u'), receipt)
        return builds._smoke_gate(batch, request), phase['status'], live['smoke_results'][key]
    assert outcomes() == ('smoke_blocked','unverified','unknown')
    attempt['result']['stdout'] = '只读核对当前安装版的接口、网页环境和登录状态\n已只读核验 QA 接口、网页环境及登录状态'
    assert outcomes() == ('continue','passed','passed')
    batch['selection']['runtime_environment'] = 'production'
    assert outcomes() == ('smoke_blocked','unverified','unknown')
    assert batch['status'] == 'passed'


def test_bad_scope_cannot_acquire_a_default_or_override_the_operator():
    from task_server.services import requirement_environment as env
    for scope in (False, 'qa', ['qa'], {'test_environment':None}):
        assert env.qa_blocker({'selection':scope}) == {'status':'test_environment_unconfirmed'}
    assert env.qa_blocker({'selection':{'test_environment':'production'}, 'test_environment':'qa'}) == {
        'status':'test_environment_unconfirmed'}


def test_only_the_operator_can_express_a_target():
    from task_server.services import requirement_environment as env
    story = '说明页展示生产环境'
    assert env.requested(command='帮我测一下 '+story, title=story) == 'qa'
    assert env.requested(command='帮我测一下 '+story+'，请在正式环境验证', title=story) == 'production'
    assert env.requested('测试环境：QA', command='请使用线上环境测试') is None
    assert env.requested('请勿使用线上环境') == 'qa'
    assert env.requested('线上环境与测试环境都需要验证') is None
    assert env.requested('不要切换到生产环境') == 'qa'
