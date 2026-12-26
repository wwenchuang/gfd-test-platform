import hashlib
import json

import pytest

from test_identity import identity_db, create_member, activate
from test_operation_http import operation_server, request as http_request

from task_server.services import ui_schedule_service as schedules
from task_server.services.operation_attribution import actor_context
from task_server.services.ui_execution_contract import AccessDenied

APP = 'com.kfb.model'
TARGET = {'platform': 'ios', 'runner_id': 'mac', 'device_id': 'phone'}
SOURCE = 'ios: {}\ntasks:\n- name: 目录\n  flow:\n  - aiTap: 目录\n'
REV = hashlib.sha256(SOURCE.encode()).hexdigest()
ACTOR = {'kind': 'user', 'username': 'tester', 'user_id': 'tester', 'display_name': '测试'}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    from task_server import identity
    from task_server.services import business_line_service, case_service, runner_service
    monkeypatch.setattr(schedules.clock, 'CONFIG_DIR', tmp_path)
    monkeypatch.setenv('TASK_UI_EXECUTION_DB', str(tmp_path/'ui.sqlite'))
    rows = [dict(case_id=n, filename=n+'.yaml', module='目录', sha256=REV, name=n)
            for n in ('active', 'deferred', 'incompatible')]
    rows[1]['deferred'] = '暂缓微信'
    manifest = tmp_path / 'baselines.json'
    manifest.write_text(json.dumps(rows))
    monkeypatch.setitem(schedules.MANIFESTS, 'ios', manifest)
    app = dict(package=APP, enabled=True, platform_mappings={'ios': 'com.example.ios'})
    monkeypatch.setattr(business_line_service, 'configured_test_applications', lambda: [app])
    monkeypatch.setattr(business_line_service, 'configured_test_application', lambda _: app)
    assets = [dict(case_id=r['case_id'], file=r['filename'], module=r['module'], app_package=APP,
                   task_name=r['name'], platform='ios', status='active') for r in rows]
    assets.append(dict(assets[0], case_id='outside_manifest'))
    monkeypatch.setattr(case_service, 'list_task_case_assets', lambda: assets)
    monkeypatch.setattr(case_service, 'task_case_yaml', lambda a: SOURCE if a['case_id'] != 'incompatible' else 'tasks: []')
    profile = {'user_id': 'tester', 'status': 'active', 'permissions': ['ui.view','ui.edit','ui.execute'],
               'scope': {'ui_apps': [APP]}}
    monkeypatch.setattr(identity, 'get_access_profile', lambda _: profile)
    runner = {'online': True, 'capabilities': dict(ui_execution_contract='ui-v1', ui_attempt_events=1,
              ui_private_reports=1, ui_process_stop_proof=1, ui_platforms=['ios'],
              ui_actions=['launch','aiTap','aiWaitFor','aiAssert']),
              'devices': [dict(TARGET, status='online', preflight_status='ready')]}
    monkeypatch.setattr(runner_service, 'list_runners', lambda: {'mac': runner})
    doc = schedules.seed_schedule('ios', '22:00', TARGET, rows)
    (tmp_path / 'enabled').touch()
    request = dict(time='06:11', target=TARGET, version=doc['version'], cases=[dict(case_id='active', revision=REV)])
    with actor_context(ACTOR):
        yield tmp_path, request, profile, rows


def test_config_roundtrip_and_stale_save(setup):
    path, request, _, rows = setup
    assert [r['case_id'] for r in schedules.schedule_options('ios', TARGET)['cases']] == ['active']
    saved = schedules.save_schedule('ios', request)
    assert saved['next_run_at'].endswith('+08:00')
    assert saved['version'] != request['version']
    assert saved['cases'][1]['deferred'] == '暂缓微信'
    assert [r['case_id'] for r in saved['cases']] == ['active', 'deferred']
    disk = json.loads((path/'ios.json').read_text())
    assert disk['time'] == '06:11' and disk['target'] == TARGET
    assert schedules.seed_schedule('ios', '22:00', TARGET, rows) == disk
    with pytest.raises(schedules.ScheduleError, match='version_conflict'):
        schedules.save_schedule('ios', request)


@pytest.mark.parametrize('changes', [
    {'cases': []}, {'time': '24:00'}, {'target': dict(TARGET, runner_id='other')},
    {'target': dict(TARGET, platform='android')},
    {'cases': [dict(case_id='active', revision='1'*64)]},
    {'cases': [dict(case_id='outside_manifest', revision=REV)]},
    {'cases': [dict(case_id='incompatible', revision=REV)]},
    {'cases': [dict(case_id='deferred', revision=REV)]},
])
def test_invalid_save_is_atomic(setup, changes):
    path, request, *_ = setup
    before = (path/'ios.json').read_bytes()
    with pytest.raises(schedules.ScheduleError):
        schedules.save_schedule('ios', {**request, **changes})
    assert (path/'ios.json').read_bytes() == before


def test_app_and_write_permissions_before_file_access(setup):
    path, request, profile, _ = setup
    (path/'ios.json').unlink()
    profile['scope']['ui_apps'] = []
    with pytest.raises(AccessDenied):
        schedules.list_schedules()
    profile['scope']['ui_apps'] = [APP]
    for permission in ('ui.edit', 'ui.execute'):
        profile['permissions'].remove(permission)
        with pytest.raises(AccessDenied):
            schedules.save_schedule('ios', request)
        profile['permissions'].append(permission)
    with pytest.raises(schedules.ScheduleError, match='schedule_unavailable'):
        schedules.save_schedule('ios', request)
    assert not (path/'ios.json').exists()


def test_installer_marker_required_before_schedules_are_active(setup):
    path, request, *_ = setup
    (path/'enabled').unlink()
    with pytest.raises(schedules.ScheduleError, match='schedule_inactive'):
        schedules.list_schedules()
    with pytest.raises(schedules.ScheduleError, match='schedule_inactive'):
        schedules.schedule_options('ios', TARGET)
    with pytest.raises(schedules.ScheduleError, match='schedule_inactive'):
        schedules.save_schedule('ios', request)


def test_http_read_parallel_save_and_readback(operation_server, identity_db, setup, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from task_server import auth
    server, _ = operation_server
    identity, store = identity_db
    monkeypatch.setattr(identity, 'get_access_profile', store.get_access_profile)
    monkeypatch.setenv('UI_SIMPLE_FLOW_ENABLED', '1')
    _, payload, _, rows = setup
    create_member(store, scope={'ui_apps': [APP]})
    activate(store)
    token = auth.create_session_token('member')
    schedules.seed_schedule('android', '05:00', dict(TARGET, platform='android'), rows[:1])
    url = '/api/ui-schedules'
    status, raw = http_request(server, 'GET', url, token)
    assert status == 200 and len(json.loads(raw)['schedules']) == 2
    status, raw = http_request(server, 'GET', url+'/ios/options?runner_id=mac&device_id=phone', token)
    assert status == 200 and [r['case_id'] for r in json.loads(raw)['cases']] == ['active']
    with ThreadPoolExecutor(max_workers=2) as pool:
        writes = list(pool.map(lambda t: http_request(server, 'POST', url+'/ios', token, dict(payload, time=t)),
                               ('06:11', '07:00')))
    assert sorted(status for status, _ in writes) == [200, 409]
    saved = next(json.loads(raw)['schedule'] for status, raw in writes if status == 200)
    status, raw = http_request(server, 'GET', url, token)
    assert status == 200 and json.loads(raw)['schedules'][1] == saved
    from task_server.services import runner_service, sonic_service
    runner_service.list_runners()['mac']['devices'][0]['installed_apps'] = [
        dict(package='com.example.ios', installed=True, version_name='1.0', version_code=1)]
    monkeypatch.setattr(sonic_service, 'sonic_list_device_statuses', lambda **kwargs: {
        '__source__': {'available': True}, 'phone': {'usage_status': 'idle'}})
    manual = {'version': saved['version'], 'request_id': 'http-manual'}
    # The saved production target must not run through a Runner unable to check the environment.
    blocked, response = http_request(server, 'POST', url+'/ios/run', token, manual)
    assert blocked == 409 and json.loads(response)['code'] == 'preflight_blocked'
    runner_service.list_runners()['mac']['capabilities']['mobile_environment_check'] = 1
    with ThreadPoolExecutor(max_workers=2) as pool:
        starts = list(pool.map(lambda _: http_request(server, 'POST', url+'/ios/run', token, manual), range(2)))
    assert [code for code, _ in starts] == [200, 200], starts
    receipts = [json.loads(raw) for _, raw in starts]
    assert receipts[0] == receipts[1] and receipts[0]['ok'] and receipts[0]['status'] == 'queued'
    assert receipts[0]['run_id'].startswith('manual-')


def test_seed_uses_published_task_name_when_manifest_only_has_generated_filename(setup):
    _, _, _, rows = setup
    row = {k: v for k, v in rows[0].items() if k != 'name'}
    from task_server.services import case_service
    assets = case_service.list_task_case_assets()
    assets[0]['task_name'] = '已发布目录验收'
    doc = schedules.seed_schedule('android', '05:00', dict(TARGET, platform='android'), [row])
    assert doc['cases'][0]['task_name'] == '已发布目录验收'


def test_manual_run_pins_saved_config_and_deduplicates(setup, monkeypatch):
    path, request, profile, _ = setup
    saved = schedules.save_schedule('ios', request)
    payload = {'version': saved['version'], 'request_id': 'test-request-1'}
    monkeypatch.setattr(schedules, 'preflight_ui_batch', lambda actor, req: {'ready': True})
    first = schedules.run_schedule('ios', payload)
    assert first['status'] == 'queued'
    snapshot = json.loads((path/'manual'/'ios'/(first['run_id']+'.queued')).read_text())
    assert snapshot['target'] == TARGET and snapshot['cases'] == saved['cases']
    assert schedules.run_schedule('ios', payload) == first
    with pytest.raises(schedules.ScheduleError, match='run_conflict'):
        schedules.run_schedule('ios', dict(payload, request_id='another'))
    with pytest.raises(schedules.ScheduleError, match='version_conflict'):
        schedules.run_schedule('ios', dict(payload, version='different'))
    for permission in ('ui.execute', 'ui.edit'):
        profile['permissions'].remove(permission)
        with pytest.raises(AccessDenied):
            schedules.run_schedule('ios', payload)
        profile['permissions'].append(permission)
    profile['scope']['ui_apps'] = []
    with pytest.raises(AccessDenied):
        schedules.run_schedule('ios', payload)

def test_manual_run_rejects_busy_and_offline_without_queue(setup, monkeypatch):
    from task_server.services import case_service, runner_service, job_service
    path, request, *_ = setup
    doc = schedules.save_schedule('ios', request)
    body = dict(version=doc['version'], request_id='manual-blocked')
    monkeypatch.setenv('UI_SIMPLE_FLOW_ENABLED', '1')
    monkeypatch.setattr(case_service, 'task_case_yaml', lambda asset: SOURCE + '# changed')
    monkeypatch.setattr(job_service, '_read_jobs_raw', lambda **kw: [dict(device_id='phone', status='running')])
    with pytest.raises(schedules.ScheduleError, match='device_busy'):
        schedules.run_schedule('ios', body)
    runner_service.list_runners()['mac']['online'] = False
    with pytest.raises(schedules.ScheduleError, match='device_unavailable'):
        schedules.run_schedule('ios', body)
    assert not (path/'manual').exists()


def test_new_run_uses_new_publication_and_preserves_deferred_rows(setup, monkeypatch):
    path, request, *_ = setup
    saved = schedules.save_schedule('ios', request)
    updated = SOURCE + '# new publication'
    revision = hashlib.sha256(updated.encode()).hexdigest()
    monkeypatch.setattr(schedules.case_service, 'task_case_yaml', lambda asset: updated)
    checks = []
    monkeypatch.setattr(schedules, 'preflight_ui_batch', lambda actor, req: checks.append(req) or {'ready': True})
    result = schedules.run_schedule('ios', dict(version=saved['version'], request_id='new'))
    snapshot = json.loads((path/'manual'/'ios'/(result['run_id']+'.queued')).read_text())
    assert checks[0]['cases'] == [dict(case_id='active', revision=revision)]
    assert snapshot['cases'][0]['revision'] == revision
    assert snapshot['cases'][1] == saved['cases'][1]
    assert json.loads((path/'ios.json').read_text()) == {k:v for k,v in saved.items() if k != 'next_run_at'}


def test_schedule_reads_only_latest_formal_run_and_links_its_failed_attempt(setup, monkeypatch):
    path, _, _, rows = setup
    schedules.seed_schedule('android', '05:00', dict(TARGET, platform='android'), rows[:1])
    history = path/'state'
    history.mkdir()
    monkeypatch.setitem(schedules.clock.LEGACY_STATE, 'android', history)
    monkeypatch.setitem(schedules.clock.LEGACY_STATE, 'ios', path/'empty')
    day = '2026-11-29'
    good = 'uib_'+'1'*32
    wrong = 'uib_'+'2'*32
    receipt = dict(date=day, owner_id='tester', final=True, status='finished_with_failures',
                   operate_at=day+'T05:00:00+08:00', finished_at=day+'T06:00:00+08:00',
                   batches={'smoke': good, 'remaining': wrong},
                   outcomes={'smoke': {'active': 'failed'}, 'remaining': {'old-case': 'failed'},
                             'previews': {'model-preview': 'passed'}, 'remaining_2': {'another-case': 'passed'}})
    (history/f'{day}.json').write_text(json.dumps(receipt))
    (history/'2026-11-28.json').write_text(json.dumps(dict(receipt, date='2026-11-28', status='passed')))
    (history/'manual-newer.json').write_text(json.dumps(dict(receipt, date='2026-11-30', manual_run_id='manual-newer')))
    seen = []

    def lookup(actor, identifier):
        seen.append(identifier)
        return dict(ui_batch_id=identifier, owner_user_id='tester', app_id=APP,
                    idempotency_key='daily-3d-'+day+('-smoke' if identifier == good else '-manual'),
                    snapshots=[dict(case_id='active', metadata={'task_name': '历史冻结的用例名'})],
                    case_attempts=[dict(case_id='active', attempt_id='original-attempt', attempt_no=1,
                                        status='failed', platform='android', finished_ns=1795900800000000000)])

    monkeypatch.setattr('task_server.services.ui_execution_service.get_ui_batch', lookup)
    android, ios = schedules.list_schedules()
    assert 'last_run' not in ios
    latest = android['last_run']
    assert latest['date'] == day and latest['state'] == 'failed'
    assert latest['counts'] == {'failed': 2, 'passed': 2}
    assert latest['batches'] == [{'label': '冒烟', 'batch_id': good}]
    assert latest['failures'] == [
        {'name': '历史冻结的用例名', 'status': 'failed', 'batch_id': good, 'attempt_id': 'original-attempt'},
        {'name': 'old-case', 'status': 'failed'},
    ]
    assert seen == [good, wrong]
    assert android['recent_runs'] == [
        {'date': day, 'state': 'failed'},
        {'date': '2026-11-28', 'state': 'passed'},
    ]
    assert schedules.schedule_run('android', day)['failures'][0]['attempt_id'] == 'original-attempt'
    (history/f'{day}.json').write_text(json.dumps(dict(receipt, owner_id='someone-else')))
    assert schedules.list_schedules()[0]['last_run'] == {'state': 'restricted'}
    assert schedules.list_schedules()[0]['recent_runs'] == [{'date': '2026-11-28', 'state': 'passed'}]
    with pytest.raises(schedules.ScheduleError, match='schedule_run_unavailable'):
        schedules.schedule_run('android', day)
    with pytest.raises(schedules.ScheduleError):
        schedules.schedule_run('android', '../2026-11-28')


def test_ios_preflight_block_is_visible_without_a_report_or_pass_count(setup, monkeypatch):
    path, _, _, rows = setup
    schedules.seed_schedule('android', '05:00', dict(TARGET, platform='android'), rows[:1])
    history = path/'state'
    history.mkdir()
    monkeypatch.setitem(schedules.clock.LEGACY_STATE, 'ios', history)
    monkeypatch.setitem(schedules.clock.LEGACY_STATE, 'android', path/'empty')
    day = '2026-11-29'
    (history/f'{day}.json').write_text(json.dumps(dict(date=day, owner_id='tester',
        final=True, status='iPhone 或用例预检未通过', batches={}, outcomes={})))
    latest = schedules.list_schedules()[1]['last_run']
    assert latest['state'] == 'blocked' and latest['counts'] == {}
    assert not latest['batches'] and not latest['failures']


@pytest.mark.parametrize('mode', ['blocked', 'mixed', 'wrong-owner', 'too-late', 'live'])
def test_ios_guards_reconcile_only_exact_formal_attempts(setup, monkeypatch, mode):
    path, _, _, rows = setup
    schedules.seed_schedule('android', '05:00', dict(TARGET, platform='android'), rows[:1])
    history = path/'state'
    history.mkdir()
    monkeypatch.setitem(schedules.clock.LEGACY_STATE, 'ios', history)
    monkeypatch.setitem(schedules.clock.LEGACY_STATE, 'android', path/'empty')
    day, bid = '2026-11-29', 'uib_'+'a'*32
    record = dict(date=day, owner_id='tester', final=mode != 'live', status='冒烟未达继续条件',
                  finished_at=day+'T23:00:00+08:00' if mode != 'live' else '',
                  batches={'冒烟': bid}, outcomes={'冒烟': {str(i):'failed' for i in range(3)}})
    (history/f'{day}.json').write_text(json.dumps(record))
    attempts = [dict(attempt_id=f'a{i}', attempt_no=1, case_id=str(i), platform='ios',
                     finished_ns=2000000000000000000 if mode == 'too-late' else 1795900800000000000,
                     started_ns=1, status='failed', result=r)
                for i, r in enumerate([{'business_executed': False},
                  {'stderr':'环境预检阻塞：iPhone 前台应用不匹配。业务冒烟未执行。'},
                  {'business_executed':mode == 'mixed'}])]
    batch = dict(ui_batch_id=bid, app_id=APP, owner_user_id='other' if mode == 'wrong-owner' else 'tester',
                 idempotency_key=f'ios-nightly-{day}-smoke', snapshots=[], case_attempts=attempts)
    monkeypatch.setattr('task_server.services.ui_execution_service.get_ui_batch', lambda *_:batch)
    ios = schedules.list_schedules()[1]
    run = ios['last_run']
    assert run == schedules.schedule_run('ios', day)
    assert ios['recent_runs'][0]['state'] == run['state']
    if mode in ('wrong-owner', 'too-late'):
        assert run['counts'] == {'failed': 3}
        assert all('attempt_id' not in f for f in run['failures'])
        return
    assert run['failures'][0]['raw_status'] == 'failed'
    assert run['failures'][0]['status'] == 'blocked'
    assert run['failures'][0]['attempt_id'] == 'a0'
    if mode == 'mixed':
        assert run['counts'] == {'failed':1, 'blocked':2}
        assert run['state'] == 'stopped' and '业务执行 0' not in run['reason']
    elif mode == 'live':
        assert run['state'] == 'running' and '未启动' not in run['reason']
    else:
        assert run['state'] == 'blocked' and run['counts'] == {'blocked':3}
        assert '预检受阻 3 次' in run['reason'] and '业务执行 0 条' in run['reason']
        assert '回归未启动' in run['reason']


@pytest.mark.parametrize('variant', ['missing-switches', 'with-steps', 'executed', 'unrelated', 'mixed'])
def test_nightly_preflight_does_not_count_as_business_failure_or_leak_runner_output(monkeypatch, variant):
    from task_server.services import ui_schedule_results as daily
    bid, day = 'uib_'+'e'*32, '2026-12-14'
    why = 'iOS 登录前未能回读正式环境：缺少测试或 H5 预发开关记录，需在 App 内复核环境'
    attempts = []
    outcomes = {}
    for index in range(3):
        case = 'c'+str(index)
        outcomes[case] = 'failed'
        reason = '临时记录勿显示' if variant == 'unrelated' else why
        result = {'stderr':'环境预检阻塞：'+reason+'。业务冒烟未执行。'}
        if variant == 'executed':
            result['business_executed'] = True
        if variant == 'mixed' and index == 1:
            result = {'stderr':'业务断言失败'}
        attempts.append(dict(case_id=case, attempt_id='attempt_'+str(index), attempt_no=1, finished_ns=1,
                             steps=[dict(status='failed' if variant=='with-steps' else 'pending')],
                             platform='ios', status='failed', result=result))
    batch = dict(ui_batch_id=bid, app_id=APP, owner_user_id='tester', idempotency_key=f'ios-nightly-{day}-smoke',
                 snapshots=[], case_attempts=attempts)
    monkeypatch.setattr(daily.ui_execution_service, 'get_ui_batch', lambda *_: batch)
    receipt = dict(date=day, owner_id='tester', final=True, status='冒烟未达继续条件',
                   finished_at=day+'T22:10:00+08:00', batches={'冒烟':bid}, outcomes={'冒烟':outcomes})
    run = daily._result('ios',receipt,APP)
    assert '临时记录勿显示' not in json.dumps(run, ensure_ascii=False)
    assert [x['attempt_id'] for x in run['failures']] == [x['attempt_id'] for x in attempts]
    assert all(x['status']=='failed' for x in attempts)
    if variant in ('with-steps','executed'):
        assert run['counts'] == {'failed':3}
    elif variant == 'mixed':
        assert run['counts'] == {'failed':1,'blocked':2}
        assert '业务执行 0' not in run['reason']
    else:
        assert run['state'] == 'blocked' and run['counts'] == {'blocked':3}
        assert '业务执行 0 条' in run['reason'] and '后续回归未启动' in run['reason']
        if variant == 'missing-switches':
            assert 'H5 预发' in run['reason']


def test_inspection_has_no_side_effects_and_rejects_stale_results(setup, monkeypatch):
    base, request, profile, _ = setup
    doc = schedules.save_schedule('ios', request)
    before = sorted(base.rglob('*'))
    checks = []
    monkeypatch.setattr(schedules, '_check_manual_selection', checks.append)
    check = schedules.inspect_schedule('ios',doc['version'])
    assert check == dict(platform='ios', version=doc['version'], ready=True, case_count=1, deferred_count=1)
    assert len(checks) == 1 and sorted(base.rglob('*')) == before
    with pytest.raises(schedules.ScheduleError, match='version_changed'):
        schedules.inspect_schedule('ios',request['version'])
    profile['permissions'].remove('ui.execute')
    with pytest.raises(AccessDenied):
        schedules.inspect_schedule('ios',doc['version'])
    assert len(checks) == 1


def test_selection_reason_hides_errors():
    from task_server.services.ui_schedule_results import _state
    assert 'D53' in _state({'selection_error': '用例与所选平台或文件不匹配：D53 资料'})[1]
    assert '资料' not in _state({'selection_error': '用例与所选平台或文件不匹配：D53 资料'})[1]
    assert 'secret' not in _state({'selection_error': 'secret'})[1]


def test_readiness_route(operation_server, identity_db, setup, monkeypatch):
    from task_server import auth
    server, _ = operation_server
    identity, store = identity_db
    monkeypatch.setattr(identity, 'get_access_profile', store.get_access_profile)
    monkeypatch.setenv('UI_SIMPLE_FLOW_ENABLED', '1')
    _, payload, _, _ = setup
    create_member(store, scope={'ui_apps': [APP]})
    activate(store)
    token = auth.create_session_token('member')
    monkeypatch.setattr(schedules, '_check_manual_selection', lambda doc: None)
    monkeypatch.setattr(schedules, 'latest_selection', lambda doc: doc)
    url = '/api/ui-schedules/ios/readiness?version=' + payload['version']
    status, data = http_request(server, 'GET', url, token)
    assert status == 200 and json.loads(data)['ready'] is True
