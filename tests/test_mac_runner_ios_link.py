"""Exercise the real admission checks without a device, network or paid run."""
import importlib.util
import plistlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import sys

import pytest

spec = importlib.util.spec_from_file_location('link_guard', Path('mac-midscene-runner.py'))
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)

PHONE = '00008110-ABCDEF'
GOOD = dict(ready=True, code='ready', reason='')
BAD = dict(ready=False, code='wda_unreachable', reason='offline')


@pytest.fixture
def device(monkeypatch):
    scopes = {('ios', PHONE, 'test'): 'old', ('ios', 'another', 'test'): 'keep'}
    monkeypatch.setitem(sys.modules, 'mobile_app_environment', SimpleNamespace(_verified_scopes=scopes))
    monkeypatch.setattr(r, 'IOS_WDA_AUTORECOVER', True)
    monkeypatch.setattr(r, 'IOS_WDA_DEVICE_IDS', {PHONE})
    monkeypatch.setattr(r, '_IOS_LINK_STATE', {})
    monkeypatch.setattr(r, '_IOS_READINESS_CACHE', {PHONE: (0, GOOD)})
    monkeypatch.setattr(r, '_IOS_METADATA_CACHE', {PHONE: (0, {})})
    return scopes


def test_parse_uses_only_unique_matching_phone(monkeypatch, device):
    def check(rows):
        monkeypatch.setattr(r.subprocess, 'check_output', lambda *a, **kw: plistlib.dumps(rows))
        return r.ios_usb_session(PHONE)
    other = {'USB Serial Number': 'other', 'sessionID': 900}
    own = {'kUSBSerialNumberString': '00008110abcdef', 'sessionID': 42}
    assert check([own, other]) == 42
    assert check([own, own]) is None
    assert check([other]) is None
    assert check([dict(own, sessionID=True)]) is None


def test_fast_replug_while_same_id_stays_connected_requires_new_samples(device):
    probe = Mock(return_value=GOOD)
    check = lambda stamp, now: r.ios_link_check(PHONE, stamp, probe, now)
    assert check(10, 0)['ready']
    assert not check(11, 1)['ready']
    assert list(device) == [('ios', 'another', 'test')]
    assert PHONE not in r._IOS_READINESS_CACHE and PHONE not in r._IOS_METADATA_CACHE
    assert not check(11, 16)['ready']
    assert not check(12, 28)['ready']
    assert not check(12, 55)['ready']
    assert check(12, 59)['ready']
    assert probe.call_args.kwargs == {'force': True}


def test_wda_error_is_propagated_for_idle_recovery_and_restarts_clock(device):
    probe = Mock(return_value=GOOD)
    assert r.ios_link_check(PHONE, 5, probe, 0)['ready']
    assert not r.ios_link_check(PHONE, None, probe, 8)['ready']
    assert not r.ios_link_check(PHONE, 6, probe, 9)['ready']
    probe.return_value = BAD
    assert r.ios_link_check(PHONE, 6, probe, 41) == BAD
    probe.return_value = GOOD
    assert not r.ios_link_check(PHONE, 6, probe, 42)['ready']
    assert r.ios_link_check(PHONE, 6, probe, 73)['ready']


def test_missing_probe_never_locks_unmonitored_device(device):
    assert r.ios_link_check(PHONE, None, lambda _: GOOD, 0) == GOOD
    assert len(device) == 2


def test_only_verified_setup_failure_is_reported_as_blocked(tmp_path, monkeypatch):
    from task_server.services.ui_business_outcome import is_preflight_blocked
    job = dict(ui_execution_contract='ui-v1', ui_batch_id='uib_abc', job_id='uib_abc_2_1',
               target_package='com.kfb.3d', device_id=PHONE, _ios_wda_port=1234)
    monkeypatch.setattr(r, 'RUNNER_PLATFORM', 'ios')
    monkeypatch.setattr(r, 'WORKSPACE', tmp_path)
    monkeypatch.setattr(r, 'execution_stop_confirmed', lambda jid: jid == job['job_id'])
    confirm = Mock(return_value=True)
    monkeypatch.setattr(r, 'ios_wda_setup_evidence', confirm)
    result = dict(status='failed', returncode=1, stdout='original', stderr='raw')
    assert r.ios_setup_receipt(job, result, tmp_path)
    assert result['status'] == 'failed'
    assert is_preflight_blocked({'result': result})
    assert 'raw' in result['stdout']
    assert result['business_executed'] is False
    assert confirm.call_args.args == (tmp_path, 1234)
    for changes, other in (({'job_id':'still-running'},{}),({'ui_batch_id':''},{}),({'target_package':'other'},{}),
                           ({},{'status':'cancelled'}), ({},{'returncode':-1}), ({},{'status':'passed'})):
        current = dict(status='failed',returncode=1,stderr='original')
        current.update(other)
        assert not r.ios_setup_receipt({**job, **changes}, current, tmp_path)
        assert current['stderr']=='original'
    confirm.return_value = False
    assert not r.ios_setup_receipt(job, dict(status='failed', returncode=1), tmp_path)


def test_unmanaged_phone_uses_previous_probe_without_touching_registry(device, monkeypatch):
    monkeypatch.setattr(r,'ios_usb_session',Mock(side_effect=AssertionError('unexpected device probe')))
    assert r.ios_checked_link('other',lambda _: GOOD)==GOOD


def test_usb_wait_cannot_claim_until_force_probe_passes(device, monkeypatch):
    monkeypatch.setattr(r, 'RUNNER_PLATFORM', 'ios')
    monkeypatch.setattr(r, 'IOS_EXECUTION_ENABLED', True)
    monkeypatch.setattr(r, 'ios_connected_device_ids', lambda: [PHONE])
    monkeypatch.setattr(r, 'ios_device_metadata', lambda device_id: dict(device_id=device_id))
    monkeypatch.setattr(r, 'ios_usb_session', Mock(side_effect=[12,13,13]))
    monkeypatch.setattr(r, 'ios_execution_readiness', Mock(return_value=GOOD))
    monkeypatch.setattr(r, '_IOS_WDA_RECOVERY', SimpleNamespace(prune=lambda _:None,tick=lambda dev,state:state))
    monkeypatch.setattr(r, 'time', SimpleNamespace(monotonic=Mock(side_effect=[0,1,32])))
    assert r.detect_devices()[0]['preflight_status']=='ready'
    assert r.detect_devices()[0]['preflight_status']=='blocked'
    assert r.detect_devices()[0]['preflight_status']=='ready'
    assert r.ios_execution_readiness.call_args.kwargs == {'force': True}


@pytest.mark.parametrize('wrapped', [False, True])
def test_private_report_write_timeout_falls_back_to_authenticated_chunks(tmp_path, monkeypatch, wrapped):
    path = tmp_path / 'report.html'
    path.write_bytes(b'case')
    job_id = 'uib_test_2_1'
    monkeypatch.setattr(r, '_UI_DELIVERIES', {job_id: dict(runner_id='runner',device_id=PHONE,ui_claim_token='test')})
    monkeypatch.setattr(r, 'SERVER', 'https://test.invalid')
    error = TimeoutError('The write operation timed out')
    monkeypatch.setattr(r.urllib.request,'urlopen',Mock(side_effect=r.urllib.error.URLError(error) if wrapped else error))
    http = Mock(side_effect=[{'ok':True},{'ok':True, 'url':'artifact'}])
    monkeypatch.setattr(r,'http_json',http)
    assert r.http_upload_report(path,path.name,job_id)=='artifact'
    assert [call.args[1] for call in http.call_args_list]==['/api/report/chunk','/api/report/chunk-finish']
    for call in http.call_args_list:
        assert call.args[2]['job_id']==job_id and call.args[2]['ui_claim_token']=='test'
    with pytest.raises((TimeoutError, r.urllib.error.URLError)):
        r.http_upload_report(path,path.name)
    assert http.call_count==2


def test_private_report_never_falls_back_after_auth_failure_or_uncertain_read(tmp_path, monkeypatch):
    path = tmp_path / 'report.html'
    path.write_bytes(b'case')
    job_id = 'uib_test_2_1'
    monkeypatch.setattr(r, '_UI_DELIVERIES', {job_id: dict(runner_id='runner',device_id=PHONE,ui_claim_token='test')})
    monkeypatch.setattr(r, 'SERVER', 'https://test.invalid')
    http = Mock()
    monkeypatch.setattr(r,'http_json',http)
    for error in [TimeoutError('The read operation timed out'),r.urllib.error.HTTPError('url',403,'Forbidden',{},None)]:
        monkeypatch.setattr(r.urllib.request,'urlopen',Mock(side_effect=error))
        with pytest.raises(type(error)):
            r.http_upload_report(path,path.name,job_id)
    http.assert_not_called()


@pytest.mark.parametrize('failure', [False,True])
def test_private_upload_progress_stops_before_report_callback(monkeypatch, tmp_path, failure):
    from test_ui_runner_events import job
    runner = r
    monkeypatch.setattr(runner, "_UI_DELIVERIES", {})
    import threading
    runner.initialize_ui_delivery(job(runner))
    path = tmp_path/'slow.html'
    path.write_text('report')
    seen = threading.Event()
    events = []
    def send(method, url, body, **options):
        assert body['ui_claim_token'] == 'secret'
        events.append((url.split('/')[-1],body['ui_event_sequence']))
        seen.set()
        return {'ok':True}
    def upload(*args, **kwargs):
        assert seen.wait(1)
        if failure:
            raise TimeoutError('timeout')
        return 'url'
    monkeypatch.setattr(runner,'http_json_retry',send)
    monkeypatch.setattr(runner,'http_upload_report',upload)
    monkeypatch.setattr(runner,'UPLOAD_PROGRESS_INTERVAL',0.01)
    result = runner.upload_report_before_result('uib_test_1_1',path,'slow.html')
    assert result == (('','timeout') if failure else ('url',''))
    assert events[0] == ('progress',1)
    assert events[-1][0] == ('progress' if failure else 'report-ready')
    assert not any(t.name=='upload-progress-uib_test_1_1' for t in threading.enumerate())
