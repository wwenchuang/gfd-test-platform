from unittest.mock import patch

from task_server.services import mobile_build_retest as release
from task_server.services import sonic_service


def test_default_installed_build_requires_fresh_qa_and_keeps_explicit_action_separate(tmp_path, monkeypatch):
    import sqlite3
    database = tmp_path/'notices.db'
    with sqlite3.connect(database) as db:
        db.executescript("""
            CREATE TABLE mobile_build_notices(message_id, platform, version, code);
            CREATE TABLE mobile_build_evidence(message_id, device, installation);
            INSERT INTO mobile_build_notices VALUES ('om_123','ios','1.0','2');
            INSERT INTO mobile_build_evidence VALUES ('om_123','iPhone 13','covered');
        """)
    monkeypatch.setattr(release.groups, 'DATABASE', database)
    monkeypatch.setattr(release, 'require_ui_actor', lambda *a, **kw: {'user_id':'local'})
    monkeypatch.setattr(release, 'freeze_script_plan', lambda *args: args[-1](None))
    requests = []
    def create(actor, body, key):
        requests.append((body, key))
        return {'ui_batch_id': 'test'}
    monkeypatch.setattr(release.execution, 'create_ui_batch', create)
    release.submit('om_123')
    release.submit('om_123','production','a'*32)
    assert requests[0][0]['runtime_environment'] == 'qa'
    assert requests[0][1] != 'installed-smoke-v1.om_123'
    assert requests[1][0]['runtime_environment'] == 'production'
    assert requests[1][1] == release.key('om_123','production','a'*32)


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


def test_explicit_installed_build_retest_rechecks_even_same_build_and_target():
    from task_server.services.ui_batch_dispatch import _environment_delivery
    batch = dict(owner_user_id='u', app_id=release.APP, ui_batch_id='current',
                 selection=dict(expected_build=dict(environment='installed', build_id='om_current')))
    for requested in ('qa', 'production', 'h5_pre'):
        assert _environment_delivery(batch, {'metadata': {}}, requested) == {'runtime_environment':requested}
