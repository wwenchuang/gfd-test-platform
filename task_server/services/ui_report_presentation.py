"""Concise release-application reports derived only from a frozen batch snapshot."""
import re
from datetime import datetime, timedelta, timezone

from .mobile_ui_edition import APP_EDITIONS, device_edition
from .ui_business_outcome import SEARCH_SAMPLE_HINT, SEARCH_TASK, daily_diagnosis, entry_blocker, is_preflight_blocked

ZONE = timezone(timedelta(hours=8))
RESULTS = {'passed': '通过', 'success': '通过', 'failed': '未通过', 'timeout': '超时',
           'cancelled': '已取消', 'interrupted': '执行中断', 'blocked': '未执行',
           'queued': '未执行', 'pending': '未执行', 'skipped': '未执行',
           'running': '未完成', 'cancelling': '正在停止'}


def _ui_edition(app, meta, device):
    # Historical snapshots without a captured package retain the original labels.
    packages = [item.get('package') for item in device.get('app_versions') or []]
    packages.append(meta.get('app_package'))
    editions = {APP_EDITIONS[p] for p in packages if isinstance(p, str) and p in APP_EDITIONS}
    if not editions:
        return None
    editions.update(filter(None, (APP_EDITIONS.get(app), device_edition(device.get('model')))))
    return next(iter(editions)) if len(editions) == 1 else '端别待核'


def safe_text(value):
    value = re.sub(r'[\x00-\x1f\x7f]', ' ', str(value or ''))
    return value.translate(str.maketrans({'<': '＜', '>': '＞', '|': '｜', '[': '［', ']': '］',
        '`': '｀', '*': '＊', '_': '＿', '#': '＃', '!': '！', '\\': '＼'}))


def date(value):
    return datetime.fromtimestamp(value / 1e9, ZONE).strftime('%Y年%m月%d日 %H:%M:%S') if value else '未记录'


def _name(value, fallback):
    value = str(value or '').strip()
    return fallback if not value or re.fullmatch(r'[a-zA-Z0-9_]+(?:\.[a-zA-Z0-9_]+){2,}', value) else value


# The stored baseline can predate an adjustment. Only a matching, complete
# Runner log line may change the displayed expectation, never the outcome.
_DAILY_EXPECTATIONS = {
    'D41': ('套娃',
            'ZXB_DAILY_CHECK D41 aiAssert 可爱套娃详情的收藏星标为橙色实心（已收藏），打印分盘区域可见「套娃」分盘，页面没有加载失败提示',
            '收藏分类可切换，打开可爱套娃后显示已收藏及套娃分盘，返回后保留原列表位置。'),
    'D06': ('套装单球',
            'ZXB_DAILY_CHECK D06 aiAssert 构建板只有一个保龄球球体，没有球瓶。底部缩放为 100%，X、Y、Z 三轴尺寸清晰可读且均为正数，页面无加载错误',
            '选择保龄球套装的单球文件，构建板只有单球，缩放为 100%，三轴尺寸均为正数。'),
    'D62': ('设备推荐首张', 'ZXB_RECOMMEND captured',
            '指定设备推荐首张模型与打开的主模型标题一致，分盘或文件卡片有缩略图和名称，返回后设备及推荐内容可见。'),
    'D58': ('最近打印', 'ZXB_RECENT_CHECK captured',
            '核对指定设备的最近打印首张卡片、全部记录首条以及返回后的模型名一致。'),
    'D59': ('机器操作视频',
            'ZXB_DAILY_CHECK D59 aiAssert 教学片尾显示播放键，已播时长大于零，剩余为 0:00 或 -0:00，画面是智小白片尾，不能是暂停在中途',
            '取放打印平台教程自然播完，已播时长大于零且剩余为零，关闭后返回课程并核对学习状态及模型打印分组。'),
}


_SEARCH_RECEIPTS = {
    'ZXB_DAILY_CHECK D42 aiWaitFor 创作记录页面，搜索框显示搜索创作标题占位文字，列表同时有含「版」和不含「版」的记录'
    '。只核对应用顶部搜索框和记录列表，忽略输入法候选、剪贴板建议和键盘字符。网络错误或内容不可辨认均不通过。',
    'ZXB_SEARCH_CHECK start',
}


def _daily_expectation(name, attempt, fallback):
    rule = _DAILY_EXPECTATIONS.get(name.split()[0])
    if rule and rule[0] in name:
        stdout = (attempt.get('result') or {}).get('stdout')
        if rule[1] in str(stdout or '').splitlines():
            return rule[2]
    return fallback


def _readonly_qa_receipt(lines, metadata):
    # Only accept the Runner's preamble for this attempt, never the plan,
    # the selected build or fragments in the later business transcript.
    first = '只读核对当前安装版的接口、网页环境和登录状态'
    done = '已只读核验 QA 接口、网页环境及登录状态'
    if not lines or lines[0] != first or done not in lines:
        return None
    if not metadata.get('qa_account_mask'):
        return done
    account_checks = ('已核对指定账号显示的手机号首三位和末四位',
                      'iPhone 仅显示手机号前 3 后 2 位，已匹配并使用本次登录确认')
    matches = [line for line in lines[1:lines.index(done)] if line in account_checks]
    return done + '；' + matches[0] if len(matches) == 1 else None


def build_presentation(snapshot):
    attempts = snapshot.get('attempts') or []
    app = _name(snapshot.get('app_name'), '应用').replace('测试报告', '').strip() or '应用'
    scope = {'smoke': '专项冒烟', 'remaining': '专项后续用例', 'restore': '环境恢复'}.get(snapshot.get('special_phase'))
    title = app + (' ' if app != '应用' else '') + (scope + '报告' if scope else '发布测试报告')
    cases = {a['case_id'] for a in attempts}
    business = [a for a in attempts if not is_preflight_blocked(a) and a.get('started_ns')]
    blocked = sum(is_preflight_blocked(a) for a in attempts)
    executed = {a['case_id'] for a in business}
    passed = sum(a.get('status') in ('passed', 'success') for a in business)
    failed = sum(a.get('status') in ('failed', 'timeout') for a in business)
    incomplete = len(attempts) - passed - failed
    if failed:
        outcome, conclusion = 'failed', '本次测试未通过。请处理未通过项并复测后，再确认发布条件。'
    elif attempts and not incomplete and len(executed) == len(cases):
        outcome, conclusion = 'passed', '本次测试通过，所测范围满足本次发布验证要求。'
    else:
        outcome, conclusion = 'incomplete', '本次测试未完成，尚不能形成通过结论。请补齐未完成项。'
    if scope:
        verdict = {'passed': '通过', 'failed': '未通过', 'incomplete': '未完成'}[outcome]
        conclusion = f'{scope}{verdict}。本报告仅记录{scope}结果，不能作为整版发布结论。'
    if blocked:
        hints = [hint for a in attempts if (hint := entry_blocker(a))]
        if SEARCH_SAMPLE_HINT in hints:
            label = '数据受阻' if hints.count(SEARCH_SAMPLE_HINT) == blocked else '预检受阻'
        else:
            label = '启动受阻' if len(hints) == blocked else '预检受阻'
        conclusion = f'{label} {blocked} 次，业务执行 {len(executed)} 条。' + conclusion
    owner = str(snapshot.get('owner_display_name') or '未记录')
    coverage, environments, concerns, test_versions = [], [], [], []
    targets_by_platform, target_order = {}, {}
    def target_key(target):
        return tuple(str(target.get(key) or '') for key in ('platform', 'runner_id', 'device_id'))
    # Prefer the frozen selection order; legacy snapshots fall back to first appearance.
    for target in (snapshot.get('selection') or {}).get('targets') or []:
        target_order.setdefault(target_key(target), len(target_order) + 1)
    for index, attempt in enumerate(attempts, 1):
        meta, device = attempt.get('metadata') or {}, attempt.get('device_snapshot') or {}
        name = _name(meta.get('task_name'), f'用例 {index}')
        scenario = str(meta.get('goal') or name + '（未填写独立场景说明）')
        expected = str(meta.get('expected') or '；'.join(attempt.get('expectations') or []) or '未填写')
        if snapshot.get('app_id') == 'com.kfb.model':
            if (name == SEARCH_TASK and attempt.get('platform') in ('ios', 'android')
                    and _SEARCH_RECEIPTS.intersection(str((attempt.get('result') or {}).get('stdout') or '').splitlines())):
                scenario = '以创作列表中含「版」和不含「版」的实际标题为对照，核对搜索、清空与重新进入。'
                expected = ('搜索「版」命中原记录且可见结果标题均含「版」，搜索「9」显示无结果。'
                            '两次清空和重新进入后搜索框均为空，原不含「版」的对照记录恢复显示。')
            else:
                expected = _daily_expectation(name, attempt, expected)
        result = RESULTS.get(attempt.get('status'), '状态待确认') if attempt.get('started_ns') else '未执行'
        if is_preflight_blocked(attempt):
            hint = entry_blocker(attempt)
            label = '数据受阻' if hint == SEARCH_SAMPLE_HINT else '启动受阻'
            result = (label + '，' + hint) if hint else '预检阻塞，业务未执行'
        attempt_no = int(attempt.get('attempt_no') or 1)
        platform = {'ios': '苹果系统', 'android': '安卓系统'}.get(attempt.get('platform'), '系统未记录')
        edition = _ui_edition(snapshot.get('app_id'), meta, device)
        phone = str(device.get('label') or device.get('model') or '测试设备')
        phone = re.sub(r'(?i)apple\s*', '', phone)
        phone = re.sub(r'(?i)iphone\s*', '苹果 ', phone)
        phone = phone.replace('Pro Max', '专业大屏版').replace('Pro', '专业版').replace('Plus', '大屏版')
        version = device.get('ios_version') or device.get('android_version') or device.get('os_version') or '版本未记录'
        app_versions = []
        # The execution contract freezes only the selected app's installed version.
        for item in device.get('app_versions') or []:
            version_text = str(item.get('version_name') or '未获取')
            build = item.get('version_code')
            if build is not None and str(build).strip():
                version_text += f'（构建号 {build}）'
            app_versions.append(version_text)
        apps = '、'.join(app_versions) or '未获取'
        app_platform = {'ios': '苹果端', 'android': '安卓端'}.get(attempt.get('platform'), '平台未记录')
        if edition:
            app_platform += ' · ' + edition
        tested_version = f'{app_platform} {apps}'
        if tested_version not in test_versions:
            test_versions.append(tested_version)
        environment = f'{phone}，{platform} {version}；应用版本 {apps}'
        if edition:
            environment += ' · ' + edition
        selection=snapshot.get('selection') or {}
        desired=selection.get('runtime_environment') or (selection.get('expected_build') or {}).get('environment')
        labels={'qa':'测试','h5_pre':'网页预发布','production':'正式'}
        if desired in labels:
            label=labels[desired]
            lines=str((attempt.get('result') or {}).get('stdout') or '').splitlines()
            allowed=('已核验当前环境为'+label,'切换后已关闭并重启 App，回读环境为'+label)
            if meta.get('qa_observe') is True:
                proof = _readonly_qa_receipt(lines, meta) if desired == 'qa' else None
            else:
                proof = next((line for line in lines if line in allowed), None)
            proof = proof or '未取得真机核验回执'
            environment+='；所选环境 '+('预发布环境（H5）' if desired=='h5_pre' else label+'环境')+'；'+proof
        fixture = (attempt.get('result') or {}).get('fixture_preflight') or {}
        if fixture.get('current_name'):
            models = [f"{model['name']}（{model['components']} 个组件）" for model in
                      fixture.get('samples', {}).values() if model.get('name') and model.get('components') is not None]
            notes = [fixture['current_name'], fixture.get('station_status'), *models, fixture.get('first_visit')]
            scenario += '。真机前置检查 · ' + ' · '.join(filter(None, notes))
        key = target_key(attempt)
        target_order.setdefault(key, len(target_order) + 1)
        targets_by_platform.setdefault(platform, set()).add(key)
        coverage.append({'case_name': name, 'scenario': scenario, 'expected': expected, 'result': result,
                         'attempt_no': attempt_no, 'platform': attempt.get('platform'),
                         'platform_label': platform, 'target_label': platform, 'ui_edition': edition,
                         'environment': environment})
    for attempt, row in zip(attempts, coverage):
        # Bind compact row labels to full frozen environments in the overview.
        environment = row['environment']
        if len(targets_by_platform[row['platform_label']]) > 1:
            ordinal = target_order[target_key(attempt)]
            row['target_label'] += f'，设备 {ordinal}'
            environment = f'设备 {ordinal}：{environment}'
        if row['ui_edition']:
            row['target_label'] += ' · ' + row['ui_edition']
        if environment not in environments:
            environments.append(environment)
        if row['result'] != '通过':
            reason = daily_diagnosis(attempt) or str(attempt.get('block_message') or '').strip()
            # Raw diagnostics remain in the private snapshot/evidence, not in the release brief.
            detail=str((attempt.get('result') or {}).get('stderr') or '').strip()
            if detail.startswith('环境预检阻塞：'):
                reason=safe_text(detail[:160])
            if not re.search(r'[\u4e00-\u9fff]', reason):
                reason = '未开始执行，本场景尚未验证。' if not attempt.get('started_ns') else '请在平台查看本次执行证据，确认原因后复测。'
            concerns.append(f"{row['case_name']}（{row['target_label']}）：{row['result']}。{reason}")
    summary = f'{title}：测试版本 {"；".join(test_versions) or "未获取"}。{owner}执行 {len(executed)} 条用例，共 {len(attempts)} 次尝试；通过 {passed} 项，未通过 {failed} 项，未完成 {incomplete} 项。{conclusion}'
    return {'schema_version': 1, 'title': title, 'owner': owner, 'time_range': f"{date(snapshot.get('started_ns'))} 至 {date(snapshot.get('finished_ns'))}（北京时间）",
            'test_versions': test_versions,
            'conclusion_icon': {'passed':'✅', 'failed':'❌', 'incomplete':'⏳'}[outcome],
            'conclusion_status': outcome, 'conclusion': conclusion, 'summary': summary,
            'case_count': len(cases), 'executed_cases': len(executed), 'attempt_count': len(attempts),
            'blocked_count': blocked, 'passed_count': passed, 'failed_count': failed, 'incomplete_count': incomplete,
            'coverage': coverage, 'environments': environments, 'concerns': concerns,
            'is_rerun': bool((snapshot.get('selection') or {}).get('rerun_of'))}


def render_markdown(view):
    text = safe_text
    lines = [f"# {text(view['title'])}", '', '## '+view['conclusion_icon']+' 测试结论', text(view['conclusion']),
             f"本次共 {view['case_count']} 条用例，已执行 {view['executed_cases']} 条；通过 {view['passed_count']} 项，未通过 {view['failed_count']} 项，未完成 {view['incomplete_count']} 项。",
             '', '## 📋 测试概况', f"测试版本：{text('；'.join(view['test_versions']) or '未获取')}",
             f"执行人：{text(view['owner'])}", f"测试时间：{text(view['time_range'])}"]
    for environment in view['environments']:
        lines.append('测试环境：' + text(environment))
    if view['is_rerun']:
        lines.append('本报告为复测结果；原测试结果保留在平台中。')
    lines += ['', '## 🎯 覆盖场景及结果', '| 测试用例 | 覆盖场景与预期 | 结果 |', '| --- | --- | --- |']
    for item in view['coverage']:
        target = item.get('target_label') or {'ios': '苹果系统', 'android': '安卓系统'}.get(item.get('platform'), '系统未记录')
        name = item['case_name'] + f'（{target}）' + (f"（第 {item['attempt_no']} 次）" if item['attempt_no'] > 1 else '')
        scope = item['scenario'] + '；预期：' + item['expected']
        lines.append('| ' + ' | '.join(map(text, [name, scope, item['result']])) + ' |')
    if view['concerns']:
        lines += ['', '## ⚠️ 需关注事项'] + ['- ' + text(item) for item in view['concerns']]
    lines += ['', '本结论仅针对上述应用版本与测试范围。相关执行证据保留在平台，供复核。']
    return '\n'.join(lines)
