"""Distinguish a blocked preflight from the Runner's raw terminal state."""
import re


# Older Runner versions emitted this exact message without business_executed.
# Match the whole receipt. Assertion output may quote the same text.
_LEGACY_BLOCK = re.compile(r'(?:环境预检|覆盖安装|安装预检)阻塞：[^\r\n]+业务(?:冒烟|用例|测试)未执行。?')


def is_preflight_blocked(attempt):
    result = attempt.get('result')
    result = result if isinstance(result, dict) else {}
    if entry_blocker(attempt):
        return True
    if (attempt.get('status') == 'blocked' or attempt.get('block_code') == 'fixture_preflight'
            or result.get('business_executed') is False):
        return True
    return any(isinstance(text, str) and _LEGACY_BLOCK.fullmatch(text.strip())
               for text in (result.get('stderr'), attempt.get('block_message')))


_ENTRY_HINTS = {
    'camera': '智小白 3D 相机授权弹窗未解除',
    'achievement': '成就弹窗遮挡导航',
    'update': '版本升级提示遮挡导航',
    'capture': '启动截图识别不可用',
    'history': '指定设备的打印记录筛选未就绪',
    'layout': '作品入口布局尚未稳定',
}


def entry_blocker(attempt):
    """Classify only failed entry steps. Retain raw results and all assertion failures."""
    result = attempt.get('result')
    if (attempt.get('status') not in ('failed', 'timeout') or not isinstance(result, dict)
            or result.get('business_executed') is True):
        return ''
    text = result.get('stdout')
    if not isinstance(text, str):
        return ''
    failures = re.findall(r'(?m)^\s*✘ (D(?:15|4[1-4])) [^\n]+ \(task ([1-6])/\d+\)\s+error:\s*([^\n]*(?:\n[^\n]*)?)', text)
    if len(failures) != 1:
        return ''
    case, step, message = failures[0]
    if any(isinstance(s,dict) and s.get('status')=='passed'
           for s in (attempt.get('steps') or [])[int(step)-1:]):
        return ''
    if (case, step) == ('D44', '6'):
        first = message.splitlines()[0].strip()
        if first == 'ZXB_DATA_SAMPLE D44':
            return _DAILY_DIAGNOSTICS['sample']
        if first == 'ZXB_DATA_UNREADABLE D44':
            return _DAILY_DIAGNOSTICS['unreadable']
        if first == 'ZXB_ENTRY_BLOCKED capture' or re.fullmatch(
                r'Command failed: /[^\n]+/zxb_daily_1216/ocr /[^\n]+/zxb-frame-[a-zA-Z0-9_-]+/frame\.(?:png|jpe?g)', first):
            return '筛选前截图识别中断，请检查执行器负载并重新取图。'
    marker = re.fullmatch(r'ZXB_ENTRY_BLOCKED ([a-z]+)', message.splitlines()[0].strip())
    if marker:
        key = marker[1]
        expected = {'history':('D44','6'), 'layout':('D43','4')}
        if expected.get(key,(case,'3')) == (case,step):
            return _ENTRY_HINTS.get(key,'')
    if step not in ('3','4','5') or not message.startswith(('waitFor timeout:', 'failed to locate element:')):
        return ''
    if '弹窗' not in message or any(word in message for word in ('没有弹窗','未出现弹窗','已关闭弹窗')):
        return ''
    if '发布新版本啦' in message:
        return _ENTRY_HINTS['update']
    if '恭喜完成新成就' in message and attempt.get('platform')=='android':
        return _ENTRY_HINTS['achievement']
    if attempt.get('platform')=='ios' and re.search(r'智小白\s*3D.{0,5}访问相机', message):
        return _ENTRY_HINTS['camera']
    return ''


_DAILY_DIAGNOSTICS = {
    'device': '设备证据不足，核对打印记录页的完整设备标识。',
    'sample': '首屏缺少不同显示名的对照记录，请核对测试数据。',
    'unreadable': '截图识别或回放证据不足，核对账号、时间和打印编号。',
    'order': '疑似记录排序异常，请对照原图核实时间顺序。',
    'duplicate': '疑似重复记录，请核对截图中的打印编号。',
    'membership': '疑似筛选范围异常，请核对本人归属及筛选前后打印编号。',
    'reset': '重置后记录有变化，请先排除并发新任务，再核对筛选重置。',
}


def daily_diagnosis(attempt):
    """Advice only. Never infer a pass, a confirmed defect or a preflight from this hint."""
    result = attempt.get('result') or {}
    if attempt.get('status') != 'failed' or not isinstance(result, dict):
        return ''
    if is_preflight_blocked(attempt):
        return ''
    stderr = str(result.get('stderr') or '').strip()
    code = re.fullmatch(r'ZXB_EVIDENCE D44 ([a-z]+)', stderr)
    if code:
        return _DAILY_DIAGNOSTICS.get(code[1], '')
    log = str(result.get('stdout') or '')
    failed = re.findall(r'(?m)^\s*✘ (D41|D44) [^\n]+ \(task (\d+)/\d+\)\s+error:\s*([^\n]+)', log)
    if len(failed) != 1:
        return ''
    case, step, error = failed[0]
    if not error.startswith(('waitFor timeout:', 'Assertion failed', 'AI assertion failed')):
        return ''
    if case == 'D41' and step in ('17','18') and '套娃' in log:
        return '基线数据待核，核对模型版本、文件显示名、尺寸与预计用料。'
    if case == 'D44' and step in ('6', '7', '14', '15', '20', '25', '26') and '关节龙' in log and '首条' in log:
        return '旧基线依赖固定首条模型，请核对历史数据变化及记录归属。'
    if case == 'D44' and step in ('6', '7', '20', '25', '26') and '昵称' in log:
        return '请核对首屏用户名栏和打印编号。仅凭显示名无法判定账号身份。'
    if case == 'D44' and step in ('14', '15'):
        return '请核对只看本人筛选状态、当前账号、可见记录及打印编号。'
    return ''
