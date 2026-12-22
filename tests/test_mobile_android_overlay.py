import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import mobile_android_overlay as overlay


NOTICE = dict(url='https://www.pgyer.com/oY0S7Zg4', version='2.0.5',
              code='59', build='522', message_id='om_522')
JOB = dict(device_id='ecbfd645', target_package='com.kfb.model', release_install=NOTICE)
RUNNER = SimpleNamespace(resolve_adb_with_devices=lambda require_devices: ('adb', ['ecbfd645']))
OLD, NEW = '2026-11-28 14:16:20', '2026-11-30 09:47:57'
DIGEST = hashlib.sha256(b'APK bytes').hexdigest()


@pytest.fixture
def device(monkeypatch):
    calls = []
    state = dict(times=[OLD, NEW], manifest='59', downloaded=DIGEST, installed=DIGEST)
    def checked(cmd, timeout=180):
        calls.append(cmd)
        if '--output' in cmd:
            path = Path(cmd[cmd.index('--output') + 1])
            path.write_bytes(b'APK bytes')
            return json.dumps(dict(build='522', version='2.0.5', package='com.kfb.model',
                                   sha256=state['downloaded'], file=str(path)))
        if 'badging' in cmd:
            return "package: name='com.kfb.model' versionCode='%s' versionName='2.0.5'" % state['manifest']
        if 'get-state' in cmd:
            return 'device'
        if 'packages' in cmd:
            return 'package:com.kfb.model'
        if 'install' in cmd:
            return 'Success'
        if 'path' in cmd:
            return 'package:/data/app/a/base.apk'
        if 'sha256sum' in cmd:
            return state['installed'] + '  /data/app/a/base.apk'
        if 'dumpsys' in cmd:
            when = state['times'][int(any('install' in c for c in calls))]
            return f'Package [com.kfb.model]:\n  lastUpdateTime={when}\n  versionName=2.0.5\n  versionCode=59 targetSdk=35'
        pytest.fail(f'unexpected command {cmd}')
    monkeypatch.setattr(overlay.android_install_verify, 'checked', checked)
    monkeypatch.setattr(overlay, 'BUILD_522_SHA256', DIGEST)
    return calls, state


def test_overlay_reinstalls_same_version_and_reads_back_its_time_and_digest(device):
    calls, _ = device
    receipt = overlay.install(JOB, RUNNER)
    assert receipt['before_last_update_time'] == OLD and receipt['after_last_update_time'] == NEW
    assert receipt['verified'] and receipt['sha256'] == DIGEST
    assert receipt['code'] == '59' and receipt['message_id'] == 'om_522' and receipt['build'] == '522'
    official_page, = [cmd[cmd.index('--url') + 1] for cmd in calls if '--url' in cmd]
    assert official_page == 'https://www.pgyer.com/app/build/564c8b3246b741d74cd28fb5518ee7e9'
    install, = [cmd for cmd in calls if 'install' in cmd]
    assert install[:-1] == ['adb', '-s', 'ecbfd645', 'install', '-r', '--user', '0', '--pkg', 'com.kfb.model']
    assert all('uninstall' not in cmd and 'clear' not in cmd for cmd in calls)


@pytest.mark.parametrize('key,value', [('manifest', '60'), ('downloaded', 'a'*64)])
def test_preflight_rejects_mismatched_package_before_install(device, key, value):
    calls, state = device
    state[key] = value
    with pytest.raises(ValueError):
        overlay.install(JOB, RUNNER)
    assert not any('install' in cmd for cmd in calls)


@pytest.mark.parametrize('key,value', [('times', [OLD, OLD]), ('times', [NEW, OLD]),
                                       ('installed', 'a'*64)])
def test_stale_or_unverified_install_has_no_success_receipt(device, key, value):
    _, state = device
    state[key] = value
    with pytest.raises(ValueError):
        overlay.install(JOB, RUNNER)


def test_offline_device_cannot_be_substituted(device):
    calls, _ = device
    runner = SimpleNamespace(resolve_adb_with_devices=lambda require_devices: ('adb', ['other']))
    with pytest.raises(ValueError):
        overlay.install(JOB, runner)
    assert not calls

def test_mismatched_download_bytes_never_reach_install(device, monkeypatch):
    calls, state = device
    state['downloaded'] = 'b' * 64
    monkeypatch.setattr(overlay, 'BUILD_522_SHA256', state['downloaded'])
    with pytest.raises(ValueError, match='构建指纹'):
        overlay.install(JOB, RUNNER)
    assert not any('install' in cmd for cmd in calls)


def test_foreign_download_page_cannot_run_any_command(device):
    calls, _ = device
    job = dict(JOB, release_install=dict(NOTICE, url='https://other.example/oY0S7Zg4'))
    with pytest.raises(ValueError, match='蒲公英'):
        overlay.install(job, RUNNER)
    assert not calls


def test_p40_only_uses_selected_device(device):
    calls, _ = device
    serial = 'UQG0220513008845'
    runner = SimpleNamespace(resolve_adb_with_devices=lambda require_devices: ('adb', ['ecbfd645',serial]))
    result = overlay.install(dict(JOB,device_id=serial),runner)
    assert result['device'] == serial
    assert all(c[2] == serial for c in calls if c[0] == 'adb')
