"""Production UI batches wait on fresh power readings, without replaying work."""
from test_ui_batch_dispatch import dispatch_env, environment, create
from task_server.services import runner_service, ui_batch_dispatch as dispatch, job_service


def test_old_snapshot_is_only_for_display():
    previous = {'battery_level': 5, 'heartbeat_battery': 5}
    row = runner_service._merge_device_snapshot(previous, {'device_id':'iphone'})
    assert row['battery_level'] == 5 and 'heartbeat_battery' not in row
    for level in (0, 20, 21, 100):
        current = runner_service._merge_device_snapshot(previous, {'battery_level':level})
        assert current.get('heartbeat_battery') == level
    for level in (False, None, -1, 105, '9'):
        assert 'heartbeat_battery' not in runner_service._merge_device_snapshot(previous, {'battery_level':level})


def test_production_wait_and_build_change(dispatch_env):
    batch = create()
    attempt = batch['case_attempts'][0]
    devices = dispatch_env[0]['mac']['devices']
    devices[0]['heartbeat_battery'] = 20
    devices[1]['heartbeat_battery'] = 1
    batch['selection']['runtime_environment'] = 'qa'
    assert not dispatch._target_check(batch, attempt)
    batch['selection']['runtime_environment'] = 'production'
    assert dispatch._target_check(batch, attempt) == 'device_low_battery'
    devices[0]['heartbeat_battery'] = 21
    assert not dispatch._target_check(batch, attempt)
    devices[0]['installed_apps'][0]['version_code'] = '3'
    assert dispatch._target_check(batch, attempt) == 'app_version_changed'


def test_resume_same_job_after_recharge(dispatch_env):
    from test_ui_execution_service import request, ACTORS
    from task_server.services.ui_execution_service import create_ui_batch
    from task_server.services.operation_attribution import actor_context
    with actor_context(ACTORS['a']):
        batch = create_ui_batch(ACTORS['a'], {**request(), 'runtime_environment':'production'}, 'power')
    device = dispatch_env[0]['mac']['devices'][0]
    device['heartbeat_battery'] = 10
    bid = batch['ui_batch_id']
    blocked = dispatch.dispatch_ui_batch(bid)['case_attempts'][0]
    assert blocked['block_code'] == 'device_low_battery'
    device['heartbeat_battery'] = 33
    dispatch.dispatch_ui_batch(bid)
    job = job_service.get_job(blocked['dispatch_key'])
    assert dispatch.claim_ui_job(job)
    assert dispatch.claim_ui_job(job) is None
