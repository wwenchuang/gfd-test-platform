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
    'power': '无法读取原手机电量，等待设备重新上报',
    'battery': '原手机电量不足，充电后再核对连接和构建',
    'version': '无法核对当前安装版本和构建',
    'startup': '启动画面未退出或导航不可识别',
    'camera': '智小白 3D 相机授权弹窗未解除',
    'achievement': '成就弹窗遮挡导航',
    'update': '版本升级提示遮挡导航',
    'capture': '启动截图识别不可用',
    'history': '指定设备的打印记录筛选未就绪',
    'layout': '作品入口布局尚未稳定',
}


SEARCH_TASK = 'D42 创作记录搜索命中、无结果、清空与重新进入'
SEARCH_SAMPLE_HINT = '创作记录首屏未取得含「版」和不含「版」的两类对照记录，请核对测试数据和截图。'
# These positions belong to the pinned Android and iOS flows only.
_SEARCH_STEPS = {
    'android': (24, 6, (8, 9), (12, 18, 19, 23, 24)),
    'ios': (23, 5, (7, 8), (10, 17, 18, 22, 23)),
}


def _search_hint(attempt, text, step, error):
    steps = _SEARCH_STEPS.get(attempt.get('platform'))
    if not steps or len(step) > 2 or (attempt.get('metadata') or {}).get('task_name', SEARCH_TASK) != SEARCH_TASK:
        return ''
    total, start, filtered, restored = steps
    header = re.escape(f'✘ {SEARCH_TASK} (task {step}/{total})')
    if not re.search(rf'(?m)^[ \t]*{header}\s+error:\s*{re.escape(error)}[ \t]*\r?$', text):
        return ''
    step = int(step)
    if step == start and error == 'ZXB_SEARCH sample':
        if len(re.findall(r'(?m)^\s*✘ ', text)) == 1 and not re.search(r'(?m)^ZXB_SEARCH_CHECK ', text):
            return SEARCH_SAMPLE_HINT
    if step in filtered:
        if error == 'ZXB_SEARCH mismatch':
            return '搜索过滤结果与原列表不符，请核对原命中记录及所有可见标题是否含「版」。'
        if error == 'ZXB_SEARCH no_results':
            return '搜索「版」未取得有效命中，请核对列表加载状态和空结果提示。'
    if step in restored and error == 'ZXB_SEARCH lost_sample':
        return '清空搜索或重新进入后未找到原对照记录，请核对列表是否恢复。'
    if step in (start, *restored) and error == 'ZXB_SEARCH not_clear':
        return '未确认搜索框已清空且列表加载正常，请核对占位文字与页面状态。'
    if step in (*filtered, *restored) and error == 'ZXB_SEARCH order':
        return '执行器缺少搜索前的对照记录，无法比较本次结果。'
    return ''


def entry_blocker(attempt):
    """Classify only failed entry steps. Retain raw results and all assertion failures."""
    result = attempt.get('result')
    if (attempt.get('status') not in ('failed', 'timeout') or not isinstance(result, dict)
            or result.get('business_executed') is True):
        return ''
    text = result.get('stdout')
    if not isinstance(text, str):
        return ''
    # Only the explicit marker from a first launch guard is authoritative.
    # Never reclassify later assertion text quoting a dialog or version.
    # The CLI also prefixes the failing file summary with a cross.
    # Strip at most one plain YAML filename, never a second failed step.
    text = re.sub(r'(?m)^[ \t]*✘ [\w.-]+\.yaml[ \t]*\r?$', '', text, count=1)
    starts = re.findall(r'(?m)^\s*✘ (D[0-9]{2}) [^\n]+ \(task ([2-4])/\d+\)\s+error:\s*ZXB_ENTRY_BLOCKED (\w+)\s*$', text)
    if len(starts) == 1 and len(re.findall(r'(?m)^\s*✘ ', text)) == 1:
        case, step, kind = starts[0]
        if kind in {'startup', 'power', 'battery', 'version', 'update', 'achievement', 'camera', 'capture'}:
            if kind == 'version' and case not in {'D53','D63','D64','D65'}:
                return ''
            if not any(isinstance(s, dict) and s.get('status') == 'passed'
                       for s in (attempt.get('steps') or [])[int(step)-1:]):
                return _ENTRY_HINTS[kind]
    failures = re.findall(r'(?m)^\s*✘ (D(?:15|4[1-4])) [^\n]+ \(task ([1-6])/\d+\)\s+error:\s*([^\n]*(?:\n[^\n]*)?)', text)
    if len(failures) != 1:
        return ''
    case, step, message = failures[0]
    if any(isinstance(s,dict) and s.get('status')=='passed'
           for s in (attempt.get('steps') or [])[int(step)-1:]):
        return ''
    if case == 'D42' and message.splitlines()[0].strip() == 'ZXB_SEARCH sample':
        return _search_hint(attempt, text, step, 'ZXB_SEARCH sample')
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
    failed = list(re.finditer(r'(?m)^\s*✘ (D[0-9]{2}) [^\n]+ \(task (\d+)/\d+\)\s+error:\s*([^\n]+)', log))
    if len(failed) != 1:
        return ''
    case, step, error = failed[0].groups()
    platform = attempt.get('platform')
    if case == 'D42' and error.startswith('ZXB_SEARCH ') and error.strip() != 'ZXB_SEARCH sample':
        return _search_hint(attempt, log, step, error.strip())
    if (platform, case, step, error) == ('ios', 'D14', '8', 'ZXB_WECHAT_ALERT blocked'):
        return '微信小程序异常退出提示未能安全处理，文件选择和模型导入尚未验证。'
    if platform == 'android' and case in ('D46', 'D47', 'D58', 'D62') and error.startswith('ZXB_UNCONFIRMED '):
        return {
            'ZXB_UNCONFIRMED card': '未确认稳定的设备卡片，请核对设备状态和截图时间。',
            'ZXB_UNCONFIRMED current': '未在当前设备行核实指定打印机完整编号，未切换设备。',
            'ZXB_UNCONFIRMED return': '已核实编号，但未确认返回设备详情，后续步骤未执行。',
        }.get(error, '')
    if platform == 'android' and case == 'D29' and error.startswith('未点击目标播放器控件，'):
        if '/找到控件' in error:
            return '播放器控件出现但未点击，请检查取图耗时和控件可见时间。'
        return '未匹配到可点击的播放器控件，请核对播放画面。'
    if case == 'D45' and error == 'ZXB_INVITE unavailable':
        return '个人页未确认唯一的邀请打印入口，未点击。请核对活动状态和当前账号。'
    if case == 'D62' and error.startswith('ZXB_RECOMMEND '):
        return {
            'ZXB_RECOMMEND mismatch': '推荐首张卡片与详情主模型标题不一致，请核对打开的模型。',
            'ZXB_RECOMMEND order': '未取得推荐首张卡片的名称，无法核对详情。',
            'ZXB_RECOMMEND unreadable': '推荐名称或主模型标题无法完整读取，无法确认是否为同一模型。',
        }.get(error, '')
    if case == 'D58' and error.startswith('ZXB_RECENT '):
        return {'ZXB_RECENT mismatch':'最近打印与全部记录首条或返回后的模型名不一致。',
                'ZXB_RECENT unreadable':'最近打印或列表首条名称不完整，无法比对。',
                'ZXB_RECENT order':'未取得上一步的模型名依据，无法比对。'}.get(error, '')
    if case == 'D06' and error.startswith('ZXB_PAGE_ERROR D06 '):
        return '保龄球搜索页提示网络或数据加载失败，尚未核对单球尺寸。'
    if (case, step, error) == ('D04', '9', 'ZXB_ENTRY_BLOCKED startup'):
        return '执行器在装扮页误查首页，请核对轮播进入记录和启动检查版本。'
    if (case, step, error) == ('D29', '10', '实拍画面已变化或过期'):
        return '教程视频画面已变化或过期，未点击播放器，请核对取图耗时及视频状态。'
    if case in ('D30', 'D41') and error.startswith(f'ZXB_PAGE_ERROR {case} '):
        return '页面显示数据加载失败，请核对页面截图和服务响应，保留原失败。'
    if case in ('D30', 'D41') and error.startswith(f'ZXB_PAGE_LOADING {case} '):
        return '等待超时，页面仍在加载中，暂时无法核对内容。'
    if case in ('D53', 'D63', 'D64', 'D65'):
        if attempt.get('platform') == 'ios' and error.startswith('ZXB_IOS '):
            return {
                'ZXB_IOS banner':'系统通知遮挡，未点击。请在通知消失后重新定位。',
                'ZXB_IOS foreground':'前台应用已切换，已停止点击。请核对应用状态。',
                'ZXB_IOS stale':'点击前的画面已过期，未发送点击。',
                'ZXB_IOS unreadable':'无法确认取图或前台应用，未发送点击。',
            }.get(error, '')
        if error.startswith('ZXB_VERSION_MISMATCH '):
            return '设置页版本与设备安装版本不一致，请核对版本行截图及构建。'
        if error == 'ZXB_DATA_UNREADABLE version':
            return '无法唯一识别版本行，请核对原图，勿使用缓存大小。'
    # A locator or wait error may continue on subsequent lines. Never read
    # the stack trace, YAML or later report sections as assertion evidence.
    details = re.split(r'(?m)^(?:Test run aborted|YAML execution failed:|Report:|\s*✘ )',
                       log[failed[0].end():failed[0].end()+600], maxsplit=1)[0]
    context = error + details
    if (case == 'D45' and '邀请打印' in context and
            (('邀请打印' in error and '未找到' in error) or
             (error.startswith('failed to locate element:') and
              (attempt.get('platform'), step) in {('android','6'), ('ios','4')}))):
        return '未定位邀请打印入口，请核对活动开放条件和个人页。'
    if case == 'D59' and step == '14' and error.startswith('waitFor timeout:'):
        return '片尾未确认，请核对播放器进度、结束状态和返回入口。'
    if error == 'XML parse error: Missing required field: data-json':
        return '模型响应缺少 data-json，执行器无法解析。请核对最后一步是否已执行，避免重复操作。'
    if (case == 'D14' and error.startswith('waitFor timeout:') and
            '小程序意外退出，请稍候重试' in error and '弹窗' in error):
        return '微信导入时识别到小程序意外退出提示，请核对弹窗和小程序状态。'
    if 'Incomplete planning response' in error:
        return '模型未返回可执行操作，请核对原始回放，勿重复点击。'
    if not error.startswith(('waitFor timeout:', 'Assertion failed', 'AI assertion failed')):
        return ''
    if (case == 'D52' and step in ('6','7') and
            ('9888E0094F2A' in context or '当前设备' in context)):
        return '请分别核对指定打印机完整编号和服务中心问题分类，不切换设备。'
    if ((case == 'D48' and step in ('6','7','9')) or (case == 'D54' and step in ('4','9','10'))):
        if '9888E0094F2A' in context or 'EP3' in context:
            return '请核对指定打印机及当前页面内容，不自动切换设备。'
    if (case in {'D46', 'D47', 'D58', 'D62'} and
            (attempt.get('platform'), step) in {('android','7'), ('ios','8'), ('ios','9')} and
            ('当前设备' in error or '9888E0094F2A' in error)):
        return '指定打印机身份未核实，请查看当前设备选中行及完整编号，不自动切换设备。'
    if case == 'D41' and step in ('17','18') and '套娃' in log:
        if 'ZXB_DAILY_CHECK D41 ' in log or ('套娃.stl' not in log and '预计用料' not in log):
            return '请核对是否打开可爱套娃、收藏星标是否已选中、套娃分盘是否加载。'
        return '旧基线使用固定模型版本参数，请保留原始结果并按收藏流程复测。'
    if case == 'D44' and step in ('6', '7', '14', '15', '20', '25', '26') and '关节龙' in log and '首条' in log:
        return '旧基线依赖固定首条模型，请核对历史数据变化及记录归属。'
    if case == 'D44' and step in ('6', '7', '20', '25', '26') and '昵称' in log:
        return '请核对首屏用户名栏和打印编号。仅凭显示名无法判定账号身份。'
    if case == 'D44' and step in ('14', '15'):
        return '请核对只看本人筛选状态、当前账号、可见记录及打印编号。'
    return ''
