"""Offline Midscene CLI startup receipts. No phone or WDA is involved."""
import json
from pathlib import Path
import runpy

import pytest

startup_blocked = runpy.run_path(str(Path(__file__).resolve().parents[1] /
    'deploy/3d-daily/runner/wda_receipt.py'))['startup_blocked']
PORT = 53787
ADDRESS = f'127.0.0.1:{PORT}'
DOWN = f'Error: WebDriverAgent is not running on {ADDRESS}. Please start WebDriverAgent manually:'
START = 'Error: Failed to start WebDriverAgent: ' + DOWN
ERROR = 'Unable to connect to iOS device pending-connection: ' + START
RUN = '25afb623-0933-4772-9042-f7bfc0eca166'


def receipt(root, change=''):
    run = root / 'midscene_run'
    output, report, logs = (run / name for name in ('output', 'report', 'log'))
    for directory in (output, report, logs):
        directory.mkdir(parents=True)
    script = root / 'demo.yaml'
    script.write_text('tasks:\n- name: D27 姓名牌编辑\n  flow:\n  - launch: com.kfb.3d\nios:\n'
                      f'  wdaHost: 127.0.0.1\n  wdaPort: {PORT}\n')
    sub = dict(attempt=1, success=False, resultType='failed', report='../report/demo.html', error=ERROR)
    row = dict(script='../../demo.yaml', attempts=[sub], **{k:v for k,v in sub.items() if k != 'attempt'})
    summary = dict(summary=dict(total=1, successful=0, failed=1, partialFailed=0, notExecuted=0), results=[row])
    case = dict(name='D27 姓名牌编辑', status='not-run', notRunReason='document-start-failed', attempts=[])
    host = dict(phase='setup', error=dict(name='Error', message=ERROR))
    doc = dict(sourcePath=str(script), documentRunId=RUN, status='failed', cases=[case], hostErrors=[host],
               beforeAll=[], afterAll=[], attemptIndex=0)
    project = dict(platform='ios', status='failed', retry=0, documents=[doc])
    data = dict(kind='test-runner', runId=RUN, status='failed', projects=[project],
                metrics=dict(modelCallCount=0), summary=dict(total=1, passed=0, failed=0, notRun=1, documentFailures=1))
    web = dict(groupName='YAML execution', modelBriefs=[], executions=[])
    if change == 'ran':
        case.update(status='failed', attempts=[{}])
    if change == 'retry':
        row['attempts'].append(sub)
    if change == 'model':
        data['metrics']['modelCallCount'] = 1
    if change == 'phase':
        host['phase'] = 'teardown'
    if change == 'assertion':
        row['error'] = sub['error'] = host['error']['message'] = 'Assertion failed: ' + ERROR
    if change == 'fetch':
        row['error'] = sub['error'] = host['error']['message'] = 'Request failed: TypeError: fetch failed'
    if change == 'prior':
        doc['documentRunId'] = 'prior'
    if change == 'script':
        doc['sourcePath'] = str(root / 'other.yaml')
    if change == 'mixed':
        project['documents'].append(doc.copy())
    if change == 'step':
        web['executions'].append({'name':'Launch'})
    if change == 'unknown':
        del case['attempts']
    if change == 'android':
        project['platform'] = 'android'
    if change == 'output':
        row['output'] = './result.json'
    if change == 'traversal':
        row['report'] = sub['report'] = '../report/../report/demo.html'
    (output / 'summary-123.json').write_text(json.dumps(summary))
    (report / f'demo.html.{RUN}.json').write_text(json.dumps(web))
    (report / 'demo.html').write_text(
        f'<script type="midscene_web_dump" data-group-id="x">{json.dumps(web)}</script>\n'
        f'<script type="midscene_test_run_dump">\n{json.dumps(data)}\n</script>')
    stamp = '[2026-12-29T13:53:03.076+08:00] '
    (logs / 'webdriver-client.log').write_text(stamp + 'Initialized WebDriver client on ' + ADDRESS + '\n')
    (logs / 'ios-device.log').write_text(stamp + 'Connecting to iOS device: pending-connection\n' +
                                        stamp + 'Failed to connect to iOS device: ' + START + '\n')
    (logs / 'webdriver-wda-manager.log').write_text(stamp + 'Failed to start WDA: ' + DOWN + '\n')
    return run


def test_only_matching_loopback_port_and_complete_host_failure(tmp_path):
    receipt(tmp_path)
    assert startup_blocked(tmp_path, PORT)
    for other in (PORT + 1, None, '53787', 0, -1, True):
        assert not startup_blocked(tmp_path, other)


@pytest.mark.parametrize('change', ['ran', 'retry', 'model', 'phase', 'assertion', 'fetch', 'prior',
                                    'script', 'mixed', 'step', 'unknown', 'android', 'output', 'traversal'])
def test_uncertain_or_business_failure_never_retry(tmp_path, change):
    receipt(tmp_path, change)
    assert not startup_blocked(tmp_path, PORT)


@pytest.mark.parametrize('name', ['log/webdriver-request.log', 'log/agent.log', 'report/screenshots/1.png',
                                  'output/summary-2.json', 'report/other.html'])
def test_conflicting_evidence(tmp_path, name):
    path = receipt(tmp_path) / name
    path.parent.mkdir(exist_ok=True)
    path.write_text('conflict')
    assert not startup_blocked(tmp_path, PORT)


def test_invalid_or_missing_evidence(tmp_path):
    assert not startup_blocked(tmp_path, PORT)
    run = receipt(tmp_path)
    for path in [file for file in run.rglob('*') if file.is_file()]:
        original = path.read_bytes()
        path.write_bytes(b'truncated')
        assert not startup_blocked(tmp_path, PORT)
        path.unlink()
        assert not startup_blocked(tmp_path, PORT)
        path.write_bytes(original)


@pytest.mark.parametrize('change', ['wrong_yaml_port', 'extra_client_event', 'mismatched_device',
                                    'nonlocal_report', 'stale_sidecar', 'extra_dump'])
def test_independent_receipts_must_agree(tmp_path, change):
    run = receipt(tmp_path)
    client = run / 'log/webdriver-client.log'
    device = run / 'log/ios-device.log'
    page = run / 'report/demo.html'
    script = tmp_path / 'demo.yaml'
    if change == 'wrong_yaml_port':
        script.write_text(script.read_text().replace(str(PORT), '55555'))
    if change == 'extra_client_event':
        client.write_text(client.read_text() + 'Started session\n')
    if change == 'mismatched_device':
        device.write_text(device.read_text().replace(ADDRESS, '127.0.0.1:4444'))
    if change == 'nonlocal_report':
        page.rename(tmp_path / 'other.html')
        page.symlink_to(tmp_path / 'other.html')
    if change == 'stale_sidecar':
        page.write_text(page.read_text().replace('"executions": []', '"executions": [{}]'))
    if change == 'extra_dump':
        page.write_text(page.read_text() + '\n' + page.read_text())
    assert not startup_blocked(tmp_path, PORT)
