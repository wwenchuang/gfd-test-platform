"""A resumed case batch must re-establish all API and independent review evidence."""
from copy import deepcopy
import json
from task_server.services import requirement_mobile_retry as retry, requirement_design_model as model
from test_requirement_reusable_design import sample,check,seal


def test_original_questions_and_api_diagnostics_have_different_owners(monkeypatch):
    src,old,previous,h=sample()
    review=previous['evidence']['embedded_prd_audit']['source_review']
    previous['evidence']['confirmed_design']=[]
    review_note='涉及查询或统计，缺少对应的只读接口场景，请核对数据范围和业务预期。'
    previous['questions'].append('P3 '+review_note)
    previous['coverage']['requirements'].append(dict(source='P3',subject=review_note,text=review_note,case_ids=[]))
    seal(previous)
    token=model._RUN_BUDGET.set(dict(targeted=True,continuation=True,limit=20,used=0,confirmations=[]))
    try:
        prepared=retry.prepare_revision(src,dict(result=previous,rules=old,confirmations=[]),h,old,review)
        assert prepared['combined']['cases']
        before=deepcopy(prepared)
        reads=[]
        def generate(engine,blocks,system_prompt):
            page=json.loads(blocks[-1]['text'])
            reads.extend(page['allowed_rule_ids'])
            return dict(checks=[check(k,'验证商品详情'+k,k=='P3-1') for k in page['allowed_rule_ids']],questions=[]),{},'new'
        monkeypatch.setattr(model,'_call',generate)
        payload=dict(title=src['title'],version=src['version'],clauses=src['clauses'],operator_decisions=[])
        api=dict(_reuse=prepared)
        log=[]
        draft,_,_=retry.design_checks('test',[dict(type='text',text=json.dumps(payload))],old,previous,log,api)
        assert before==prepared and not api.get('format_gaps')
        assert 'P1-1' not in reads and 'P3-1' in reads
        assert log[-1]['verification']['complete']
        assert draft['questions']==previous['questions'][:-1]
        assert all('_candidate_rules' not in c for c in draft['cases'])
        assert len(set(c['id'] for c in draft['cases']))==len(draft['cases'])
        assert api['claims'] and model._RUN_BUDGET.get()['design_api_refs']
    finally:
        model._RUN_BUDGET.reset(token)


def test_joint_clause_read_requires_real_action_and_cannot_invent_endpoints():
    rows=[dict(id='P2-1',source='P2',text='用户的调整记录'),
          dict(id='P2-2',source='P2',text='按页面加载的时间读取当前设备的参数'),
          dict(id='P2-3',source='P2',text='无需读取其他配置')]
    assert retry.read_obligations({},rows,{'P2'})=={'P2-2':'P2'}
    assert retry.read_obligations({},rows,set())=={}
