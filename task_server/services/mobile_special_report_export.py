"""Read a single frozen 勋章分享 workbench Markdown export, without running a test.

The export has no batch or package file ID. Matching these and the requested
requirement with the workbench receipt remains the caller's responsibility.
"""
import re
from datetime import datetime

from .mobile_qa_scenarios import cases_for
from .ui_report_presentation import safe_text


_SCOPES = {'smoke': '专项冒烟', 'remaining': '专项后续用例', 'restore': '环境恢复'}
_TARGETS = {'android': ('安卓端', '安卓系统'), 'ios': ('苹果端', '苹果系统')}
_RESULTS = {'通过': 'passed', '未通过': 'failed', '超时': 'failed', '预检阻塞，业务未执行': 'blocked',
            '已取消': 'incomplete', '执行中断': 'incomplete', '未执行': 'incomplete',
            '未完成': 'incomplete', '正在停止': 'incomplete', '状态待确认': 'incomplete'}
_VERDICTS = {'passed': ('✅', '通过'), 'failed': ('❌', '未通过'), 'incomplete': ('⏳', '未完成')}
_RESTORE = {'恢复原环境与首页检查': '智小白3D首页能看到底部导航「我的」，无登录或崩溃提示'}
_TIME = '%Y年%m月%d日 %H:%M:%S'
_STAMP = r'[0-9]{4}年[0-9]{2}月[0-9]{2}日 [0-9]{2}:[0-9]{2}:[0-9]{2}'
_RERUN = '本报告为复测结果；原测试结果保留在平台中。'
_FOOTER = '本结论仅针对上述应用版本与测试范围。相关执行证据保留在平台，供复核。'


def _require(condition, field):
    if not condition:
        raise ValueError('invalid_mobile_special_export_' + field)


def _scope_cases(phase, platform):
    if phase == 'restore':
        return _RESTORE
    # Use only the platform's fixed, reviewed scenario catalogue. Never trust
    # a report title or turn any downloaded step into an execution request.
    rows = cases_for('7170091271', platform)
    selected = rows[:1] if phase == 'smoke' else rows[1:]
    return {safe_text(row['title']): safe_text(row['expected']) for row in selected}


def _value(line, label):
    value = line.removeprefix(label + '：')
    _require(value != line and value.strip() and safe_text(value) == value, 'metadata')
    return value


def _time_range(line):
    match = re.fullmatch(rf'({_STAMP}) 至 ({_STAMP})（北京时间）', _value(line, '测试时间'))
    _require(match, 'time')
    start, end = (datetime.strptime(stamp, _TIME) for stamp in match.groups())
    _require(start <= end, 'time_order')
    return start, end


def _environments(lines, phase, os_label, app, catalog):
    """One special targets one phone. Different attempts can have different receipts."""
    _require(lines and len(lines) == len(set(lines)), 'environment')
    phone = target = None
    verified = True
    direct = False
    borrowed = {}
    for line in lines:
        device, sep, proof = line.partition('；所选环境 ')
        match = re.fullmatch(r'([^；]+)，' + os_label + r' ([^；]+)；应用版本 ' + re.escape(app), device)
        _require(match and not device.startswith('设备 ') and (not phone or phone == device), 'device')
        phone = device
        if not sep:
            verified = False
            continue
        selected, sep, receipt = proof.partition('；')
        label = {'测试环境': '测试', '正式环境': '正式', '预发布环境（H5）': '网页预发布'}.get(selected)
        _require(label and sep and (not target or target == label), 'environment')
        _require((phase == 'restore') == (label != '测试'), 'environment_scope')
        target = label
        if receipt == '未取得真机核验回执':
            verified = False
        elif receipt in ('已核验当前环境为' + label, '切换后已关闭并重启 App，回读环境为' + label):
            direct = True
        else:
            match = re.fullmatch(r'「(.+)」沿用「(.+)」已核验的测试环境回执', receipt)
            _require(phase == 'remaining' and match and match[1] in catalog and match[2] in catalog
                     and match[1] != match[2] and match[1] not in borrowed, 'environment_receipt')
            borrowed[match[1]] = match[2]
    _require(not borrowed or (direct and not set(borrowed).intersection(borrowed.values())),
             'environment_reference')
    return verified and direct


def _attempts(lines, catalog, os_label):
    attempts, concerns, last = [], [], {}
    for line in lines:
        cells = line.split(' | ')
        _require(line.startswith('| ') and line.endswith(' |') and len(cells) == 3, 'table')
        label, content, result = cells[0][2:], cells[1], cells[2][:-2]
        match = re.fullmatch(r'(.+)（' + os_label + r'）(?:（第 ([1-9][0-9]{0,8}) 次）)?', label)
        _require(match and result in _RESULTS, 'attempt')
        title = match[1]
        number = int(match[2] or 1)
        _require(number == last.get(title, 0) + 1 and not (match[2] and number == 1), 'attempt_order')
        last[title] = number
        _require(title in catalog and content == title + '；预期：' + catalog[title], 'scenario')
        state = _RESULTS[result]
        if state != 'passed':
            concerns.append(f'{title}（{os_label}）：{result}。')
        attempts.append(dict(title=title, status=state, expected=catalog[title], attempt_no=number,
                             executed=state != 'blocked' and result != '未执行', result=result))
    _require(set(last) == set(catalog), 'scope')
    return attempts, concerns


def _tally(attempts):
    return dict(case_count=len({a['title'] for a in attempts}),
                executed_cases=len({a['title'] for a in attempts if a['executed']}),
                attempt_count=len(attempts),
                passed_count=sum(a['status'] == 'passed' for a in attempts),
                failed_count=sum(a['status'] == 'failed' for a in attempts),
                blocked_count=sum(a['status'] == 'blocked' for a in attempts),
                incomplete_count=sum(a['status'] in ('incomplete', 'blocked') for a in attempts))


def _check_verdict(lines, scope, counts):
    n, executed = counts['case_count'], counts['executed_cases']
    attempts, blocked = counts['attempt_count'], counts['blocked_count']
    passed, failed, incomplete = counts['passed_count'], counts['failed_count'], counts['incomplete_count']
    status = 'failed' if failed else 'incomplete' if incomplete else 'passed'
    icon, label = _VERDICTS[status]
    prefix = f'预检受阻 {blocked} 次，业务执行 {executed} 条。' if blocked else ''
    conclusion = prefix + f'{scope}{label}。本报告仅记录{scope}结果，不能作为整版发布结论。'
    _require(lines[:2] == [f'## {icon} 测试结论', conclusion], 'verdict')
    # The two supported workbench renderers differ only in how they print totals.
    _require(lines[2] in (
        f'共 {n} 条用例，已执行 {executed} 条。尝试记录 {attempts} 次，通过 {passed} 次，未通过 {failed} 次，未完成 {incomplete} 次。',
        f'本次共 {n} 条用例，已执行 {executed} 条；通过 {passed} 项，未通过 {failed} 项，未完成 {incomplete} 项。'
    ), 'counts')
    return 'blocked' if blocked == attempts else status


def parse_export(text, phase, platform):
    """Validate the Markdown grammar and cross-check its phase, target, rows and totals.

    Return attempts in source order. counts mirrors the export, including retries.
    business_counts excludes restoration. A stage result is not a release decision.
    """
    _require(isinstance(text, str) and type(phase) is str and phase in _SCOPES
             and type(platform) is str and platform in _TARGETS, 'binding')
    scope = _SCOPES[phase]
    client, system = _TARGETS[platform]
    lines = text.removeprefix('\ufeff').replace('\r\n', '\n').rstrip('\n').split('\n')
    _require(len(lines) >= 17 and lines[:2] == [f'# 智小白3D {scope}报告', '']
             and lines[5:7] == ['', '## 📋 测试概况'] and lines[-2:] == ['', _FOOTER], 'structure')
    version = _value(lines[7], '测试版本')
    app = version.removeprefix(client + ' ')
    _require(app != version and re.fullmatch(r'[^；、（）]+(?:（构建号 [^；、（）]+）)?', app), 'version')
    owner = _value(lines[8], '执行人')
    start, end = _time_range(lines[9])
    i = 10
    environments = []
    while i < len(lines) and lines[i].startswith('测试环境：'):
        environments.append(_value(lines[i], '测试环境'))
        i += 1
    catalog = _scope_cases(phase, platform)
    verified = _environments(environments, phase, system, app, catalog)
    rerun = lines[i:i+1] == [_RERUN]
    i += int(rerun)
    _require(lines[i:i+4] == ['', '## 🎯 覆盖场景及结果', '| 测试用例 | 覆盖场景与预期 | 结果 |',
                             '| --- | --- | --- |'], 'header')
    i += 4
    first = i
    while i < len(lines) and lines[i].startswith('| '):
        i += 1
    attempts, prefixes = _attempts(lines[first:i], catalog, system)
    _require(len(environments) <= len(attempts), 'environment_count')
    _require(phase != 'restore' or len(attempts) == 1, 'recovery_count')
    counts = _tally(attempts)
    status = _check_verdict(lines[2:5], scope, counts)
    risks = []
    if prefixes:
        _require(lines[i:i+2] == ['', '## ⚠️ 需关注事项'], 'risks')
        i += 2
        for prefix in prefixes:
            _require(i < len(lines) and lines[i].startswith('- ' + prefix), 'risk_binding')
            risk = lines[i][2:]
            _require(safe_text(risk) == risk and risk[len(prefix):].strip(), 'risk_text')
            if re.match(r'(环境预检|覆盖安装|安装预检)阻塞：', risk[len(prefix):]):
                _require(prefix.endswith('预检阻塞，业务未执行。'), 'preflight_conflict')
            risks.append(risk)
            i += 1
    _require(i == len(lines) - 2, 'trailing')
    business = phase != 'restore'
    summary = lines[3] + lines[4]
    for case in attempts:
        case['business'] = business and case['executed']
    if not verified:
        risks.append('未取得完整真机环境核验回执，请在平台核对原始记录。')
        if status == 'passed':
            status = 'incomplete'
            summary = f'{scope}步骤显示通过，环境回执不足，尚不能确认。' + lines[4]
    if '未获取' in app or '（构建号 ' not in app:
        risks.append('报告缺少应用版本或构建号，无法确认目标安装包。')
        if status == 'passed':
            status = 'incomplete'
            summary = f'{scope}步骤显示通过，缺少版本或构建号，尚不能确认。' + lines[4]
    if phase == 'restore':
        risks.append('恢复只核对原环境及首页，不计入业务测试结果。')
    elif phase == 'remaining':
        risks.append('保存成功提示和返回详情不能证明相册原图已核对。')
        risks.append('微信好友与朋友圈只核对预览和预填，不能证明已发送或发表。')
    return dict(phase=phase, platform=platform, title=lines[0][2:], status=status, cases=attempts,
                start=start.strftime('%H:%M:%S'), end=end.strftime('%H:%M:%S'),
                start_date=start.date().isoformat(), end_date=end.date().isoformat(),
                environment='\n'.join(environments), environment_verified=verified,
                version=version, owner=owner, summary=summary, risks=risks, rerun=rerun,
                counts=counts, business_counts=_tally([a for a in attempts if a['business']]))

