"""Offline model gateway and segmented output regressions."""
import json
from unittest.mock import MagicMock

import pytest
from task_server.services import requirement_design_model as model
import test_requirement_skill_stability as sample


@pytest.mark.parametrize('payload', [
    '{"coverage":{"P1-1":[],"P1-1":["C1"]},"unsupported":{}}',
    '{"coverage":{},"unsupported":{"C1":"没有依据"},"unsupported":{}}',
    '{"sources":[],"unknown":NaN}', '{"sources":[],"unknown":Infinity}'
])
def test_ambiguous_model_json_never_overwrites_an_objection(monkeypatch,payload):
    monkeypatch.setattr(model,'dashscope_api_key',lambda:'offline')
    monkeypatch.setattr(model,'dashscope_base_url',lambda:'https://dashscope.aliyuncs.com/compatible-mode/v1')
    opener=MagicMock()
    response=opener.open.return_value.__enter__.return_value
    response.read.return_value=json.dumps(dict(choices=[dict(finish_reason='stop',message=dict(content=payload))])).encode()
    monkeypatch.setattr(model.urllib.request,'build_opener',lambda *args:opener)
    with pytest.raises(ValueError, match='^invalid_model_response$'):
        model._call('offline',[])


def test_truncated_embedded_cases_retry_only_the_failed_partition(monkeypatch,tmp_path):
    rules=['提现成功扣减余额','提现拒绝保留余额','超时后不可重复扣款','退款后恢复余额']
    requests=[]
    data=sample.source(tmp_path)
    def fake(name,content,**kwargs):
        brief=json.loads(content[-1]['text'])
        if 'acceptance_inventory' in brief:
            subset=[x['text'] for x in brief['acceptance_inventory']]
            requests.append(subset)
            if subset==rules or subset==rules[2:]:
                raise model._ResponseTooLong('response_too_large')
            reply=sample.draft(expected='，'.join(subset))
            reply['cases'][0]['title']=subset[0]
        elif 'review_template' in brief:
            mapping={r['id']:[c['id'] for c in brief['cases'] if r['text'] in c['expected']] for r in brief['rules']}
            reply=dict(coverage=mapping,unsupported={})
        else:
            reply=dict(sources=[dict(id='P1',kind='text',rules=rules)])
        return reply,{},'offline'
    monkeypatch.setattr(model,'_call',fake)
    monkeypatch.setattr(model,'dashscope_text_model',lambda:'offline')
    result=model.generate(data,tmp_path)
    assert requests==[rules,rules[:2],rules[2:],rules[2:3],rules[3:]]
    assert len(result['cases'])==3 and len({c['id'] for c in result['cases']})==3
    assert not sample.blockers(result)
    assert result['evidence']['embedded_prd_audit']['rule_count']==4
    assert any(r.get('reason')=='长回复按规则分批重试' for r in result['evidence']['repairs'])


@pytest.mark.parametrize('fault',[TimeoutError(), model._ResponseTooLong('response_too_large')])
def test_no_automatic_resend_for_timeout_or_indivisible_material(monkeypatch,tmp_path,fault):
    calls=sample.reply(monkeypatch,sample.inventory(),fault)
    with pytest.raises(type(fault)):
        model.generate(sample.source(tmp_path),tmp_path)
    assert len(calls)==2


@pytest.mark.parametrize('rule,expected,invalid',[
    ('笔记保留一个月以上','笔记须保留至少30天',True),
    ('笔记保留一个月以上','笔记必须超过一个月',True),
    ('笔记保留一个月以上','笔记保留满一个月，临界日满足条件',False),
    ('统计周期为自然月，样例填写30天','月底保留本月记录',False),
    ('退货期限至少30天；笔记保留一个月以上','退货期限至少30天',False),
])
def test_audit_detects_distorted_interval_in_original_evidence(monkeypatch,rule,expected,invalid):
    rules=[dict(id='P1-1',source='P1',kind='text',text=expected)]
    result=dict(cases=[dict(id='C1',expected=expected,source_refs=['P1'])],checks={},coverage=dict(requirements=[]))
    content=[dict(type='text',text=json.dumps(dict(clauses=[dict(id='P1',text=rule)])))]
    sample.reply(monkeypatch,dict(coverage={'P1-1':['C1']},unsupported={}))
    audit=model._audit_embedded_prd(result,rules,'offline',content)
    assert bool(audit['uncovered_rule_ids'])==invalid
