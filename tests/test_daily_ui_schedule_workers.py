"""Exercise the schedule workers with dated snapshots, without submitting device jobs."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ANDROID = ROOT / 'deploy/3d-daily/run.py'
IOS = ROOT / 'deploy/3d-ios-nightly/nightly.py'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def daily():
    return load('daily_test', ANDROID)


def test_selected_stages_preserve_print_and_admission(daily):
    rows = json.loads(daily.MANIFEST.read_text())
    chosen = [r for r in rows if r['filename'] in (*daily.MODEL_FUNCTIONS, daily.DRAGON)]
    groups = daily.plan(chosen, selected=True)
    assert [(name, len(group)) for name, group in groups] == [('smoke', 3), ('previews', 4), ('dragon', 1)]
    assert {r['case_id'] for _, group in groups for r in group} == {r['case_id'] for r in chosen}
    dragon = groups[-1][1]
    assert daily.plan(dragon, selected=True) == [('dragon', dragon)]


@pytest.mark.parametrize('platform', ['android', 'ios'])
@pytest.mark.parametrize('manual', [False, True])
@pytest.mark.parametrize('power_delay', [False, True])
def test_worker_dispatches_dated_snapshot_and_pinned_selection_once(daily, tmp_path, monkeypatch, platform, manual, power_delay):
    from task_server.services import ui_execution_contract, ui_execution_service, ui_execution_store

    from task_server.services import ui_schedule_service
    monkeypatch.setattr(ui_schedule_service, 'schedule_device_busy', lambda phone: False)
    worker = daily if platform == 'android' else load('nightly_test', IOS)
    common = daily if platform == 'android' else worker.daily
    chosen = {'case_id': 'a', 'task_name': '收藏', 'filename': 'favorite.yaml',
              'module': '3D打印基线', 'revision': 'b' * 64}
    rows = [chosen, dict(chosen, case_id='b', task_name='详情', filename='detail.yaml')]
    if platform == 'ios':
        rows.append(dict(chosen, case_id='c', task_name='关节龙打印', filename='关节龙打印.yaml', deferred='暂缓'))
    target = {'platform': platform, 'runner_id': 'my-runner', 'device_id': 'my-phone'}
    snapshot = tmp_path / 'snapshot.json'
    manual_id = 'manual-' + 'a' * 32
    extra = dict(manual_run_id=manual_id, requested_by='tester', started_at='2026-11-25T23:58:21+08:00') if manual else {}
    snapshot.write_text(json.dumps(dict(platform=platform, target=target, version='selected-version', **extra,
                                        scheduled_date='2026-11-25', time='23:58', cases=rows)))
    monkeypatch.setenv('MIDSCENE_UI_SCHEDULE_SNAPSHOT', str(snapshot))
    monkeypatch.setattr(worker, 'STATE', tmp_path)
    clock = daily.datetime.fromisoformat('2026-11-26T00:01:00+08:00')
    monkeypatch.setattr(common, 'now', lambda: clock)
    monkeypatch.setattr(common, 'trusted_actor', lambda: {'kind': 'user', 'user_id': 'owner'})
    monkeypatch.setattr(common, 'daily_sender', lambda: lambda card: {'code': 0})
    monkeypatch.setattr(common, 'validate_published', lambda rows: None)
    services = ui_execution_service if platform == 'android' else worker
    auth = ui_execution_contract if platform == 'android' else worker
    monkeypatch.setattr(auth, 'require_ui_actor', lambda **kw: None)
    monkeypatch.setattr(ui_execution_service, '_require_ui_admission', lambda: None)
    monkeypatch.setattr(ui_execution_store.UiExecutionStore, '__init__', lambda self: None)
    monkeypatch.setattr(ui_execution_store.UiExecutionStore, 'find_idempotent', lambda *_: None)
    monkeypatch.setattr(common, 'phone_target', lambda expected, **kwargs: target if expected == target else None)
    submissions = []

    def create(actor, request, key):
        assert (manual_id if manual else '2026-11-25') in key
        submissions.append(request)
        return {'ui_batch_id': 'batch'}
    monkeypatch.setattr(services, 'create_ui_batch', create)
    checked = []
    waits = []
    monkeypatch.setattr(common.time, 'sleep', waits.append)
    def preflight(actor, request):
        checked.append(dict(request))
        if power_delay and not manual and len(checked) == 1:
            return {'ready':False, 'blockers':[{'code':'device_low_battery'}]}
        return {'ready': True}
    monkeypatch.setattr(services, 'preflight_ui_batch', preflight)
    monkeypatch.setattr(common, 'watch', lambda *args, **kwargs: [
        dict(case_id=r['case_id'], case_revision=r['revision'], status='passed', attempt_no=1)
        for r in submissions[-1]['cases']])
    monkeypatch.setattr(sys, 'argv', ['worker.py', '--run' if platform == 'android' else 'run'])
    worker.main()
    worker.main()
    assert len(submissions) == 1
    assert waits == ([10] if power_delay and not manual else [])
    assert checked == submissions * (1 + len(waits))
    assert submissions[0].get('runtime_environment') == 'production'
    assert submissions[0]['targets'] == [target]
    assert submissions[0]['cases'] == [{'case_id': r['case_id'], 'revision': r['revision']} for r in rows[:2]]
    record = json.loads((tmp_path / ((manual_id if manual else '2026-11-25') + '.json')).read_text())
    assert record['final'] and record['schedule_version'] == 'selected-version'
    assert record['target'] == target
    assert record['operate_at'] == extra.get('started_at', '2026-11-25T23:58:00+08:00')
    if manual:
        assert not (tmp_path / '2026-11-25.json').exists()
    assert not (tmp_path / '2026-11-26.json').exists()


def test_exact_android_target_uses_selected_device_occupancy(daily, tmp_path, monkeypatch):
    from task_server.services import job_service, sonic_service, ui_execution_catalog
    monkeypatch.setenv('TASK_UI_EXECUTION_DB', str(tmp_path / 'ui.sqlite'))
    chosen = {'platform': 'android', 'runner_id': 'r2', 'device_id': 'another-phone'}
    rows = [dict(target=chosen, connection_status='ready')]
    monkeypatch.setattr(ui_execution_catalog, 'get_ui_devices', lambda *_: {'devices': rows})
    monkeypatch.setattr(sonic_service, 'sonic_list_device_statuses', lambda **_: {
        '__source__': {'available': True}, chosen['device_id']: {'usage_status': 'idle'}})
    jobs = []
    monkeypatch.setattr(job_service, '_read_jobs_raw', lambda **_: jobs)
    assert daily.phone_target(chosen) == chosen
    assert daily.phone_target(dict(chosen, runner_id='another-runner')) is None
    jobs.append(dict(deviceId='another-phone', state='running'))
    assert daily.phone_target(chosen) is None


def test_snapshot_resume_reuses_only_matching_batch(daily):
    from task_server.services import ui_execution_service
    target = {'platform': 'android', 'runner_id': 'r1', 'device_id': 'my-device'}
    row = {'case_id': 'one', 'sha256': 'a' * 64}
    request = daily.batch_request(target, [row])
    prior = {'ui_batch_id': 'prior', 'request_hash': ui_execution_service._request_hash(
        ui_execution_service._normalize_request(request))}
    record = {'target': target, 'schedule_digest': 'immutable'}
    assert daily.resume_batch(prior, record, [row]) == 'prior'
    legacy = {k: v for k, v in request.items() if k != 'runtime_environment'}
    for changed in [legacy, dict(request, runtime_environment='qa'),
                    daily.batch_request(dict(target, runner_id='r2'), [row]),
                    daily.batch_request(target, [dict(row, sha256='b' * 64)])]:
        wrong_hash = ui_execution_service._request_hash(ui_execution_service._normalize_request(changed))
        with pytest.raises(ValueError, match='scheduled_batch_conflict'):
            daily.resume_batch(dict(prior, request_hash=wrong_hash), record, [row])


@pytest.mark.parametrize('usage,code', [('testing','device_busy'),(None,'occupancy_unavailable'),('unknown','occupancy_unavailable')])
def test_phone_blockers_are_distinct(daily, monkeypatch, usage, code):
    from task_server.services import sonic_service, ui_execution_catalog
    chosen = {'platform':'android','runner_id':'r','device_id':'p'}
    monkeypatch.setattr(ui_execution_catalog, 'get_ui_devices', lambda *_: {
        'devices':[dict(target=chosen, connection_status='ready')]})
    monkeypatch.setattr(sonic_service, 'sonic_list_device_statuses', lambda **_: {
        '__source__':{'available': usage is not None},'p':{'usage_status': usage}})
    receipt = {}
    assert daily.phone_target(chosen, record=receipt) is None
    assert receipt['blockers'] == [code]


def test_bounded_preflight_refresh(daily, monkeypatch):
    clock = daily.now()
    waits = []
    monkeypatch.setattr(daily, 'now', lambda: clock + daily.timedelta(seconds=sum(waits)))
    monkeypatch.setattr(daily.time, 'sleep', waits.append)
    for code in ['device_not_ready', 'device_low_battery', 'runner_offline']:
        attempts = []
        def probe():
            attempts.append(1)
            return {'ready': len(attempts) == 2, 'blockers': [{'code':code}]}
        assert daily.refresh_preflight(probe, clock + daily.timedelta(minutes=10))['ready']
        assert len(attempts) == 2
    assert waits == [10, 10, 10]
    for blockers in [[], [{'code':'app_version_changed'}, {'code':'device_offline'}]]:
        failed = {'ready':False, 'blockers':blockers}
        assert daily.refresh_preflight(lambda: failed, clock + daily.timedelta(minutes=10)) is failed
        assert len(waits) == 3
    unavailable = {'ready':False, 'blockers':[{'code':'device_offline'}]}
    assert not daily.refresh_preflight(lambda: unavailable, clock + daily.timedelta(seconds=42))['ready']
    assert sum(waits) <= 42
    assert daily.refresh_preflight(lambda: pytest.fail('outside window'), clock) is None


def _late(row, **changes):
    return dict(dict(case_id=row['case_id'], case_revision=row['sha256'], attempt_no=1,
                     status='interrupted', block_code='execution_ack_lost',
                     stop_confirmed=1, stop_pending=False, job_sync_pending=0, execution_settled=True,
                     job_id='uib_original_1_1', started_ns=1, finished_ns=2), **changes)


@pytest.mark.parametrize('pending', [True, False])
def test_daily_keeps_unclaimed_in_original_batch_until_ack_settles(daily, monkeypatch, pending):
    from task_server.services import ui_execution_service as svc
    rows = [dict(case_id=str(n), sha256='a'*64, filename=f'{n}.yaml') for n in (1, 2)]
    stopped = _late(rows[0])
    waiting = _late(rows[0], stop_confirmed=0, execution_settled=False, stop_pending=True, finished_ns=0)
    queued = dict(case_id='2', case_revision='a'*64, attempt_no=1, status='queued')
    batches = [dict(execution_settled=False, case_attempts=[waiting if pending else stopped, queued]),
               dict(execution_settled=True, case_attempts=[dict(stopped,job_sync_pending=1),dict(queued,status='passed')]),
               dict(execution_settled=True, case_attempts=[stopped,dict(queued,status='passed')])]
    def read(actor, bid):
        assert bid == 'original'
        return batches.pop(0)
    monkeypatch.setattr(svc,'get_ui_batch',read)
    monkeypatch.setattr(daily.time,'sleep',lambda _: None)
    monkeypatch.setattr(daily,'discard_unclaimed',lambda *_: pytest.fail('lost the queue'))
    result = daily.watch('original',daily.now()+daily.timedelta(minutes=5),resume_group=rows)
    assert not batches and daily.settled_nonprinting_stage(rows,result)


@pytest.mark.parametrize('bad', [dict(block_code='execution_connection_lost'),dict(status='cancelled'),
                                 dict(case_revision='wrong'),dict(attempt_no=2)])
def test_daily_rejects_other_stop_causes(daily,monkeypatch,bad):
    from task_server.services import ui_execution_service as svc
    row = dict(case_id='1',sha256='b'*64,filename='a.yaml')
    attempt = _late(row,**bad)
    discarded = []
    monkeypatch.setattr(svc,'get_ui_batch',lambda *_: dict(execution_settled=False,case_attempts=[attempt]))
    monkeypatch.setattr(daily,'discard_unclaimed',discarded.append)
    monkeypatch.setattr(daily.time,'sleep',lambda _:pytest.fail('unexpected wait'))
    daily.watch('original',daily.now()+daily.timedelta(minutes=5),resume_group=[row])
    assert discarded == ['original']


def test_daily_continues_previews_without_replaying_or_printing(daily,tmp_path,monkeypatch):
    from task_server.services import ui_execution_store, ui_execution_service as svc,ui_schedule_results as results
    target = dict(platform='android',runner_id='runner',device_id='phone')
    phases = [(key,[dict(case_id=key,sha256='a'*64,filename=filename)]) for key,filename in
              [('smoke',daily.SMOKE[0]),('remaining','a.yaml'),('previews',daily.MODEL_FUNCTIONS[0]),('dragon',daily.DRAGON)]]
    record = dict(date='2026-12-29',schedule_digest='pinned',owner_id='owner',target=target,batches={})
    seen = []
    monkeypatch.setattr(ui_execution_store.UiExecutionStore,'__init__',lambda *_:None)
    monkeypatch.setattr(ui_execution_store.UiExecutionStore,'find_idempotent',lambda self,owner,key:
                        {'ui_batch_id':key.split('-')[-1]} if not key.endswith('dragon') else None)
    monkeypatch.setattr(daily,'resume_batch',lambda prev,*_:prev['ui_batch_id'])
    monkeypatch.setattr(svc,'create_ui_batch',lambda *_:pytest.fail('duplicate or physical print'))
    def watch(bid,deadline,**kw):
        seen.append(bid)
        row = dict(phases)[bid][0]
        if bid == 'remaining':
            assert kw['resume_group']==[row]
            return [_late(row)]
        assert bid != 'smoke' or not kw.get('resume_group')
        return [_late(row,status='passed')]
    monkeypatch.setattr(daily,'watch',watch)
    for _ in range(2):
        status = daily.run_stages(record,tmp_path/'r.json',phases,daily.now()+daily.timedelta(hours=1))
        assert status=='skipped_print_after_interrupt'
    assert seen==['smoke','remaining','previews']*2
    assert record['outcomes']['remaining']=={'remaining':'interrupted'}
    assert results._state(dict(record,status=status,final=True))[0]=='stopped'
    assert '中断' in results._state(dict(record,status=status,final=True))[1]


def test_ios_confirmed_interruption_remains_visible(monkeypatch,tmp_path):
    worker=load('nightly_ack',IOS)
    row = dict(case_id='1',sha256='a'*64,filename='iOS-日常-D60.yaml')
    record = dict(date='2026-12-29',owner_id='owner',schedule_digest='digest',batches={},outcomes={})
    monkeypatch.setattr(worker,'UiExecutionStore',lambda: type('Store',(),{'find_idempotent':lambda *_: {'ui_batch_id':'old'}})())
    monkeypatch.setattr(worker.daily,'resume_batch',lambda *_:'old')
    def watch(bid,deadline,**kw):
        assert kw['resume_group']==[row]
        return [_late(row)]
    monkeypatch.setattr(worker.daily,'watch',watch)
    assert worker.dispatch(record,tmp_path/'r.json','功能回归',[row],worker.daily.now()) is None
    assert worker.daily.has_interruptions(record)


def test_late_stop_wait_has_deadline_and_does_not_confirm(daily,monkeypatch):
    from task_server.services import ui_execution_service as svc
    row = dict(case_id='1',sha256='a'*64,filename='a.yaml')
    waiting = _late(row,stop_confirmed=0,execution_settled=False,stop_pending=True)
    discarded = []
    times = iter([0,1,121])
    monkeypatch.setattr(svc,'get_ui_batch',lambda *_:dict(execution_settled=False,case_attempts=[waiting]))
    monkeypatch.setattr(daily,'discard_unclaimed',discarded.append)
    monkeypatch.setattr(daily.time,'sleep',lambda _:None)
    monkeypatch.setattr(daily.time,'monotonic',lambda:next(times))
    assert daily.watch('old',daily.now()+daily.timedelta(hours=1),resume_group=[row])==[waiting]
    assert discarded==['old'] and not daily.settled_nonprinting_stage([row],[waiting])


def test_ack_recovery_excludes_smoke_manual_and_print(daily):
    r = dict(schedule_digest='v')
    for label in ['dragon','smoke','冒烟','unknown']:
        assert not daily.scheduled_group(r,['item'],label)
    for label in ['remaining','remaining_2','previews','功能回归']:
        assert not daily.scheduled_group(dict(r,manual_run_id='manual'),['item'],label)
        assert daily.scheduled_group(r,['item'],label)==['item']


def test_interruption_card_does_not_hide_failures_or_mark_missing_as_interrupted():
    from task_server.services.ui_regression_card import regression_card
    from task_server.services.ui_schedule_results import _state
    record=dict(final=True,status='finished_with_interruptions',
                outcomes={'remaining':{'a':'failed','b':'interrupted','c':'passed'}})
    rows=[dict(case_id=k,filename=k+'.yaml') for k in 'abcd']
    body=json.dumps(regression_card(record,rows,'android','存在中断',''),ensure_ascii=False)
    for phrase in ['失败 1','中断 1','中断用例　b','未完成 1','通过 1']:
        assert phrase in body
    assert '全部通过' not in body
    assert _state(record)[0]=='stopped'
