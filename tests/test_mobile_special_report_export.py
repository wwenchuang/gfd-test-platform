"""Workstation report grammar and evidence boundaries. No device or file access."""
from copy import deepcopy

import pytest

from task_server.services import ui_report_presentation as renderer
from task_server.services.mobile_qa_scenarios import cases_for
from task_server.services.mobile_special_report_export import parse_export


# Actual blocked Android QA download, with no execution identifiers or account secrets.
BLOCKED = """# 智小白3D 专项冒烟报告

## ⏳ 测试结论
预检受阻 1 次，业务执行 0 条。专项冒烟未完成。本报告仅记录专项冒烟结果，不能作为整版发布结论。
共 1 条用例，已执行 0 条。尝试记录 1 次，通过 0 次，未通过 0 次，未完成 1 次。

## 📋 测试概况
测试版本：安卓端 2.0.8（构建号 61）
执行人：管理员
测试时间：2026年12月16日 10:31:35 至 2026年12月16日 10:31:50（北京时间）
测试环境：HUAWEI P40 专业版，安卓系统 12；应用版本 2.0.8（构建号 61）；所选环境 测试环境；未取得真机核验回执

## 🎯 覆盖场景及结果
| 测试用例 | 覆盖场景与预期 | 结果 |
| --- | --- | --- |
| 月挑战勋章分享海报与关闭（安卓系统） | 月挑战勋章分享海报与关闭；预期：回到原月挑战勋章详情页，勋章图案、名称及「炫一下」可见，分享面板已消失 | 预检阻塞，业务未执行 |

## ⚠️ 需关注事项
- 月挑战勋章分享海报与关闭（安卓系统）：预检阻塞，业务未执行。环境预检阻塞：当前界面不属于目标应用。业务冒烟未执行。

本结论仅针对上述应用版本与测试范围。相关执行证据保留在平台，供复核。"""


def _report(phase='smoke', platform='ios', statuses=('passed',), *, missing=False, retry=False):
    catalog = cases_for('7170091271', platform)
    cases = catalog[:1] if phase == 'smoke' else catalog[1:]
    if phase == 'restore':
        cases = [{'id': 'restore', 'title': '恢复原环境与首页检查',
                  'expected': '智小白3D首页能看到底部导航「我的」，无登录或崩溃提示'}]
    env, label = ('production', '正式') if phase == 'restore' else ('qa', '测试')
    snap = {'app_name': '智小白3D', 'owner_display_name': '管理员', 'special_phase': phase,
            'started_ns': 1791889020000000000, 'finished_ns': 1791889080000000000,
            'selection': {'runtime_environment': env}, 'attempts': []}
    for index, meta in enumerate(cases):
        status = statuses[index] if index < len(statuses) else statuses[-1]
        attempt = dict(case_id=meta['id'], job_id=f'job-{index}', attempt_no=1, platform=platform,
                       status=status, started_ns=None if status == 'skipped' else snap['started_ns'],
                       finished_ns=snap['finished_ns'],
                       metadata=dict(task_name=meta['title'], goal=meta['title'], expected=meta['expected']),
                       device_snapshot=dict(label='iPhone 13' if platform == 'ios' else 'P40',
                                            os_version='16.2', app_versions=[dict(version_name='2.0.8', version_code='61')]),
                       result=dict(stdout='' if missing else '已核验当前环境为' + label),
                       block_message='预期未满足 | 请核对 <报告> [步骤] #1')
        snap['attempts'].append(attempt)
    if retry:
        second = deepcopy(snap['attempts'][0])
        second.update(attempt_no=2, status='passed', job_id='retry')
        snap['attempts'].append(second)
    return renderer.render_markdown(renderer.build_presentation(snap))


def test_real_blocker():
    parsed = parse_export('\ufeff' + BLOCKED.replace('\n', '\r\n') + '\r\n', 'smoke', 'android')
    assert parsed['start'] == '10:31:35' and parsed['end'] == '10:31:50'
    assert parsed['cases'][0]['title'] == '月挑战勋章分享海报与关闭'
    assert parsed['cases'][0]['status'] == parsed['status'] == 'blocked'
    assert parsed['counts']['blocked_count'] == 1
    assert parsed['business_counts']['executed_cases'] == parsed['business_counts']['failed_count'] == 0
    assert '预检受阻 1 次' in parsed['summary'] and 'HUAWEI P40' in parsed['environment']
    assert '当前界面不属于目标应用' in parsed['risks'][0]


@pytest.mark.parametrize('phase', ['smoke', 'remaining', 'restore'])
@pytest.mark.parametrize('platform', ['android', 'ios'])
def test_real_renderer(phase, platform):
    data = parse_export(_report(phase, platform), phase, platform)
    assert data['phase'] == phase and data['platform'] == platform
    assert len(data['cases']) == (3 if phase == 'remaining' else 1)
    assert data['status'] == 'passed' and data['environment_verified']
    assert data['business_counts']['passed_count'] == {'smoke': 1, 'remaining': 3, 'restore': 0}[phase]
    assert data['cases'][0]['business'] == (phase != 'restore')
    if phase == 'restore':
        assert not any(data['business_counts'].values())
    if phase == 'remaining':
        assert any('相册原图' in v for v in data['risks'])
        assert any('发送' in v for v in data['risks'])


@pytest.mark.parametrize('raw,expected,executed', [
    ('failed', 'failed', 1), ('timeout', 'failed', 1), ('cancelled', 'incomplete', 1),
    ('interrupted', 'incomplete', 1), ('skipped', 'incomplete', 0), ('blocked', 'blocked', 0),
])
def test_attempt_state(raw, expected, executed):
    result = parse_export(_report(statuses=[raw]), 'smoke', 'ios')
    assert result['cases'][0]['status'] == expected
    assert result['counts']['executed_cases'] == executed
    assert '｜' in result['risks'][0] and '＜报告＞' in result['risks'][0]


def test_retry_preserves_both_attempts_and_failure():
    result = parse_export(_report(statuses=['failed'], retry=True), 'smoke', 'ios')
    assert result['counts']['case_count'] == 1
    assert result['counts']['attempt_count'] == 2
    assert [x['status'] for x in result['cases']] == ['failed', 'passed']
    assert result['status'] == 'failed'


def test_count_and_proof_boundaries():
    data = parse_export(_report('remaining', statuses=['passed','timeout','blocked']), 'remaining','ios')
    assert data['counts']['blocked_count'] == 1
    assert data['counts']['executed_cases'] == 2 and data['counts']['failed_count'] == 1
    assert data['status'] == 'failed'
    restore = parse_export(_report('restore', missing=True), 'restore','ios')
    assert not restore['environment_verified'] and restore['status'] == 'incomplete'
    assert not any(restore['business_counts'].values())


@pytest.mark.parametrize('old,new', [
    ('智小白3D','其他应用'), ('专项冒烟报告','发布测试报告'), ('专项冒烟报告','环境恢复报告'),
    ('专项冒烟未完成','专项冒烟通过'), ('⏳','✅'), ('已执行 0','已执行 1'), ('预检受阻 1','预检受阻 2'),
    ('业务执行 0','业务执行 1'), ('共 1','共 2'), ('记录 1 次','记录 2 次'), ('未通过 0','未通过 1'),
    ('10:31:50','10:30:50'), ('12月16日','02月31日'), ('安卓端','苹果端'), ('安卓系统 12','苹果系统 12'),
    ('应用版本 2.0.8','应用版本 2.0.7'), ('测试环境；未取得','正式环境；未取得'),
    ('安卓系统）','苹果系统）'), ('月挑战勋章分享海报与关闭','恢复原环境与首页检查'),
    ('分享面板已消失','已发布到朋友圈'), ('| 预检阻塞，业务未执行 |','| 通过 |'),
    ('| 预检阻塞，业务未执行 |','| 未执行 |'), ('| 预检阻塞，业务未执行 |','| 未通过 |'),
    ('环境预检阻塞：当前界面','环境预检阻塞：|当前界面'), ('需关注事项','需注意事项'), ('供复核。','供复核。\n额外文字'),
])
def test_reject_malformed_or_cross_bound(old,new):
    assert old in BLOCKED
    with pytest.raises(ValueError):
        parse_export(BLOCKED.replace(old,new), 'smoke','android')


@pytest.mark.parametrize('phase,platform', [('restore','android'),('remaining','android'),('smoke','ios'),
                                             ('report','android'),('smoke','linux'),(None,None)])
def test_bad_binding(phase,platform):
    with pytest.raises(ValueError):
        parse_export(BLOCKED, phase, platform)


def test_repeated_content_or_tampered_retry():
    text = _report(statuses=['failed'],retry=True)
    for invalid in (text + '\n' + text, text.replace('（第 2 次）',''), text.replace('（第 2 次）','（第 3 次）')):
        with pytest.raises(ValueError):
            parse_export(invalid, 'smoke','ios')


def test_blocked_and_unstarted_have_no_business_rows():
    for raw in ('blocked', 'skipped'):
        data = parse_export(_report(statuses=[raw]), 'smoke', 'ios')
        assert data['counts']['attempt_count'] == 1
        assert not any(data['business_counts'].values())
        assert not data['cases'][0]['business']


def test_reject_old_failure_with_contradictory_blocker():
    text = _report(statuses=['failed']).replace('未通过。预期未满足', '未通过。环境预检阻塞：')
    with pytest.raises(ValueError, match='preflight_conflict'):
        parse_export(text,'smoke','ios')


def test_restore_selects_its_original_scope_and_proof():
    text = _report('restore').replace('正式环境；','预发布环境（H5）；').replace('环境为正式','环境为网页预发布')
    assert parse_export(text, 'restore','ios')['environment_verified']
    with pytest.raises(ValueError):
        parse_export(text.replace('环境为网页预发布','环境为正式'), 'restore','ios')
    with pytest.raises(ValueError):
        parse_export(_report('restore',retry=True), 'restore','ios')


def test_environment_reference_needs_an_actual_source():
    text = _report('remaining')
    env = next(x for x in text.splitlines() if x.startswith('测试环境：'))
    borrowed = env.replace('已核验当前环境为测试',
                           '「微信好友 · 勋章图片预览」沿用「勋章保存至相册 · 保存成功提示与详情返回」已核验的测试环境回执')
    combined = text.replace(env, env + '\n' + borrowed)
    assert parse_export(combined,'remaining','ios')['environment_verified']
    for invalid in (text.replace(env, borrowed), combined.replace('沿用「勋章保存至相册', '沿用「其他用例')):
        with pytest.raises(ValueError):
            parse_export(invalid,'remaining','ios')


def test_missing_build_not_a_confirmed_pass():
    text = _report().replace('（构建号 61）','')
    assert parse_export(text,'smoke','ios')['status'] == 'incomplete'


def test_reject_deleted_case_even_with_rewritten_counts():
    text = _report('remaining')
    text = '\n'.join(line for line in text.splitlines() if not line.startswith('| 朋友圈'))
    text = text.replace('共 3 条','共 2 条').replace('已执行 3 条','已执行 2 条').replace('通过 3','通过 2')
    with pytest.raises(ValueError, match='scope'):
        parse_export(text.replace('尝试记录 3 次','尝试记录 2 次'),'remaining','ios')

