import copy
import pytest
from task_server.services import requirement_mobile_retry as retry
from task_server.services import requirement_design_model as model


def sample():
    rules = [dict(id='P1-1', source='P1', text='获取当前账号的记录列表',domain='app'),
             dict(id='V1-1', source='V1', text='点击标题展开详情',domain='app')]
    scenarios = [dict(source_ref='P1-1', title='只读取当前用户的数据', kind='consistency',
                      precondition='准备不同用户的记录', steps=['按当前账号查询'],expected='返回本账号的全部记录')]
    reply = dict(questions=[], checks=[
        dict(rule_ids=['P1-1','V1-1'], title='列表与详情', precondition='账号已有记录',
             steps=['打开列表，点击标题'],expected='展示本人的列表和所选详情',evidence='列表和详情截图',
             platforms=['android','ios'],api_scenarios=scenarios)])
    return rules,reply


def test_rule_refs_only_propose_candidates():
    rules,reply = sample()
    original=copy.deepcopy(reply)
    draft=retry.validated_batch(reply,rules,{'P1-1'})
    assert reply==original and draft['points'][0]['refs']==['P1','V1']
    case=draft['cases'][0]
    assert case['plan']['platforms']==['android','ios'] and case['plan']['kind']=='manual'
    assert case['api_scenarios'][0]['source_ref']=='P1' and case['_api_rule_ids']==['P1-1']
    assert not {'coverage','audit','scripts','navigation'}.intersection(draft)


@pytest.mark.parametrize('kind',('wrong_rule','dropped_rule','other_platform','foreign_api','no_api','duplicate_rule','weak_api','fake_pass','injected'))
def test_bad_check_must_be_repaired(kind):
    rules,reply=sample()
    row=reply['checks'][0]
    if kind=='wrong_rule': row['rule_ids'].append('P9-1')
    if kind=='dropped_rule': row['rule_ids'].pop()
    if kind=='other_platform': row['platforms']=['desktop']
    if kind=='foreign_api': row['api_scenarios'][0]['source_ref']='P9-1'
    if kind=='no_api': row.pop('api_scenarios')
    if kind=='duplicate_rule': row['rule_ids'].append('P1-1')
    if kind=='weak_api': row['api_scenarios'][0]['expected']='符合预期'
    if kind=='fake_pass': reply['coverage']='100%'
    if kind=='injected': row['scripts']=['print']
    with pytest.raises(ValueError):
        retry.validated_batch(reply,rules,{'P1-1'})


def test_only_server_receipts_can_resume():
    with pytest.raises(ValueError):
        retry.restore({}, [], {}, 'f'*64)
    with pytest.raises(ValueError):
        retry.continue_design({},None,{},max_model_calls=-1)


def test_partition_preserves_inventory():
    rows=[dict(id=str(n),source='P'+str(n//14)) for n in range(331)]
    pages=list(retry.pages(rows))
    assert [r for p in pages for r in p]==rows
    assert max(map(len,pages))<=18


def content():
    return [{'type':'text','text':'{"title":"test","clauses":[{"id":"P1","text":"获取当前账号的记录列表"}]}'}]


def test_independent_reconsideration_only_uses_existing_links(monkeypatch):
    import json
    rules,reply=sample()
    other='其他账号登录仅能查看自己的订单'
    rules.append(dict(id='P1-2',source='P1',text=other,domain='app'))
    document=content()
    data=json.loads(document[0]['text'])
    data['clauses'][0]['text']+='。'+other
    document[0]['text']=json.dumps(data)
    case=reply['checks'][0]|{'id':'C1','source_refs':['P1']}
    evidence=dict(step=case['steps'][0],expected=case['expected'],quote=rules[0]['text'])
    explanation=dict(issue='未覆盖其他账号登录分支',other_rule='P1-2',other_quote=other,
                     detail='本条仅验证当前账户，其他账户的订单权限另查')
    resp={'decisions':{'C1':dict(separate=True,proof={'P1-1':evidence},reasons=[explanation])}}
    monkeypatch.setattr(model,'_request_model',lambda *a,**k:(resp,{},'test'))
    links={'P1-1':['C1'],'P1-2':[],'V1-1':[]}
    def check(locked=False,reason='未覆盖其他账号登录分支'):
        issues={'C1':[reason]}
        receipt=retry.reconsider('engine',document,rules,{'C1':case},links,issues,{'C1'} if locked else set())
        assert links=={'P1-1':['C1'],'P1-2':[],'V1-1':[]}
        assert bool(receipt)==(not issues)
        return receipt
    assert check()[0]['case']=='C1'
    assert not check(True)
    assert not check(reason='未覆盖其他账号，预期与材料冲突')
    assert not check(reason='未覆盖用户权限')
    for field,value in [('step','这不是实际的步骤'),('step',case['steps'][0][:4]),
                        ('expected',case['expected'][:4]),('quote',other),('quote','当前账号'),
                        ('quote','另一段原文')]:
        old=evidence[field]
        evidence[field]=value
        assert not check()
        evidence[field]=old
    for field,value in [('issue','其他的问题'),('other_rule','P1-1'),('other_rule','V1-1'),
                        ('other_quote',rules[0]['text']),('detail','')]:
        old=explanation[field]
        explanation[field]=value
        assert not check()
        explanation[field]=old
    resp['decisions']['C1']['reasons']=['泛泛的说明']
    assert not check()


def test_repair_batch_never_fakes_an_api(monkeypatch):
    rules,reply=sample()
    broken=copy.deepcopy(reply)
    broken['checks'][0].pop('api_scenarios')
    responses=iter([broken,reply])
    monkeypatch.setattr(model,'_request_model',lambda *a,**k:(next(responses),{},'test'))
    changes=[]
    draft,_,_=retry._make_group('model',[],{},rules,{'P1-1'},changes)
    assert changes[0]['error_code']=='missing_read_scenarios'
    assert draft['cases'][0]['api_scenarios'][0]['expected']==reply['checks'][0]['api_scenarios'][0]['expected']


def test_inherited_budget_includes_attempts(monkeypatch):
    def launch(*a,**kw):
        model._request_model('engine',[])
        with pytest.raises(ValueError, match='model_call_budget'):
            model._request_model('engine',[])
        return {'evidence':{}}
    monkeypatch.setattr(model,'_generate_design',launch)
    monkeypatch.setattr(model,'_call',lambda *a,**kw:None)
    prev={'result':{'evidence':{'model_calls':dict(limit=60,used=59,remaining=1)}}}
    r=retry.continue_design({},None,prev,max_model_calls=60)
    assert r['evidence']['model_calls']==dict(limit=60,used=60,remaining=0)
    with pytest.raises(ValueError, match='model_call_budget'):
        retry.continue_design({},None,prev,max_model_calls=61)
    assert model._RUN_BUDGET.get() is None


@pytest.mark.parametrize('interrupted',[False,True,'confirmed'])
def test_continuation_keeps_signed_inventory_and_reaudits(monkeypatch,tmp_path,interrupted):
    import json
    from task_server.services import requirement_coverage as c, ui_case_draft_service as u
    source=dict(title='详情展开',app='app',version='v',requirement_ref={'requirement_id':'123'},
                material_scope='refreshed',source_type='excerpt',prototypes=[],clauses=[
                    dict(id='P1',text='点击标题，展开详情')])
    rule=dict(id='P1-1',source='P1',text='点击标题，展开详情',domain='app')
    review=dict(completed=False,checked=1,pending=['P1.1'],links={},added=[],issues={'P1.1':'invalid_reference'})
    audit=dict(source_review=review,completed=False,reason='incomplete_source_review',rule_count=1,
               unsupported_cases={},skill_revision=c.AUDIT_REVISION)
    prev=dict(evidence=dict(model_calls=dict(limit=40,used=19,remaining=21),input_sha256=model._input(source,tmp_path)[2],
                embedded_prd_audit=audit,prompt_version=model.PROMPT_VERSION),cases=[],
                coverage={'requirements':[dict(audit_rule=rule['id'],source='P1',text=rule['text'])]})
    prev['evidence']['audit_sha256']=c.audit_fingerprint(prev)
    monkeypatch.setattr(model,'dashscope_text_model',lambda:'fixture')
    monkeypatch.setattr(u,'_top3_examples',lambda *a:[])
    calls=[]
    def ask(engine,blocks,system_prompt):
        d=json.loads(blocks[-1]['text'])
        calls.append(d)
        if 'excerpts' in d and 'reply_template' in d:
            return {'links':{'P1.1':['P1-1']}},{},'a'
        if 'required_reads' in d:
            return dict(questions=[],checks=[dict(rule_ids=['P1-1'],platforms=['ios','android'],title='点击标题展示详情',
                steps=['点击标题'],precondition='列表已打开',expected='当前项目详情展开',evidence='截图')]),{},'b'
        if 'review_template' in d:
            return dict(coverage={k:['C1'] for k in d['review_template']['coverage']},unsupported={}),{},'c'
        raise AssertionError(list(d))
    monkeypatch.setattr(model,'_call',ask)
    checkpoint=dict(rules=[rule],result=prev)
    if interrupted=='confirmed':
        checkpoint.update(confirmations=['按正文核对详情'],targeted=True,approved_limit=40,previous_limit=40)
    elif interrupted:
        checkpoint=dict(rules=[rule],failure='invalid_steps',source_review=review,
            input_sha256=prev['evidence']['input_sha256'],model_calls=prev['evidence']['model_calls'])
    r=retry.continue_design(source,tmp_path,checkpoint,max_model_calls=40)
    assert r['evidence']['model_calls']['used']==19+len(calls)
    assert r['evidence']['embedded_prd_audit']['source_review']['completed']
    assert c.audit_complete(r) and len(calls)==3
    if interrupted=='confirmed':
        assert calls[0]['operator_decisions']==calls[1]['operator_decisions']==r['evidence']['confirmed_design']==['按正文核对详情']
        assert r['evidence']['question_review']['calls']==0
    assert c.design_sync_coverage(r,dict(design_sync_policy=c.DESIGN_SYNC_POLICY),c.review_gaps(r))['eligible']
    assert not prev['evidence']['embedded_prd_audit']['source_review']['completed']
    with pytest.raises(ValueError,match='invalid_interrupted_design' if interrupted is True else 'invalid_retry_input'):
        retry.continue_design(dict(source,version='v2'),tmp_path,checkpoint,max_model_calls=40)
    assert len(calls)==3


def _check_part(index):
    _,reply=sample()
    row=reply['checks'][0]
    row['rule_ids']=[['P1-1','V1-1'][index]]
    if index:
        row.update(api_scenarios=[],title='点击标题',expected='展开选中的具体详情')
    return reply


def test_partial_generation_only_asks_missing_rules_and_keeps_api(monkeypatch):
    import json
    rules,_=sample()
    first=_check_part(0)
    first['questions']=['数据期限待确认']
    bad=_check_part(1)
    bad['checks'][0].update(expected='不应计入',steps=[])
    answers=iter([first,bad,_check_part(1)])
    requests=[]
    def ask(engine,blocks,system_prompt):
        requests.append(json.loads(blocks[-1]['text']))
        return next(answers),{},str(len(requests))
    monkeypatch.setattr(model,'_request_model',ask)
    repairs=[]
    draft,_,rid=retry._make_group('model',[],{},rules,{'P1-1'},repairs)
    assert rid=='3' and [r['required_reads'] for r in requests]==[['P1-1'],[],[]]
    assert [[a['id'] for a in r['rules']] for r in requests]==[['P1-1','V1-1'],['V1-1'],['V1-1']]
    assert draft['questions']==first['questions']
    assert len(draft['cases'])==2 and draft['cases'][0]['_api_rule_ids']==['P1-1']
    assert draft['cases'][1]['expected']=='展开选中的具体详情'
    assert [row['error_code'] for row in repairs]==['missing_check_rules','invalid_steps']


@pytest.mark.parametrize('error',[TimeoutError(),ValueError('invalid_model_response'),OSError('private')])
def test_request_failure_can_recover_in_current_budget(monkeypatch,error):
    rules,reply=sample()
    answers=iter([error,reply])
    def ask(*args,**kwargs):
        response=next(answers)
        if isinstance(response,Exception):
            raise response
        return response,{},'ok'
    monkeypatch.setattr(model,'_request_model',ask)
    repairs=[]
    draft,_,rid=retry._make_group('model',[],{},rules,{'P1-1'},repairs)
    assert rid=='ok' and len(draft['cases'])==1 and len(repairs)==1
    assert 'private' not in str(repairs)


def test_request_truncation_splits_page_without_merging_unvalidated(monkeypatch):
    rules,_=sample()
    answers=iter([model._ResponseTooLong('response_too_large'),_check_part(0),_check_part(1)])
    def ask(*args,**kwargs):
        response=next(answers)
        if isinstance(response,Exception):
            raise response
        return response,{},'ok'
    monkeypatch.setattr(model,'_request_model',ask)
    repairs=[]
    draft,_,_=retry._make_group('model',[],{},rules,{'P1-1'},repairs)
    assert len(draft['cases'])==2 and repairs[0]['error_code']=='response_too_large'


def test_earlier_group_preserved_with_later_unresolved_rules(monkeypatch):
    import json
    rules,_=sample()
    second=_check_part(1)
    second['checks'][0].update(steps=[],expected='无效的预期')
    responses=iter([_check_part(0),second,second])
    requests=[]
    def ask(engine,blocks,system_prompt):
        requests.append(json.loads(blocks[-1]['text']))
        return next(responses),{},str(len(requests))
    monkeypatch.setattr(model,'_request_model',ask)
    monkeypatch.setattr(retry,'pages',lambda group:([r] for r in group))
    prior=dict(evidence=dict(embedded_prd_audit={'unsupported_cases':{}}),cases=[])
    api={'_context':[dict(excerpt='用户信息',reason='适用范围')]}
    draft,_,rid=retry.design_checks('model',[{'text':'{"title":"test","version":"v","clauses":[]}'}],
                                    rules,prior,[],api)
    assert rid=='1' and len(draft['cases'])==1
    assert draft['cases'][0]['expected']!='无效的预期'
    assert api['format_gaps'][0][0]=='missing_check_rules'
    assert 'V1-1' in api['format_gaps'][0][1] and 'P1-1' not in api['format_gaps'][0][1]
    assert all(x['scope_context']==[dict(excerpt='用户信息',reason='适用范围')] for x in requests)
    assert all('用户信息' not in str(x['rules']) for x in requests)


def test_budget_exhausted_mid_page_retains_valid_only(monkeypatch):
    rules,_=sample()
    monkeypatch.setattr(model,'_call',lambda *a,**kw:(_check_part(0),{},'first'))
    prior=dict(evidence=dict(embedded_prd_audit={'unsupported_cases':{}}),cases=[])
    api={}
    token=model._RUN_BUDGET.set({'used':59,'limit':60})
    try:
        draft,_,rid=retry.design_checks('model',[{'text':'{"title":"test","version":"v","clauses":[]}'}],
                                        rules,prior,[],api)
        assert model._RUN_BUDGET.get()['used']==60
    finally:
        model._RUN_BUDGET.reset(token)
    assert rid=='first' and len(draft['cases'])==1 and 'V1-1' in api['format_gaps'][0][1]


def test_incomplete_generation_cannot_gain_credit_from_a_full_audit(monkeypatch,tmp_path):
    import json
    from task_server.services import requirement_coverage as coverage, ui_case_draft_service as ui
    text=['点击标题，展开详情','点击箭头，折叠内容']
    source=dict(title='详情展开',app='app',version='v',requirement_ref={'requirement_id':'123'},
                material_scope='refreshed',source_type='excerpt',prototypes=[],clauses=[
                    dict(id='P1',text='。'.join(text))])
    rules=[dict(id=f'P1-{i}',source='P1',text=t,domain='app') for i,t in enumerate(text,1)]
    review=dict(completed=True,checked=2,pending=[],links={'P1.1':['P1-1'],'P1.2':['P1-2']},added=[])
    audit=dict(source_review=review,completed=False,rule_count=2,
               unsupported_cases={},skill_revision=coverage.AUDIT_REVISION)
    previous=dict(evidence=dict(model_calls=dict(limit=40,used=19,remaining=21),
                    input_sha256=model._input(source,tmp_path)[2],embedded_prd_audit=audit,
                    prompt_version=model.PROMPT_VERSION),cases=[],
                  coverage={'requirements':[dict(audit_rule=r['id'],source='P1',text=r['text']) for r in rules]})
    previous['evidence']['audit_sha256']=coverage.audit_fingerprint(previous)
    monkeypatch.setattr(model,'dashscope_text_model',lambda:'fixture')
    monkeypatch.setattr(ui,'_top3_examples',lambda *a:[])
    calls=[]
    def ask(engine,blocks,system_prompt):
        d=json.loads(blocks[-1]['text'])
        calls.append(d)
        if 'required_reads' in d:
            assert 'scope_context' not in d
            # The second and third answers refer to a rule that is no longer
            # requested. They must never become new cases or remove the gap.
            return dict(questions=[],checks=[dict(rule_ids=['P1-1'],platforms=['ios','android'],
                title='点击标题展示详情',steps=['点击标题'],precondition='列表已打开',
                expected='当前项目详情展开',evidence='截图')]),{},'draft'
        if 'review_template' in d:
            return dict(coverage={k:['C1'] for k in d['review_template']['coverage']},unsupported={}),{},'audit'
        raise AssertionError(list(d))
    monkeypatch.setattr(model,'_call',ask)
    result=retry.continue_design(source,tmp_path,dict(rules=rules,result=previous),max_model_calls=40)
    assert len(result['cases'])==1 and len(calls)==4
    assert result['evidence']['model_calls']['used']==23
    assert 'P1-2' in result['evidence']['embedded_prd_audit']['format_issues'][0]
    assert result['checks']['partial'] and not result['checks']['draft_complete']
    gaps=coverage.review_gaps(result)
    assert gaps[0]['code']=='design_incomplete'
    assert not coverage.design_sync_coverage(result,dict(design_sync_policy=coverage.DESIGN_SYNC_POLICY),gaps)
