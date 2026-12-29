"""Read-only proof of an iOS CLI host failure before any case was attempted."""
import json
from pathlib import Path
import re

import yaml


def _read(path, limit=262144):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise ValueError('missing or ambiguous evidence')
    return path.read_text(encoding='utf-8')


def _dump(html, kind):
    # The viewer's bundled JS contains template fragments. Only read actual standalone tags.
    body, = re.findall(rf'^<script type="{kind}"[^>]*>(.*?)</script>', html, re.M | re.S)
    return json.loads(body)


def _log_lines(path):
    return re.sub(r'(?m)^\[[0-9T.:+-]+\] ', '', _read(path)).splitlines()


def startup_blocked(attempt_dir: Path, port: int) -> bool:
    """Caller checks UI job ownership, failed exit and stopped process separately.

    A missing or partial report, a failed action, or a generic WDA/USB error
    cannot prove the absence of side effects. Never trust CLI stdout alone.
    """
    if type(port) is not int or not 1 <= port <= 65535:
        return False
    try:
        root = attempt_dir / 'midscene_run'
        output, report, logs = (root / name for name in ('output', 'report', 'log'))
        if any(p.is_symlink() or not p.is_dir() for p in (attempt_dir, root, output, report, logs)):
            return False
        script, = attempt_dir.glob('*.yaml')
        source = yaml.safe_load(_read(script))
        task, = source['tasks']
        if source['ios'] != {'wdaHost': '127.0.0.1', 'wdaPort': port} or not task['flow']:
            return False

        summary, = output.iterdir()
        if not re.fullmatch(r'summary-\d+\.json', summary.name):
            return False
        result = json.loads(_read(summary))
        counts = result['summary']
        if [counts[k] for k in ('total', 'successful', 'failed', 'partialFailed', 'notExecuted')] != [1, 0, 1, 0, 0]:
            return False
        item, = result['results']
        trial, = item['attempts']
        page, = report.glob('*.html')
        record, = report.glob('*.json')
        if set(report.iterdir()) != {page, record} or item['script'] != '../../' + script.name or trial['attempt'] != 1:
            return False
        address = f'127.0.0.1:{port}'
        down = f'Error: WebDriverAgent is not running on {address}. Please start WebDriverAgent manually:'
        start = 'Error: Failed to start WebDriverAgent: ' + down
        message = item['error']
        if message.splitlines()[0] != 'Unable to connect to iOS device pending-connection: ' + start:
            return False
        if any(r['success'] is not False or r['resultType'] != 'failed' or 'output' in r
               or r['report'] != '../report/' + page.name or r['error'] != message for r in (item, trial)):
            return False

        # The file summary says "failed". The embedded runner record must
        # independently say that its single business case never ran.
        html = _read(page, 8 * 1024 * 1024)
        web = json.loads(_read(record))
        if web['executions'] != [] or web['modelBriefs'] != [] or web != _dump(html, 'midscene_web_dump'):
            return False
        run = _dump(html, 'midscene_test_run_dump')
        project, = run['projects']
        doc, = project['documents']
        case, = doc['cases']
        error, = doc['hostErrors']
        if (run['kind'] != 'test-runner' or run['metrics']['modelCallCount'] != 0
                or [run['summary'][k] for k in ('total', 'passed', 'failed', 'notRun', 'documentFailures')] != [1, 0, 0, 1, 1]
                or record.name != f"{page.name}.{run['runId']}.json" or doc['documentRunId'] != run['runId']
                or any(r['status'] != 'failed' for r in (run, project, doc))
                or project['platform'] != 'ios' or project['retry'] != 0 or doc['attemptIndex'] != 0
                or doc['sourcePath'] != str(script) or doc['beforeAll'] != [] or doc['afterAll'] != []
                or error['phase'] != 'setup' or error['error']['message'] != message
                or case['name'] != task['name'] or case['status'] != 'not-run'
                or case['notRunReason'] != 'document-start-failed' or case['attempts'] != []):
            return False

        # Require corroboration from the same forward. Any action or request
        # log, including a late transport failure, disqualifies recovery.
        allowed = {'midscene-cli.log', 'yaml-utils.log', 'yaml-player.log', 'ios-agent.log',
                   'ios-device.log', 'webdriver-client.log', 'webdriver-wda-manager.log'}
        if any(p.name not in allowed for p in logs.iterdir()):
            return False
        tail = message.splitlines()[1:]
        return (_log_lines(logs / 'webdriver-client.log') == ['Initialized WebDriver client on ' + address]
                and _log_lines(logs / 'webdriver-wda-manager.log') == ['Failed to start WDA: ' + down] + tail
                and _log_lines(logs / 'ios-device.log') == ['Connecting to iOS device: pending-connection',
                                                           'Failed to connect to iOS device: ' + start] + tail)
    except (OSError, KeyError, IndexError, TypeError, AttributeError, ValueError, RecursionError, yaml.YAMLError):
        return False
