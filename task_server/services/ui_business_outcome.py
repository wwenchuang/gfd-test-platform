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
