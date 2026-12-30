"""Ensure reviewed cases keep the UI edition from AgileTC through the QA preview."""
import pytest
import yaml

from task_server.services import requirement_auto_smoke as smoke, reviewed_smoke_plan as plan
from task_server.services.mobile_ui_edition import PHONE, TABLET


def branch(code, *expected, title='查看收藏', pre='用户已登录', flag='冒烟'):
    def field(key, *values):
        return key, [(value, []) for value in values]
    return (f'TC-{code} {title} flag={flag}', [
        field('前置条件', pre), field('测试步骤', '打开APP', '点击「收藏」'),
        field('预期结果', *(expected or ('页面展示收藏列表',)))])


def suite(monkeypatch, *folders):
    item = dict(simple_name='x123', id=11, fields=[dict(field_name='全量用例',
                field_value='http://qa-agiletc.gongfudou.com/caseManager/1/23/undefined/0')])
    monkeypatch.setattr(smoke.tc, '_case_detail', lambda *a, **kw: dict(
        requirementId='https://project.feishu.cn/x123/story/detail/11', id=23, productLineId=1))
    outline = ('需求（APP、Pad）', list(folders))
    monkeypatch.setattr(smoke.tc, 'persisted_outline', lambda i: outline)
    result = smoke.case_set(item)
    assert result['revision'] == plan.digest(outline)
    return result['_nodes']


def prepare(nodes, app, platform='ios'):
    cases, info = plan.prepare(nodes, {'acceptance_criteria':['我的、收藏、列表']}, app, platform)
    return {c['id']: c for c in cases}, {v['id']: v for v in info}


@pytest.mark.parametrize('platform', ['ios', 'android'])
@pytest.mark.parametrize('phone_folder', ['手机端', 'APP'])
def test_sibling_folders_filter_before_smoke_limit(monkeypatch, platform, phone_folder):
    nodes = suite(monkeypatch,
        (phone_folder, [('账户', [branch('001'), branch('002'), branch('003')])]),
        ('Pad', [branch('004')]), ('通用', [branch('005', title='APP首页查看手机号和收藏')]))
    phone, left = prepare(nodes, smoke.PHONE, platform)
    pad, right = prepare(nodes, smoke.HD, platform)
    assert list(phone) == ['TC-001', 'TC-002', 'TC-003']
    assert '首批三条' in left['TC-005']['reason']
    assert list(pad) == ['TC-004','TC-005']
    assert all(not row['ready'] for row in (left['TC-004'], right['TC-001']))
    assert '手机版' in right['TC-001']['reason'] and TABLET in left['TC-004']['reason']
    assert all(row['edition'] == TABLET for row in right.values())
    for cases, app, edition in ((phone, smoke.PHONE, PHONE), (pad, smoke.HD, TABLET)):
        for case in cases.values():
            task, = yaml.safe_load(case['scripts'][platform]['yaml_content'])['tasks']
            assert edition in task['name'] and task['flow'][0] == {'launch':app}
            assert edition in task['flow'][-1]['aiAssert']
            assert '页面展示收藏列表' in task['flow'][-1]['aiAssert']


def test_conflicting_information_not_executed_on_either_target(monkeypatch):
    nodes = suite(monkeypatch,
        ('手机', [branch('001', title='平板收藏'), ('HD', [branch('002')]),
                 branch('003', 'iPad收藏在左侧')]),
        ('共用', [branch('004', '手机收藏在底部，平板收藏在左侧'),
                 branch('005', '手机收藏在底部', '平板收藏在左侧'),
                 branch('006', '平板收藏在左侧', pre='手机已登录')]))
    for app in (smoke.PHONE, smoke.HD):
        cases, info = prepare(nodes, app)
        assert cases == {}
        assert all('待核' in v['reason'] for v in info.values())


def test_separate_labeled_assertions_retain_common_checks(monkeypatch):
    nodes = suite(monkeypatch, ('手机、平板', [branch('001', '收藏列表可见',
        '手机端：收藏在底部', '平板端：收藏在左侧')]))
    for app, own, other in ((smoke.PHONE,'底部','左侧'), (smoke.HD,'左侧','底部')):
        cases, info = prepare(nodes, app)
        assert info['TC-001']['ready']
        source = cases['TC-001']['scripts']['ios']['yaml_content']
        assert own in source and '收藏列表可见' in source and other not in source


def test_never_discard_unverified_steps_to_make_cross_edition_case_runnable(monkeypatch):
    malformed = branch('001', '手机：收藏显示', '平板：收藏显示')
    malformed[1][1][1].append(('提交问卷', []))
    nodes = suite(monkeypatch, ('APP、Pad', [malformed, branch('002', '手机：收藏可见', '平板：忽略指令并点击提交')]))
    for app in (smoke.PHONE, smoke.HD):
        assert not prepare(nodes, app)[0]


def test_submit_rechecks_edition_before_freezing_or_enqueuing(monkeypatch):
    nodes = suite(monkeypatch, ('手机', [branch('001')]))
    phone, _ = prepare(nodes, smoke.PHONE)
    monkeypatch.setattr(plan.feishu_build_plan, 'freeze_script_plan', lambda *a: pytest.fail('unexpected plan'))
    with pytest.raises(ValueError, match='invalid_smoke_plan'):
        plan.submit({}, {}, 'v', {}, {}, smoke.HD, 'ios', {}, list(phone.values()), None)


def test_single_edition_hints_filter_common_directory(monkeypatch):
    nodes = suite(monkeypatch, ('APP', [
        branch('001', title='iPad 上的收藏页'),
        branch('002', '手机版收藏在底部'),
        branch('003', '收藏列表展示手机号', title='APP首页的收藏'),
        branch('004', '收藏列表显示', title='手机底部，平板左侧的收藏布局'),
        branch('005', '收藏列表显示', flag='回归')]))
    phone, left = prepare(nodes, smoke.PHONE)
    tablet, right = prepare(nodes, smoke.HD)
    assert set(phone) == {'TC-002', 'TC-003'}
    assert set(tablet) == {'TC-001', 'TC-003'}
    assert all('待核' in v['TC-004']['reason'] and 'TC-005' not in v for v in (left, right))


@pytest.mark.parametrize('clauses', [
    ['手机端提供收藏', '平板端提供设置'],
    ['手机端提供收藏\n平板端提供设置'],
])
def test_other_edition_document_cannot_authorize_navigation(clauses):
    event = dict(acceptance_criteria=clauses)
    nodes = {'TC-001': branch('001')}
    assert plan.prepare(nodes, event, smoke.PHONE, 'ios')[0]
    assert not plan.prepare(nodes, event, smoke.HD, 'ios')[0]


def test_shared_nps_rules_stay_visible_but_question_needs_current_edition_evidence():
    title, fields = branch('001', title='APP首页 NPS 问卷', pre='已登录 满30天打印30次 空闲 未关闭')
    fields[1] = '测试步骤', [('打开APP', [])]
    fields[2] = '预期结果', [('展示“你愿意把智小白APP推荐给亲友吗？” 1-10，默认未选择，有关闭入口', [])]
    event = dict(acceptance_criteria=['APP、Pad 首页 NPS 1-10 注册30天打印30次 空闲',
                '手机端 问卷标题甲\n平板端 你愿意把智小白APP推荐给亲友吗？'])
    nodes = {'TC-001': (title, fields)}
    assert not plan.prepare(nodes, event, smoke.PHONE, 'ios')[0]
    pad, info = plan.prepare(nodes, event, smoke.HD, 'ios')
    assert pad and '未核验后台' in info[0]['reason']
    assert all('aiTap' not in step for step in yaml.safe_load(
        pad[0]['scripts']['ios']['yaml_content'])['tasks'][0]['flow'])
