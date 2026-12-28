import importlib.util
import json
import sys
from pathlib import Path


spec = importlib.util.spec_from_file_location('mac_progress_runner', Path(__file__).parents[1] / 'mac-midscene-runner.py')
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


def test_failed_cli_keeps_final_step_state_and_does_not_log_protocol_frames(tmp_path, monkeypatch):
    snapshots = [
        {'version': 1, 'tasks': [{'name': 'navigation', 'status': status,
          'current_step': 1, 'total_steps': 3,
          'steps': [{'label': 'launch'}, {'label': 'assert'}, {'label': 'tap'}]}]}
        for status in ('running', 'failed')
    ]
    output = '\n'.join('MIDSCENE_PLATFORM_PROGRESS ' + json.dumps(s) for s in snapshots)
    command = [sys.executable, '-c', 'import sys; print(' + repr(output) + '); print("assertion failed"); sys.exit(1)']
    sent = []
    monkeypatch.setattr(runner, 'RUNNER_PLATFORM', 'ios')
    monkeypatch.setattr(runner, 'resolve_command', lambda *args: sys.executable)
    monkeypatch.setattr(runner, 'execution_command', lambda *args: command)
    monkeypatch.setattr(runner, 'post_job_progress', lambda job, body: sent.append(body))
    (tmp_path / 'case.yaml').write_text('ios: {}\ntasks: []\n')
    result = runner.execute_midscene('job', tmp_path, tmp_path / 'case.yaml', ['navigation'], 'iphone')
    assert result['status'] == 'failed'
    assert sent[-1]['execution_progress'] == snapshots[-1]
    assert 'MIDSCENE_PLATFORM_PROGRESS' not in result['stdout']
    assert 'assertion failed' in result['stdout']


def test_observer_is_scoped_to_cli_and_preserves_original_node_options(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, 'midscene_env', lambda _: {'NODE_OPTIONS': '--trace-warnings'})
    env = runner.progress_observer_env(tmp_path, 'iphone')
    assert env['NODE_OPTIONS'].startswith('--trace-warnings --require ')
    assert (tmp_path / 'runner-progress-observer.cjs').is_file()


def test_preflight_reports_before_smoke_and_honors_terminal_job(monkeypatch, tmp_path):
    import threading
    from unittest.mock import Mock
    import mobile_app_environment as app_env

    received = threading.Event()
    job = {'job_id': 'environment-test', 'device_id': 'iphone',
           'target_package': 'com.kfb.3d', 'runtime_environment': 'qa'}
    sent = []
    def send(method, path, data, timeout):
        sent.append((path, data))
        received.set()
        return {'ignored': 'terminal_job'}
    def verify(device, target, record):
        assert received.wait(2)
    monkeypatch.setattr(runner, 'http_json', send)
    monkeypatch.setattr(runner, 'WORKSPACE', tmp_path)
    monkeypatch.setattr(app_env, 'verify', verify)
    result = runner.verify_job_environment(job, Mock())
    assert sent[0][0] == '/api/runner/jobs/environment-test/progress'
    assert sent[0][1]['current_task_name'] == '环境核验'
    assert result['status'] == 'failed' and '已终止' in result['stderr']
    assert '_verified_environment' not in job
