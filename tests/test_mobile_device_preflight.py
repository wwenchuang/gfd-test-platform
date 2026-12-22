from unittest.mock import patch

from task_server.services import mobile_build_retest as release
from task_server.services import sonic_service


def test_sonic_unknown_is_not_busy_and_offline_is_distinct():
    for raw, expected in [('ONLINE', ''), ('DEBUGGING', 'device_busy'), ('TESTING', 'device_busy'),
                          ('DISCONNECTED', 'device_offline'), ('OFFLINE', 'device_offline'), ('OTHER', 'occupancy_unavailable')]:
        states = {'__source__': {'available': True}, 'd': sonic_service.normalize_sonic_device_status({'udId':'d', 'status':raw})}
        assert sonic_service.device_occupancy_blocker(states, 'd') == expected
    assert sonic_service.device_occupancy_blocker({}, 'd') == 'occupancy_unavailable'


def test_readonly_preflight_uses_bound_devices_and_separates_signals():
    _, android, _, _ = release.DEVICES['android']
    _, ios, _, _ = release.DEVICES['ios']
    with patch('task_server.services.ui_execution_contract.require_ui_actor') as access, \
         patch('task_server.services.ui_execution_contract.resolve_ui_target', side_effect=[
             {'ok': False, 'block_code':'runner_offline'}, {'ok': True}, {'ok':True}]) as resolve, \
         patch.object(sonic_service, 'sonic_list_device_statuses', return_value={
             '__source__':{'available':True}, android:{'usage_status':'idle'}, ios:{'usage_status':'unknown'}}) as lookup:
        result = release.device_preflight()
    access.assert_called_once_with(permission='ui.view', app_id=release.APP)
    assert [call.args[1]['device_id'] for call in resolve.call_args_list] == [android, ios, release.P40[1]]
    assert all(call.kwargs['permission'] == 'ui.view' for call in resolve.call_args_list)
    lookup.assert_called_once_with(force=True)
    assert [r['target_code'] for r in result['devices']] == ['runner_offline','','']
    assert [r['sonic_code'] for r in result['devices']] == ['', 'occupancy_unavailable','occupancy_unavailable']
    assert result['checked_at'] > 0
