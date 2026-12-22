import json

import pytest

from task_server.services import requirement_api_scenarios as api, requirement_design_model as model
import test_requirement_skill_stability as sample


def check(expected):
    return dict(title='失败后核对积分', kind='negative', source_ref='P1', precondition='账户余额为30分',
                steps=['模拟发放失败，回读余额及明细'], expected=expected)


@pytest.mark.parametrize('expected',[
    'HTTP 200', 'HTTP/1.1 200 OK', '返回状态码为 200。','接口返回成功','请求成功，code=0', '响应码：200',
    'success=true', 'HTTP 200，返回 code：0，message=OK', 'HTTP 401', 'status_code == 200',
])
def test_metadata_alone_is_not_an_api_assertion(expected):
    with pytest.raises(ValueError):
        api.validate_design_item(check(expected))


@pytest.mark.parametrize('expected',['HTTP 200，余额仍为30分','失败后余额为0','订单状态为成功',
                                     'code=0，明细只新增1条','HTTP 403，其他账号的数据不可见','请求成功率大于99%'])
def test_business_observation_with_status_can_be_valid(expected):
    assert api.validate_design_item(check(expected))['expected']==expected


def test_keep_ui_and_other_api_checks_when_one_is_only_http(monkeypatch,tmp_path):
    draft=sample.draft()
    good=check('本次发放失败，余额保持30分')
    draft['cases'][0]['api_scenarios']=[good,check('HTTP 200')]
    calls=sample.reply(monkeypatch,sample.inventory(),draft,dict(coverage={'P1-1':['C1']},unsupported={}))
    result=model.generate(sample.source(tmp_path),tmp_path)
    assert result['cases'][0]['api_scenarios']==[good]
    assert sample.blockers(result) and result['checks']['partial']
    assert any(not row['case_ids'] and '业务结果' in row['subject'] for row in result['coverage']['requirements'])
    assert json.loads(calls[2][-1]['text'])['cases'][0]['api_scenarios']==[good]


def test_valid_business_assertions_are_also_in_the_model_review(monkeypatch,tmp_path):
    draft=sample.draft()
    item=check('失败后余额不变，积分明细无扣款')
    draft['cases'][0]['api_scenarios']=[item]
    calls=sample.reply(monkeypatch,sample.inventory(),draft,dict(coverage={'P1-1':['C1']},unsupported={}))
    result=model.generate(sample.source(tmp_path),tmp_path)
    assert not sample.blockers(result)
    assert json.loads(calls[2][-1]['text'])['cases'][0]['api_scenarios']==[item]


@pytest.mark.parametrize('expected', [
    'HTTP 状态码为 200', '接口返回 HTTP 200，code 为 0，msg 为 success',
    'HTTP 200 OK，响应体 code=0', '接口响应状态码=200，返回码为0',
    '返回 HTTP/1.1 200 OK，响应体中 success 为 true。', 'HTTP 200.',
])
def test_composite_response_metadata_is_not_a_business_check(expected):
    with pytest.raises(api.MissingBusinessOutcome):
        api.validate_design_item(check(expected))


@pytest.mark.parametrize('expected,blocked', [
    ('笔记保留至少30天', True), ('失败时必须收回权益', True),
    ('笔记保留一个月以上', False), ('不应按至少30天代替一个月', False),
])
def test_nested_api_result_cannot_borrow_parent_or_other_source(monkeypatch, tmp_path, expected, blocked):
    limit = '笔记保留一个月以上'
    src = sample.source(tmp_path, text=limit)
    src['material_scope'] = 'refreshed'
    src['clauses'].append(dict(id='P2', text='另一活动超期后收回权益，需保留至少30天'))
    draft = sample.draft(refs=('P1', 'P2'), expected=limit)
    draft['cases'][0]['api_scenarios'] = [check(expected)]
    inventory = dict(sources=[dict(id=row['id'],kind='text',rules=[row['text']]) for row in src['clauses']])
    sample.reply(monkeypatch, inventory, draft, dict(coverage={'P1-1':['C1'],'P2-1':['C1']},unsupported={}),TimeoutError())
    result = model.generate(src, tmp_path)
    audit = result['evidence']['embedded_prd_audit']
    assert audit['completed']
    assert bool(sample.blockers(result)) == blocked
    if blocked:
        assert '接口' in ''.join(audit['unsupported_cases']['C1'])
        assert not audit.get('suspended_links')
