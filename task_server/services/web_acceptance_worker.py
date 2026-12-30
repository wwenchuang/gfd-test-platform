"""Dedicated, sequential PC browser worker. Run as python -m task_server.services.web_acceptance_worker."""
import argparse
import base64
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time

from . import web_acceptance as web
from .operation_attribution import actor_context, actor_from_trusted_username
from .ui_execution_contract import require_ui_actor

RUNNER = Path(__file__).resolve().parents[2] / 'deploy' / 'web-acceptance' / 'run-case.cjs'
REASONS = {
    'assertion': '页面结果与预期不符，请核对断言和失败截图。',
    'interaction': '页面控件不可操作，请核对当前页面和用例。',
    'policy': '站点请求了未批准的地址或写入操作，已拦截。',
    'build': '页面返回的构建编号与本次目标不符或缺失。',
    'environment': '站点地址或页面返回的环境与 QA 不符，已停止执行。',
    'network': 'QA 站点或依赖资源不可用。',
    'timeout': '浏览器执行超时，请检查站点和执行环境。',
    'browser': '浏览器未正常执行，请检查 Chromium 和 Playwright 环境。',
    'scope': '应用权限、测试站点或构建已变更，请刷新后核对。',
}


def _blocked(reason):
    return dict(status='blocked', reason=reason, failed_step=None)


def _invoke(data=None, *, nps=False):
    env = {name:os.environ[name] for name in (
        'PATH', 'NODE_PATH', 'HOME', 'PLAYWRIGHT_BROWSERS_PATH', 'LANG', 'SYSTEMROOT'
    ) if name in os.environ}
    with tempfile.TemporaryDirectory(prefix='web-accept-') as scratch:
        env['TMPDIR'] = scratch
        command = ['node', str(RUNNER)] + (['--nps-entry'] if nps else ['--check'] if data is None else [])
        proc = subprocess.Popen(command, env=env, cwd=scratch, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            output, _ = proc.communicate(json.dumps(data).encode(), timeout=50)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
            return _blocked('timeout')
    if proc.returncode or len(output) > 2 * web.MAX_IMAGE:
        return _blocked('browser')
    return json.loads(output)


def execute_case(selected, case):
    if not web.qa_origin(selected['origin']):
        return _blocked('environment')
    return _invoke(dict(origin=selected['origin'], paths=selected['paths'], build_id=selected['build_id'], case=case))


def _scope(job):
    run = job['run']
    profile = require_ui_actor(permission='ui.view', app_id=run['app_id'])
    require_ui_actor(permission='ui.execute', app_id=run['app_id'])
    selected = web.sites().get(run['site_id'])
    if profile['user_id'] != job['owner'] or not selected or selected['revision'] != run['revision']:
        raise PermissionError()
    return selected


def _record(case, result):
    """Only accept structured evidence, never import browser/page strings into a report."""
    status, reason, step = result['status'], result['reason'], result['failed_step']
    size = len(case['steps'])
    if (status not in ('passed', 'failed', 'blocked') or
            (step is not None and (type(step) is not int or not 1 <= step <= size)) or
            (status == 'passed' and (step is not None or reason or result.get('verified_steps') != size)) or
            (status == 'failed' and (not step or reason not in ('assertion', 'interaction'))) or
            (status == 'blocked' and reason not in REASONS)):
        raise ValueError()
    image = None
    if status == 'failed' and result.get('screenshot'):
        data = base64.b64decode(result['screenshot'], validate=True)
        if len(data) <= web.MAX_IMAGE and data.startswith(b'\x89PNG\r\n\x1a\n'):
            image = data
    case.update(status=status, reason=REASONS.get(reason, ''), failed_step=step, screenshot=bool(image))
    for index, item in enumerate(case['steps'], 1):
        if status == 'passed' or (step and index < step):
            item['status'] = 'passed'
        elif step == index:
            item['status'] = status
    return image


def _finish(run, status, reason):
    run.update(status=status, reason=reason, finished_at=web.now_ms())
    web.save(run)


def _run(job):
    run = job['run']
    for phase in web.PHASES:
        cases = [case for case in run['cases'] if case['phase'] == phase]
        for case in cases:
            if web.now_ms() - run['started_at'] >= 15 * 60000:
                return _finish(run, 'interrupted', '任务达到执行时限，未执行的用例请另行核对。')
            case['status'] = 'running'
            if not web.save(run):
                return
            started = time.monotonic()
            try:
                selected = _scope(job)
                spec = next(c for c in selected['cases'] if c['id'] == case['id'])
                result = execute_case(selected, spec)
                image = _record(case, result)
            except (PermissionError, web.ConfigurationError):
                image = _record(case, _blocked('scope'))
            except (OSError, ValueError, TypeError, KeyError, AttributeError, StopIteration, subprocess.SubprocessError):
                image = _record(case, _blocked('browser'))
            case['duration_ms'] = int((time.monotonic() - started) * 1000)
            if not web.save(run, image, case['id']):
                return
            if case['status'] == 'blocked':
                return _finish(run, 'blocked', case['reason'])
        if phase == 'smoke' and 2 * sum(c['status'] == 'passed' for c in cases) < len(cases):
            return _finish(run, 'failed', '冒烟通过率不足 50%，回归未执行。')
    if any(c['status'] != 'passed' for c in run['cases']):
        return _finish(run, 'failed', '存在未通过的用例，请查看失败步骤。')
    _finish(run, 'passed', '')


def tick():
    job = web.claim()
    if not job:
        return False
    with actor_context(actor_from_trusted_username(job['username'])):
        _run(job)
    return True


def probe_nps():
    try:
        return _invoke(nps=True)
    except (OSError, ValueError, subprocess.SubprocessError):
        return {'status': 'blocked'}


def cycle(generic, nps):
    if nps:
        web.nps_pulse(probe_nps)
    return generic and tick()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='校验配置并启动空白浏览器，不访问站点或领取任务')
    args = parser.parse_args()
    generic = bool(web.sites())
    nps = os.getenv('MIDSCENE_WEB_NPS') == '1'
    if not generic and not nps:
        raise SystemExit('未配置 PC 测试站点。')
    if _invoke() != {'ready': True}:
        raise SystemExit('浏览器未就绪，请核对 Node、Playwright 和 Chromium 沙箱。')
    if args.check:
        print('Chromium 启动检查通过。通用站点', generic, 'NPS 入口', nps, '未访问测试站点。')
        return
    while True:
        if not cycle(generic, nps):
            time.sleep(5)


if __name__ == '__main__':
    main()
