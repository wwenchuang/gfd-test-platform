"""Read official daily UI receipts and attach only their own authorized evidence."""
from collections import Counter
from datetime import datetime
import json
import re
import sqlite3

from . import ui_execution_service, ui_schedule_clock as clock
from .ui_execution_messages import blocker_message
from .ui_business_outcome import daily_diagnosis, entry_blocker, is_preflight_blocked

PHASES = {
    'android': ('daily-3d-', {'smoke': ('smoke', '冒烟'), 'remaining': ('remaining', '功能回归'),
                              'previews': ('previews', '建模与导入'), 'dragon': ('dragon', '实物打印')}),
    'ios': ('ios-nightly-', {'冒烟': ('smoke', '冒烟'), '功能回归': ('remaining', '功能回归')}),
}
RESULTS = {'passed', 'failed', 'timeout', 'blocked', 'cancelled', 'interrupted',
           'skipped', 'pending', 'queued', 'running', 'cancelling'}
PROBLEMS = {'failed', 'timeout', 'blocked', 'interrupted'}
DAY = re.compile(r'\d{4}-\d{2}-\d{2}')
BATCH = re.compile(r'uib_[a-f0-9]{32}')
ATTEMPT = re.compile(r'[A-Za-z0-9_-]{1,128}')
HISTORY_LIMIT = 5


def _recent_paths(platform):
    today = datetime.now(clock.LOCAL).date().isoformat()
    paths = (p for p in clock.LEGACY_STATE[platform].iterdir()
             if p.suffix == '.json' and DAY.fullmatch(p.stem) and p.stem <= today and p.is_file())
    return sorted(paths, reverse=True)[:HISTORY_LIMIT]


def _receipt(path):
    record = json.loads(path.read_text(encoding='utf-8'))
    if (not isinstance(record, dict) or record.get('date') != path.stem or 'manual_run_id' in record
            or not isinstance(record.get('owner_id'), str) or not record['owner_id']
            or not isinstance(record.get('batches', {}), dict) or not isinstance(record.get('outcomes', {}), dict)):
        raise ValueError('invalid daily receipt')
    return record


def _can_read(record, profile):
    return profile.get('is_superuser') or profile['user_id'] == record['owner_id']


def recent_runs(platform, profile):
    try:
        paths = _recent_paths(platform)
    except OSError:
        return []
    history = []
    for path in paths:
        try:
            record = _receipt(path)
            if _can_read(record, profile):
                state, _ = _state(record)
                history.append({'date': record['date'], 'state': state})
        except (ValueError, OSError):
            continue
    return history


def _state(record):
    status = record.get('status') or ''
    if not isinstance(status, str):
        raise ValueError('invalid daily status')
    if record.get('selection_error'):
        # Legacy receipts can contain untrusted exception text. Only show a known reason and case number.
        mismatch = re.match(r'^用例与所选平台或文件不匹配：(D[0-9]{1,4})(?:\s|$)', str(record['selection_error']))
        if mismatch:
            return 'blocked', mismatch[1] + ' 的平台或文件与定时计划不匹配，请核对已发布用例的双端配对。'
        return 'blocked', '已选用例未通过发布版本检查'
    if status == 'error' or status == '调度异常' or record.get('error'):
        return 'error', '调度异常'
    if not record.get('final'):
        return 'running', '调度已开始，结果仍在更新'
    if status == 'skipped_print_after_interrupt':
        return 'stopped', '存在中断用例，已跳过实打'
    if status in {'finished_with_interruptions', '存在中断用例，其他用例已执行'}:
        return 'stopped', '存在中断用例，其他用例已执行'
    if status in {'passed', '已执行用例全部通过'}:
        return 'passed', ''
    if status in {'finished_with_failures', '存在失败用例'}:
        return 'failed', ''
    if status.startswith(('preflight_blocked_', 'skipped_phone_busy_or_unavailable_')) or status in {
            'iPhone 或用例预检未通过', 'selection_blocked', 'runner_changed'}:
        blockers = record.get('blockers') or []
        messages = dict.fromkeys(blocker_message(code) for code in blockers if isinstance(code, str))
        return 'blocked', ' '.join(messages) or '设备或用例未通过执行前检查'
    if status in {'skipped_printer_status_unavailable', 'skipped_printer_busy_or_unknown'}:
        return 'stopped', '实打阶段因打印机状态未确认而跳过'
    if status in {'dispatch_window_ended', '执行时间窗口已结束'}:
        return 'stopped', '执行时间窗口已结束'
    if status in {'stopped_smoke', '冒烟未达继续条件'}:
        return 'stopped', '冒烟未达到继续条件'
    return 'stopped', '部分阶段未执行或未完成'


def _timestamp(record, field):
    raw = record.get(field)
    if not isinstance(raw, str):
        return None
    try:
        value = datetime.fromisoformat(raw)
        return value if value.tzinfo else None
    except ValueError:
        return None


def _matching_batch(identifier, record, key, platform, app_id):
    if not isinstance(identifier, str) or not BATCH.fullmatch(identifier):
        return None
    try:
        batch = ui_execution_service.get_ui_batch(None, identifier)
    except (sqlite3.Error, OSError, ValueError):
        return None
    if (batch and batch['ui_batch_id'] == identifier and batch['app_id'] == app_id
            and batch['owner_user_id'] == record['owner_id'] and batch['idempotency_key'] == key
            and all(attempt['platform'] == platform for attempt in batch['case_attempts'])):
        return batch
    return None


def _stopped_before_business(attempt):
    """A legacy stderr marker cannot override an actual business step."""
    result = attempt.get('result')
    result = result if isinstance(result, dict) else {}
    if result.get('business_executed') is True or not is_preflight_blocked(attempt):
        return False
    if entry_blocker(attempt):
        return True
    steps = attempt.get('steps')
    return steps is None or (isinstance(steps, list) and all(
        isinstance(step, dict) and step.get('status') == 'pending' for step in steps))


def _preflight_hint(attempt):
    # Only publish known actions. Never include raw Runner output in schedule lists.
    result = attempt.get('result')
    stderr = result.get('stderr') if isinstance(result, dict) else None
    if attempt.get('platform') == 'ios' and any(
            isinstance(msg, str) and '缺少测试或 H5 预发开关记录' in msg
            for msg in (stderr, attempt.get('block_message'))):
        return '登录前未能确认正式环境，请在 App 内核对测试和 H5 预发开关。'
    return ''


def _phase_result(result, record, phase, label, batch, cutoff):
    outcomes = record.get('outcomes', {}).get(phase, {})
    if not isinstance(outcomes, dict):
        raise ValueError('invalid phase outcomes')
    names, attempts, hints = {}, {}, []
    if batch:
        result['batches'].append({'label': label, 'batch_id': batch['ui_batch_id']})
        names = {snap['case_id']: snap.get('metadata', {}).get('task_name') for snap in batch['snapshots']}
        ordered = sorted(batch['case_attempts'], key=lambda a: a['attempt_no'])
        for attempt in ordered:
            finished = attempt.get('finished_ns')
            if cutoff is not None and (not finished or finished > cutoff):
                continue
            attempts[attempt['case_id'], attempt['status']] = attempt
        if not outcomes and not record.get('final') and result['state'] == 'running':
            outcomes = {a['case_id']: a['status'] for a in ordered}
    for case_id, status in outcomes.items():
        if not isinstance(status, str) or status not in RESULTS:
            status = 'unknown'
        original = status
        attempt = attempts.get((case_id, status)) or {}
        guard = status in {'failed', 'timeout', 'passed', 'blocked'} and _stopped_before_business(attempt)
        if guard:
            status = 'blocked'
            result['preflight_count'] += 1
            hint = entry_blocker(attempt)
            if hint:
                result['entry_count'] = result.get('entry_count', 0) + 1
            hints.append(hint or _preflight_hint(attempt))
        result['counts'][status] += 1
        if status in PROBLEMS:
            item = {'name': names.get(case_id) or case_id, 'status': status}
            if guard:
                item['raw_status'] = original
                if hint:
                    item['reason'] = hint
            elif diagnosis := daily_diagnosis(attempt):
                item["reason"] = diagnosis
            identifier = attempt.get('attempt_id', '')
            if ATTEMPT.fullmatch(identifier):
                item.update(batch_id=batch['ui_batch_id'], attempt_id=identifier)
            result['failures'].append(item)
    return hints


def _result(platform, record, app_id):
    state, reason = _state(record)
    finished = _timestamp(record, 'finished_at')
    scheduled = _timestamp(record, 'operate_at')
    phone = record.get('report_phone')
    result = {'date': record['date'], 'state': state, 'reason': reason, 'counts': Counter(),
              'batches': [], 'failures': [], 'preflight_count': 0,
              'scheduled_at': scheduled.isoformat() if scheduled else None,
              'finished_at': finished.isoformat() if finished else None,
              'device_name': phone.get('name') if isinstance(phone, dict) else None}
    prefix, phases = PHASES[platform]
    if platform == 'android':
        additional = {phase: (phase, '功能回归 '+phase.split('_')[1]) for phase in sorted(
            record.get('batches', {}).keys() | record.get('outcomes', {}).keys())
            if re.fullmatch(r'remaining_[2-9]|remaining_[1-9][0-9]', phase)}
        phases = {**phases, **additional}
    cutoff = int(finished.timestamp()) * 10**9 + finished.microsecond * 1000 if finished else None
    hints = set()
    for phase, (suffix, label) in phases.items():
        key = f'{prefix}{record["date"]}-{suffix}'
        batch = _matching_batch(record.get('batches', {}).get(phase), record, key, platform, app_id)
        hints.update(_phase_result(result, record, phase, label, batch, cutoff))
    guards = result['preflight_count']
    if guards and record.get('final') and state != 'error':
        label = '启动受阻' if result.get('entry_count') == guards else '预检受阻'
        if guards == sum(result['counts'].values()):
            result['state'] = 'blocked'
            reason = f'{label} {guards} 次，业务执行 0 条'
            stages = set(record.get('batches', {})) | set(record.get('outcomes', {}))
            if stages <= {'smoke', '冒烟'} and state == 'stopped':
                reason += '，后续回归未启动'
            if hints - {''}:
                reason += '。' + '、'.join(sorted(hints - {''}))
            result['reason'] = reason
        else:
            if state == 'passed':
                result['state'] = 'failed' if result['counts']['failed'] or result['counts']['timeout'] else 'stopped'
            result['reason'] = '，'.join(filter(None, [f'{label} {guards} 次', reason]))
    return result


def run_for_date(platform, day, profile, app_id):
    try:
        path = next((p for p in _recent_paths(platform) if p.stem == day), None)
        if path is not None:
            record = _receipt(path)
            if _can_read(record, profile):
                return _result(platform, record, app_id)
    except (ValueError, OSError):
        return None
    return None


def latest_run(platform, profile, app_id):
    try:
        paths = _recent_paths(platform)
        if not paths:
            return None
        record = _receipt(paths[0])
        if not _can_read(record, profile):
            return {'state': 'restricted'}
        return _result(platform, record, app_id)
    except FileNotFoundError:
        return None
    except (ValueError, OSError):
        return {'state': 'unavailable'}
