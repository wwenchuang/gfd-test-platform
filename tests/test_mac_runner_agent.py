from types import SimpleNamespace

import pytest
from deploy import mac_runner_agent as agent


@pytest.mark.parametrize('platform', ['ios', 'android'])
def test_recovery_only_restarts_the_original_identity_and_volume(tmp_path, platform):
    directory, launcher = agent.SERVICES[platform]
    root = tmp_path / 'Applications' / directory
    root.mkdir(parents=True)
    (root / launcher).touch()
    env = root / 'runner.env'
    env.write_text(f'RUNNER_ID=mac-{platform}-local\nTOKEN=private-value\n')
    space = root / 'workspace' if platform == 'android' else tmp_path / 'midscene-runner'
    volume = tmp_path / 'disk'
    space.symlink_to(volume)
    with pytest.raises(ValueError):
        agent.plan(tmp_path, platform)
    volume.mkdir()
    plan = agent.plan(tmp_path, platform)
    assert plan['KeepAlive'] and plan['ThrottleInterval'] >= 60 and plan['RunAtLoad']
    assert 'private-value' not in str(plan)
    pins = plan['ProgramArguments'][-2:]
    space.unlink()
    space.mkdir()
    with pytest.raises(ValueError):
        agent.start(tmp_path, platform, pins)
    env.write_text('RUNNER_ID=another-runner')
    with pytest.raises(ValueError):
        agent.plan(tmp_path, platform)


def test_local_spool_stays_private_when_external_disk_inaccessible(tmp_path, monkeypatch):
    root = tmp_path / 'Applications/MidsceneAndroid'
    root.mkdir(parents=True)
    (root / 'run-android.py').touch()
    (root / 'runner.env').write_text('RUNNER_ID=mac-android-test\n')
    args = agent.plan(tmp_path, 'android', True)['ProgramArguments']
    assert args[-1] == '--local' and args[-3] == str(root / 'service-workspace')
    monkeypatch.setattr(agent.shutil, 'disk_usage', lambda path: type('Disk', (), {'free': 1024}))
    assert not agent.has_space(root)


@pytest.mark.parametrize('platform', ['android', 'ios'])
def test_local_recovery_keeps_exclusive_lock_and_rejects_low_space(monkeypatch, tmp_path, platform):
    import os
    import sys

    root = tmp_path / 'Applications' / agent.SERVICES[platform][0]
    workspace = root / 'service-workspace'
    workspace.mkdir(parents=True)
    runner_id = 'mac-' + platform + '-local'
    (root / 'runner.env').write_text(f'RUNNER_ID={runner_id}\nMIDSCENE_RUNNER_PLATFORM={platform}\n')
    (root / 'mac-midscene-runner.py').write_text("""
import os
from pathlib import Path
WORKSPACE = Path(os.environ['MIDSCENE_RUNNER_WORKSPACE'])
RUNNER_ID = os.environ['RUNNER_ID']
RUNNER_CAPABILITIES = {}
def workspace_is_writable(path):
    return path == WORKSPACE
def main():
    assert not workspace_is_writable(WORKSPACE)
    if os.environ['MIDSCENE_RUNNER_PLATFORM'] == 'android':
        assert RUNNER_CAPABILITIES['explicit_target_only'] and 'ANDROID_SERIAL' not in os.environ
""")
    monkeypatch.setattr(agent.os, 'environ', dict(os.environ, ANDROID_SERIAL='wrong-target'))
    monkeypatch.setitem(sys.modules, 'mac_phone_runner', None)
    disk = SimpleNamespace(free=5 * 1024**3 - 1)
    monkeypatch.setattr(agent.shutil, 'disk_usage', lambda path: disk)
    with (root / ('runner.lock' if platform == 'android' else 'preview.lock')).open('a') as lock:
        agent.fcntl.flock(lock, agent.fcntl.LOCK_EX | agent.fcntl.LOCK_NB)
        with pytest.raises(BlockingIOError):
            agent.serve_local(root, workspace, platform, runner_id)
    agent.serve_local(root, workspace, platform, runner_id)
    module = sys.modules['mac_phone_runner']
    # The same running agent resumes at the threshold and pauses again below it.
    disk.free += 1
    assert module.workspace_is_writable(workspace)
    assert not module.workspace_is_writable(tmp_path)
    disk.free = 8 * 1024**3
    assert module.workspace_is_writable(workspace)
    disk.free = 5 * 1024**3 - 1
    assert not module.workspace_is_writable(workspace)
