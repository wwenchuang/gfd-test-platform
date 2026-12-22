"""An eligibility window can reset without resetting campaign-wide contact history."""
import json

import pytest

from task_server.services import requirement_design_model as model


RESET = '跨周后按新一周的学习时长重新核对资格。'
ONCE = '本期已展示过提醒弹窗的用户不再展示，仅向新达标用户展示。'
SEEN = '测试账户上周已经展示过弹窗。'
REPEAT = '同周重启不出现弹窗；跨周后再次达标，页面重新展示弹窗。'


def scenario(expected=REPEAT, precondition=SEEN):
    return dict(id='C1', title='复访', source_refs=['P1'], precondition=precondition,
                steps=['重新打开页面', '切换自然周并满足新的时长要求'], expected=expected)


def text(**clauses):
    return [dict(type='text', text=json.dumps(dict(clauses=[
        dict(id=k, text=v) for k, v in clauses.items()])))]


def effects(source=RESET+ONCE, expected=REPEAT, precondition=SEEN):
    return list(model._effect_review({'C1': scenario(expected, precondition)}, [], text(P1=source)))


def test_model_coverage_cannot_certify_recontact_even_when_a_valid_case_exists(monkeypatch):
    cases = [scenario(), dict(scenario('跨周重新核对资格，原账号不再展示弹窗。'), id='C2')]
    rules = [dict(source='P1', id='P1-1', text=RESET), dict(source='P1', id='P1-2', text=ONCE)]
    output = dict(cases=cases, coverage=dict(requirements=[]), checks={})
    review = dict(coverage={r['id']: ['C1', 'C2'] for r in rules}, unsupported={})
    monkeypatch.setattr(model, '_call', lambda *a, **kw: (review, {}, 'offline'))
    receipt = model._audit_embedded_prd(output, rules, 'offline', text(P1=RESET+ONCE))
    assert receipt['completed'] and output['checks']['partial']
    assert list(receipt['unsupported_cases']) == ['C1']
    assert 'suspended_links' not in receipt
    rows = output['coverage']['requirements']
    assert [r['case_ids'] for r in rows if 'audit_rule' in r] == [['C2'], ['C2']]
    assert any(r.get('audit_case') == 'C1' and r.get('requires_correction') for r in rows)


@pytest.mark.parametrize('source, prior, expected', [
    (RESET+ONCE, SEEN, REPEAT),
    ('活动期间每位用户最多触达一次。', '会员已收到短信。', '次月满足条件后，再次发送短信。'),
    ('本次活动每人仅展示一次横幅。', '账号已展示过横幅。', '次日再次展示横幅。'),
    ('本期展示过弹窗的不再展示。', '已展示过弹窗。', '下周重新达标后应再次展示弹窗。'),
    (RESET+'本期展示过课程弹窗的不再展示。', '本周已达标且已展示过弹窗。',
     '同周重新打开无弹窗；跨周后若满足新周学习时长条件，页面重新展示弹窗。'),
])
def test_deduplication_is_per_campaign_not_per_eligibility_window(source, prior, expected):
    assert effects(source, expected, prior)


@pytest.mark.parametrize('source, prior, expected', [
    (RESET, SEEN, REPEAT),
    ('活动期间每周只展示一次弹窗。', SEEN, REPEAT),
    ('本期每位用户每个自然周最多展示一次。', SEEN, REPEAT),
    ('本期每次登录最多展示一次弹窗。', SEEN, REPEAT),
    ('活动期间不是每人只展示一次弹窗。', SEEN, REPEAT),
    ('本期未展示过弹窗的用户不再展示。', SEEN, REPEAT),
    ('本期展示过弹窗的用户不再展示，但是跨周后允许重新展示弹窗。', SEEN, REPEAT),
    ('本期一个用户仅发送一次短信。', SEEN, REPEAT),
    (ONCE, '上周尚未展示过弹窗。', REPEAT),
    (ONCE, '前一周是否已展示过弹窗待确认。', REPEAT),
    (ONCE, '上周符合活动资格。', REPEAT),
    (ONCE, SEEN, '跨周后重新判断展示资格。'),
    (ONCE, SEEN, '下周即使达标，也不应重新展示弹窗。'),
    (ONCE, SEEN, '下周不得再次展示弹窗。'),
    (ONCE, SEEN, '跨周后已展示过的用户不再展示，新达标用户重新展示弹窗。'),
    (ONCE, SEEN, '跨周后仅向本期未曾展示过的账号再次展示弹窗。'),
    (ONCE, SEEN, '跨周后切换到另一个用户，重新展示弹窗。'),
    (ONCE, SEEN, '下周新一期活动开始，再次展示弹窗。'),
    (ONCE, SEEN, '下周新的一期活动开启时，再次展示弹窗。'),
    (ONCE, SEEN, '下周达标后再次展示横幅。'),
    (ONCE, SEEN, '下周达标后若再次展示弹窗，判定失败。'),
    (ONCE, SEEN, '下周弹窗重新展示资格由配置决定。'),
    (ONCE, SEEN, '新一周账号B达标后再次展示弹窗。'),
    (ONCE, SEEN, '下周若重新展示弹窗则为缺陷。'),
    (ONCE, SEEN, '跨周后重新展示弹窗的行为待确认。'),
])
def test_uncertain_scope_distinct_users_and_negative_expectations_are_not_hard_conflicts(source, prior, expected):
    assert not effects(source, expected, prior)


def test_api_uses_its_own_history_and_source_only():
    child = dict(scenario(), source_ref='P2')
    parent = dict(scenario('页面不再展示弹窗。'), source_refs=['P1', 'P2'], api_scenarios=[child])
    content = text(P1=ONCE, P2=RESET)
    assert not list(model._effect_review({'C1': parent}, [], content))
    child['source_ref'] = 'P1'
    findings = list(model._effect_review({'C1': parent}, [], content))
    assert len(findings) == 1 and '接口场景 1' in findings[0][1]
    child['precondition'] = '新账号此前没有展示过弹窗。'
    assert not list(model._effect_review({'C1': parent}, [], content))


def test_same_image_rules_and_original_text_have_independent_provenance():
    rules = [dict(source=ref, text=rule) for ref in ('V1', 'P1') for rule in (RESET, ONCE)]
    cases = {'C1': dict(scenario(), source_refs=['V1']), 'C2': scenario()}
    # A model's paraphrase must not override explicit per-week wording in the original.
    content = text(P1='本次活动每周只展示一次弹窗。')
    assert [cid for cid, _ in model._effect_review(cases, rules, content)] == ['C1']


@pytest.mark.parametrize('prior, expected, conflict', [
    ('本自然周达标且已展示过弹窗。', '同周重启不弹；跨周后若达到新周条件，首页重新展示弹窗。', True),
    ('上周已展示过弹窗，当前为新自然周第一天。', '本周零次不展示弹窗；本周达到要求后进入首页才展示弹窗；上周记录不影响本周判断。', True),
    ('在上一自然周已展示过弹窗，当前为新自然周第一天。', '尽管上周已展示过，但因进入新自然周且重新达标，首页再次弹出活动弹窗。', True),
    ('上周已展示过弹窗，当前为新自然周第一天。', '本周达标后也不展示弹窗。', False),
    ('本期已展示过弹窗。', '本周达到要求后进入首页才展示弹窗。', False),
    ('上周达标且已展示过弹窗。', '本周进入首页才展示弹窗的历史记录。', False),
    ('本周已展示过弹窗。', '下周重新确认是否展示弹窗。', False),
    ('上周达标且已展示过弹窗。', '本周达标后提示只有未展示过弹窗的用户才展示弹窗。', False),
    ('上周已展示过弹窗。', '下周切换到另一账号后才展示弹窗。', False),
    ('上周已展示过弹窗。', '下一期活动中初次达标后才展示弹窗。', False),
])
def test_period_wording_with_a_previous_display(prior, expected, conflict):
    rule = '跨周后按新一周的次数重新判断展示资格，本期展示过活动弹窗的不再展示，只展示给达标新增用户'
    assert bool(effects(rule, expected, prior)) is conflict
