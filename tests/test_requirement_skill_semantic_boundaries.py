"""A link to a single sample cannot establish both sides of an explicit threshold."""
import json

import pytest

import test_requirement_skill_stability as sample
from task_server.services import requirement_design_model as model


COUNT = '每个自然周成功学习至少7次可以参与。'
MONTH = '作品需公开保留一个月以上。'


def case(number, condition, expected='能提交报名', **extras):
    return dict(id=f'C{number}', title='边界用例', precondition=condition, steps=['核对报名状态'],
                expected=expected, source_refs=['P1'], **extras)


def audit(monkeypatch, text, cases, *, original=None, rejected=None, links=None):
    rule = dict(source='P1', id='P1-1', text=text)
    output = dict(cases=cases, coverage=dict(requirements=[]), checks={})
    result = dict(coverage={'P1-1': links or [c['id'] for c in cases]}, unsupported=rejected or {})
    content = [dict(type='text', text=json.dumps(dict(clauses=[dict(id='P1', text=original or text)])))]
    sample.reply(monkeypatch, result)
    return model._audit_embedded_prd(output, [rule], 'offline', content), output


@pytest.mark.parametrize('rule,fixture,missing', [
    (COUNT, '本周学习7次', '低于'),
    ('上传图片不少于 6 张方可提交', '使用6张图片', '低于'),
    ('正文长度≥80字才能发布', '正文79字时不能发布，81字时可发布', '等于'),
    ('视频时长至少30秒方可提交', '视频长30秒', '低于'),
    (MONTH, '分别准备保留29天和30天的样本', '日历'),
])
def test_one_sided_data_remains_a_gap_without_rejecting_the_case(monkeypatch, rule, fixture, missing):
    receipt, output = audit(monkeypatch, rule, [case(1, fixture)])
    assert receipt['completed'] and receipt['uncovered_rule_ids'] == ['P1-1']
    assert not receipt['unsupported_cases'] and output['checks']['partial']
    row, = output['coverage']['requirements']
    assert row['text'] == rule and row['case_ids'] == [] and missing in row['subject']
    assert receipt['boundary_gaps']['P1-1'] in row['subject']
    assert [c['id'] for c in output['cases']] == ['C1']


@pytest.mark.parametrize('rule,fixtures', [
    (COUNT, ['本周学习6次', '本周学习7次', '本周学习8次']),
    (COUNT, ['学习6、7、8次，分别核对权限']),
    (COUNT, ['本周学习7次，另取未达门槛的账号和超过门槛的账号']),
    (COUNT, ['本周学习七次、六次和八次，分别核对权限']),
    ('上传图片不少于6张方可提交', ['5张图不通过，6张图允许通过']),
    ('视频时长至少30秒方可提交', ['29.9秒的视频不能提交，30秒允许提交']),
    ('视频时长至少30秒方可提交', ['短片时长29秒', '短片时长半分钟']),
    (MONTH, ['已保留30天', '选择日历到期日及前一天']),
    (MONTH, ['使用2026-02-01至2026-03-01的记录共28天']),
    (MONTH, ['准备保留30天的样本', '选择刚满一个月和不满一个月的样本']),
    ('公开保留一个月以上，本活动按30天计算', ['已保留30天']),
    ('建议用户每周至少学习7次', ['本周学习7次']),
    ('同一用户每周最多参与7次', ['本周参与7次']),
    ('累计至少7次且不超过7次可领取', ['累计7次']),
])
def test_combined_and_equivalent_inputs_are_not_new_objections(monkeypatch, rule, fixtures):
    receipt, output = audit(monkeypatch, rule, [case(i, f) for i, f in enumerate(fixtures, 1)])
    assert receipt['completed'] and not receipt['uncovered_rule_ids'] and not receipt['unsupported_cases']
    assert not output['checks'].get('partial')


def test_only_linked_inputs_count_and_no_threshold_can_be_invented(monkeypatch):
    cases = [case(1, '成功学习7次'), case(2, '学习6次和8次')]
    cases[0]['title'] = '6次、7次和8次报名状态'
    assert audit(monkeypatch, COUNT, cases, links=['C1'])[0]['uncovered_rule_ids'] == ['P1-1']
    assert not audit(monkeypatch, COUNT, cases, original='达标后可报名', links=['C1'])[0]['uncovered_rule_ids']
    cases[1]['source_refs'] = ['P2']
    assert audit(monkeypatch, COUNT, cases)[0]['uncovered_rule_ids'] == ['P1-1']


def test_wrong_source_and_suspended_samples_do_not_clear_a_gap(monkeypatch):
    child = dict(source_ref='P2', precondition='成功学习6次和8次', steps=['提交'], expected='前者失败，后者成功')
    cases = [case(1, '成功学习7次', api_scenarios=[child])]
    assert audit(monkeypatch, COUNT, cases)[0]['uncovered_rule_ids'] == ['P1-1']
    child['source_ref'] = 'P1'
    assert not audit(monkeypatch, COUNT, cases)[0]['uncovered_rule_ids']
    child['source_ref'] = 'P2'
    receipt, _ = audit(monkeypatch, COUNT, cases, rejected={'C1': ['需核实']})
    assert 'P1-1' not in receipt.get('suspended_links', {})


def test_generation_repairs_only_the_missing_boundary_and_reaudits(monkeypatch, tmp_path):
    data = sample.source(tmp_path, text=COUNT)
    data['material_scope'] = 'refreshed'
    inventory = dict(sources=[dict(id='P1', kind='text', rules=[COUNT])])
    draft = sample.draft(expected='可以报名学习活动')
    draft['cases'][0].update(precondition='本周成功学习7次', steps=['打开学习活动'])
    supplement = dict(checks=[dict(rule_ids=['P1-1'], title='学习次数临界值对照', precondition='本周学习6次和8次',
                                  steps=['打开学习活动'], expected='前者不到门槛，后者可参加', evidence='报名资格')], questions=[])
    requests = []
    def fake(name, content, **kwargs):
        brief = json.loads(content[-1]['text'])
        requests.append(brief)
        if 'acceptance_inventory' in brief:
            value = draft
        elif 'review_template' in brief:
            value = dict(coverage={'P1-1': [c['id'] for c in brief['cases']]}, unsupported={})
        elif 'required_rules' in brief:
            value = supplement
        else:
            value = inventory
        return value, {}, 'offline'
    monkeypatch.setattr(model, '_call', fake)
    monkeypatch.setattr(model, 'dashscope_text_model', lambda:'offline')
    result = model.generate(data, tmp_path)
    fix, = [request for request in requests if 'required_rules' in request]
    assert '低于' in fix['boundary_gaps']['P1-1'] and fix['rejected_cases'] == []
    assert len(result['cases']) == 2 and not sample.blockers(result)
    assert result['evidence']['repairs'][-1]['accepted']


@pytest.mark.parametrize('rule,fixture,missing', [
    (COUNT, '成功学习不少于7次', '低于'),
    (COUNT, '学习次数小于7次和大于7次分别处理', '等于'),
    (COUNT, '分别核对学习少于7次和超过7次', '等于'),
    ('账户累计签到次数≥4后获得资格', '当日累计签到4次', '低于'),
    ('图片至少6张且正文至少80字', '图片不足6张时无法提交，6张可提交。正文使用80字', '低于80字'),
])
def test_comparators_and_numeric_fields_are_not_boundary_fixtures(monkeypatch, rule, fixture, missing):
    result = audit(monkeypatch, rule, [case(1, fixture)])[0]
    assert missing in result['boundary_gaps']['P1-1']


@pytest.mark.parametrize('rule,fixture', [
    (COUNT, '学习次数分别为6、7、8，核对报名结果'),
    (COUNT, '小于7次和刚好7次分别核对'),
    (COUNT, '学习6次与学习次数为7分别核对'),
    ('次数不得超过7次，至少7次可参与', '成功学习7次'),
    ('示例为7次以上，实际以活动页为准', '成功学习7次'),
    ('打开页面后自动刷新至少3次', '打开1次页面后自动刷新3次'),
])
def test_distinct_equivalent_inputs_and_system_effects(monkeypatch, rule, fixture):
    assert not audit(monkeypatch, rule, [case(1, fixture)])[0]['uncovered_rule_ids']


def test_split_below_rule_does_not_need_a_negative_fixture_in_the_positive_case(monkeypatch):
    under = '学习不足7次时不可参与。'
    rules = [dict(id='P1-1', source='P1', text=COUNT), dict(id='P1-2', source='P1', text=under)]
    output = dict(cases=[case(1, '学习7次'), case(2, '学习6次', '不符合资格')], coverage=dict(requirements=[]), checks={})
    source = [dict(type='text', text=json.dumps(dict(clauses=[dict(id='P1', text=COUNT+under)])))]
    sample.reply(monkeypatch, dict(coverage={'P1-1':['C1'], 'P1-2':['C2']}, unsupported={}))
    result = model._audit_embedded_prd(output, rules, 'offline', source)
    assert not result['uncovered_rule_ids'] and not output['checks'].get('partial')


def test_output_quantity_is_not_a_user_input_limit(monkeypatch):
    rule = '达到活动要求后，每名用户至少获得3张体验券'
    assert not audit(monkeypatch, rule, [case(1, '输入报名资料', '发放3张体验券')])[0]['uncovered_rule_ids']


@pytest.mark.parametrize('rule,condition', [
    ('本期内只展示一次，每账号至少1次', '当前账号访问1次'),
    ('每人至少 1 次', '已达标，访问1次'),
    ('每账号至少一次', '累计1次'),
    ('本期仅展示1次', '已展示一次，访问2次'),
])
def test_single_occurrence_is_not_a_numeric_input_range(monkeypatch, rule, condition):
    assert not audit(monkeypatch, rule, [case(1, condition)])[0]['uncovered_rule_ids']


@pytest.mark.parametrize('all_disputed', [False, True])
def test_only_reviewed_counterexamples_restore_a_complete_boundary(monkeypatch, tmp_path, all_disputed):
    from task_server.services import requirement_design_review as review

    source = sample.source(tmp_path, text=COUNT)
    source['material_scope'] = 'refreshed'
    draft = sample.draft()
    draft['cases'] = [dict(draft['cases'][0], id='C'+str(i), title=f'学习{n}次',
                           precondition=f'本周成功学习{n}次', steps=['查看活动资格'],
                           expected='不可参与' if n < 7 else '可以参与') for i, n in enumerate((7, 6, 8), 1)]
    disputed = {'C2': ['反例待确认'], 'C3': ['正例待确认']}
    if all_disputed:
        disputed['C1'] = ['临界值待确认']
    sample.reply(monkeypatch, dict(sources=[dict(id='P1', kind='text', rules=[COUNT])]), draft,
                 dict(coverage={'P1-1': ['C1', 'C2', 'C3']}, unsupported=disputed), TimeoutError())
    original = model.generate(source, tmp_path)
    receipt = {'coverage_review': {'run': 'run', 'findings': {}}}
    current = original
    for cid in (['C1'] if all_disputed else []) + ['C3', 'C2']:
        assert current['evidence']['embedded_prd_audit']['uncovered_rule_ids'] == ['P1-1']
        assert not next(r for r in current['coverage']['requirements'] if r.get('audit_rule'))['case_ids']
        item = next(v for v in review.findings(original) if v['case'] == cid)
        receipt['coverage_review']['findings'][item['id']] = review.validate_finding(
            original, source, item['id'], 'P1', COUNT, '人工核实报名规则')
        current = review.apply_decisions(original, 'run', receipt)
    assert not sample.blockers(current)
    assert not current['evidence']['embedded_prd_audit'].get('boundary_gaps')
    assert set(next(r for r in current['coverage']['requirements'] if r.get('audit_rule'))['case_ids']) == {'C1', 'C2', 'C3'}
    assert sample.blockers(original)


@pytest.mark.parametrize('fixture,missing', [
    ('学习超过7次的会员可以参与', '等于'),
    ('学习6次和学习少于8次', '等于'),
    ('学习8次和学习小于8次', '低于'),
])
def test_strict_comparators_never_create_synthetic_test_values(monkeypatch, fixture, missing):
    receipt, _ = audit(monkeypatch, COUNT, [case(1, fixture)])
    assert missing in receipt['boundary_gaps']['P1-1']


@pytest.mark.parametrize('rule,fixture', [
    ('素材保留至少一个月', '保留30天后核验'),
    ('公开时长不少于1个自然月', '保留28天后核验'),
    ('凭证保留时间不低于一年', '保留365天后核验'),
    ('凭证至少保留一年', '保留366天后核验'),
])
def test_calendar_unit_precedes_or_follows_the_operator(monkeypatch, rule, fixture):
    assert '日历' in audit(monkeypatch, rule, [case(1, fixture)])[0]['boundary_gaps']['P1-1']


@pytest.mark.parametrize('rule', ['建议公开一个月以上', '例如公开一个月以上', '作品可能需公开一个月以上，仍待确认'])
def test_optional_duration_is_not_an_acceptance_limit(monkeypatch, rule):
    assert not audit(monkeypatch, rule, [case(1, '保留30天的样本')])[0]['uncovered_rule_ids']
