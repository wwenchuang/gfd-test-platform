"""Read-only replay of pinned UI evidence. Never dispatch or infer a case result."""
import os
import re
import sqlite3
import time
from contextlib import closing

from .ui_execution_contract import require_ui_actor
from .ui_execution_store import default_db_path

_MAX_STEPS = 20
_SAFE = {'跳过教程', '返回', '首页', '我的', '查看教程', '下一页', '上一页'}
_RISK = re.compile('绑定设备|实际绑定|确认绑定|支付|删除|开始打印|授权|退出登录|重置|升级固件')
_STOP = {
    'unknown_popup': '未知弹窗', 'external': '外部跳转', 'device_changed': '设备状态改变',
    'device_busy': '设备占用', 'device_not_ready': '指定设备不可用',
    'runner_offline': 'Runner 离线', 'runner_capability_missing': 'Runner 能力不足',
    'runner_upgrade_required': 'Runner 版本不支持', 'runner_execution_disabled': 'Runner 禁用',
    'device_not_found': '未找到指定设备', 'device_offline': '指定设备离线',
}


def from_archive(actor, run_id, revision):
    """Use the report verifier over a read-only connection, without lazy schema creation."""
    from .ui_batch_report_service import _report

    if not re.fullmatch(r'uib_[0-9a-f]{32}', run_id) or not re.fullmatch('[0-9a-f]{64}', revision):
        raise ValueError('invalid report reference')
    profile = require_ui_actor(actor, permission='ui.view')
    path = default_db_path()
    if not path.is_file() or path.is_symlink() or path.parent.is_symlink():
        raise LookupError('archive unavailable')
    if hasattr(os, 'geteuid') and any(p.stat().st_uid != os.geteuid() for p in (path, path.parent)):
        raise PermissionError('untrusted archive')
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        batch = db.execute('SELECT app_id,owner_user_id FROM batches WHERE ui_batch_id=?', (run_id,)).fetchone()
        if not batch or (not profile.get('is_superuser') and batch['owner_user_id'] != profile['user_id']):
            raise LookupError('batch inaccessible')
        require_ui_actor(actor, permission='ui.view', app_id=batch['app_id'])
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ui_report_snapshots'").fetchone():
            raise LookupError('no archive')
        try:
            report = _report(db, run_id, revision)
        except FileNotFoundError:
            raise LookupError('no such revision') from None
        snapshot = report.get('snapshot')
        if (report['status'] != 'ready' or not snapshot
                or any(snapshot.get(k) != batch[k] for k in ('owner_user_id', 'app_id'))):
            raise LookupError('unverified archive')
    return explore(snapshot, revision)


def _sample():
    # Synthetic frames. Only the first transition belongs to the example script.
    for page, state, controls, observed, shot in (
        ('EPONE 欢迎页', '未绑定', ['跳过教程', '实际绑定设备'], '跳过教程', '示例快照 01'),
        ('EPONE 设备页', '已跳过教程', ['返回'], None, '示例快照 02'),
        ('EPONE 欢迎页', '未绑定', ['跳过教程', '实际绑定设备'], None, '示例快照 03'),
    ):
        for action in ([observed] if observed else controls):
            yield dict(page=page, state=state, controls=controls, action=action,
                       observed=bool(observed), screenshot=shot, attempt_id='', platform='sample')


def _archive_frames(snapshot):
    # The frozen manifest associates screenshots with an attempt, never a step.
    shots = {}
    for item in snapshot.get('artifacts') or []:
        key = item.get('artifact_id') or ''
        if item.get('kind') in ('png', 'jpg') and re.fullmatch('[0-9a-f]{64}', key):
            shots.setdefault(item.get('attempt_id'), f"/api/ui-executions/{snapshot['ui_batch_id']}/artifacts/{key}")
    for attempt in snapshot.get('attempts') or []:
        aid = attempt.get('attempt_id') or ''
        if not re.fullmatch('[0-9a-f]{32}', aid):
            continue
        platform = attempt.get('platform')
        frame = dict(attempt_id=aid, platform=platform if platform in ('android', 'ios') else '',
                     screenshot=shots.get(aid, ''), page='页面未记录', state='历史步骤')
        if attempt.get('block_code'):
            yield dict(frame, event=attempt['block_code'])
            continue
        progress = attempt.get('execution_progress') or {}
        if progress.get('version') != 1 or not progress.get('tasks') or progress.get('truncated'):
            continue
        skipped = False
        for step in attempt.get('steps') or []:
            if step.get('status') != 'passed':
                break
            # No raw prompt, arbitrary selector, credentials or log text crosses this boundary.
            kind, _, target = str(step.get('label') or '').partition(' · ')
            if kind in ('启动应用', 'launch', '等待', 'aiWaitFor', '检查', 'aiAssert'):
                if ' / ' in target:
                    yield dict(frame, action='未知组合操作')
                    break
                if kind in ('启动应用', 'launch'):
                    skipped = False
                    frame.update(page='页面未记录', state='历史步骤')
                elif any(word in target for word in ('未知弹窗', '外部跳转', '设备状态改变', '设备占用')):
                    yield dict(frame, event=next(k for k, v in _STOP.items() if v in target))
                    break
                else:
                    # Consider a branch only with an explicit, successful control observation.
                    if skipped and target in ('EPONE 设备页显示返回按钮', 'EPONE 设备页返回按钮可见'):
                        frame.update(page='EPONE 设备页', state='已跳过教程')
                        if frame['screenshot']:
                            yield dict(frame, controls=['返回'], action='返回', observed=False)
                    else:
                        page = target.removesuffix('可见')
                        frame['page'] = page if page in ('EPONE 欢迎页', 'EPONE 设备页', '首页', '我的页面') else '页面未记录'
                continue
            action = target if kind in ('点击', 'aiTap') else ''
            yield dict(frame, controls=[action], action=action, observed=True)
            skipped = action == '跳过教程'
            frame.update(page='页面未记录', state='历史步骤')


def _replay(frames):
    """Replay only allowlisted navigation in memory, bounded by recorded time and steps."""
    paths, trail = {}, []
    deadline = time.monotonic() + 300
    last_attempt, stale, steps = None, 0, 0
    stop = ''
    for frame in frames:
        if steps >= _MAX_STEPS or time.monotonic() >= deadline or frame.get('elapsed_seconds', 0) >= 300:
            stop = '达到 20 步上限' if steps >= _MAX_STEPS else '达到 5 分钟上限'
            break
        aid = frame.get('attempt_id', '')
        if aid != last_attempt:
            trail, last_attempt = [], aid
        action = frame.get('action', '')
        controls = set(frame.get('controls', []))
        status = 'visited' if frame.get('observed') is True else 'candidate'
        if frame.get('event'):
            stop = _STOP.get(frame['event'], '未知事件')
        elif _RISK.search(action):
            stop = '涉及设备或账号变更，需另行授权'
        elif action not in _SAFE or action not in controls or type(frame.get('observed')) is not bool:
            stop = '未识别或未授权的操作'
        if stop:
            action = '实际绑定设备' if action == '实际绑定设备' else '停止回放'
            status = 'blocked'
        # Ignore dynamic IDs, timestamps and animation metadata; separate platforms.
        key = (frame.get('platform'), frame['page'], frame['state'], tuple(sorted(controls)), action)
        if not stop and not (key in paths and status == 'candidate'):
            steps += 1
        if key in paths and (status == 'candidate' or paths[key]['status'] == 'visited'):
            if status == 'visited':
                trail.append(action)
            stale += 1
            if stale >= 3:
                stop = '连续 3 步无新路径'
                break
            continue
        stale = 0
        expected = '待核对返回后的欢迎页、教程状态及入口' if status == 'candidate' else ''
        paths[key] = dict(status=status, start=f"{frame['page']} · {frame['state']}",
                          path=trail + [action], expected=expected, screenshot=frame.get('screenshot', ''),
                          reason=stop, attempt_id=aid, platform=frame.get('platform', ''))
        if status == 'visited':
            trail.append(action)
        if stop:
            break
    if not stop:
        stop = '达到 20 步上限' if steps == _MAX_STEPS else ('回放结束' if paths else '未记录可核对的完整导航步骤')
    return list(paths.values()), steps, stop


def explore(snapshot, revision=''):
    sample = snapshot is None
    paths, steps, stop = _replay(_sample() if sample else _archive_frames(snapshot))
    scripts = 1 if sample else len({(a['case_id'], a.get('case_revision'))
                                    for a in snapshot.get('attempts') or [] if a.get('case_id')})
    counts = {name: sum(p['status'] == status for p in paths)
              for name, status in (('visited', 'visited'), ('candidates', 'candidate'), ('blocked', 'blocked'))}
    return dict(run_id='sample' if sample else snapshot['ui_batch_id'], revision=revision,
                sample=sample, counts=dict(counts, scripts=scripts), paths=paths, steps=steps,
                stop_reason=stop, read_only=True)
