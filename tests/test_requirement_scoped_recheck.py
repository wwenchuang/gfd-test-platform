"""Scoped, traceable second reads must never treat invalid model references as coverage."""
import json
import pytest
from task_server.services import requirement_design_model as model, requirement_version_case_design as flow
from test_embedded_prd_source_ids import draft, RULES, CONTENT


def batches(monkeypatch, *answers):
    it = iter(answers)
    calls = []
    def respond(_, content, system_prompt):
        calls.append(json.loads(content[-1]['text']))
        return next(it), {}, 'req' + str(len(calls))
    monkeypatch.setattr(model, '_call', respond)
    return calls


def generate(log):
    return model._generate_embedded_prd('offline', CONTENT, '', RULES, repairs=log,
                                        api_review={}, format_gaps=[], verify_sources=True)[0]


def test_bad_local_point_gets_one_recheck_before_compile(monkeypatch):
    bad = draft(['P9'])
    bad['points'].append(dict(bad['points'][0], id='T2', refs=['V1']))
    calls = batches(monkeypatch, bad, dict(point_sources=dict(T1=['P1-1'])))
    log = []
    out = generate(log)
    assert out['points'][0]['refs'] == ['P1'] and out['points'][1]['refs'] == ['V1']
    assert len(calls)==2 and calls[-1]['point_sources'] == {'T1': []}
    assert calls[-1]['allowed_source_ids']==['P1','V1']
    assert log[-1]['request_id']=='req2'
    assert out['cases'][0]['expected']=='成功扣除积分'


@pytest.mark.parametrize('changed',[{}, {'T1':['P7']}, {'T1':['P1-22']}, {'T1':[]},
                                    {'T1':['P1'], 'T9':['V1']}, {'T1':'P1'}])
def test_failed_recheck_never_grants_a_link(monkeypatch, changed):
    calls=batches(monkeypatch, draft(['P9']), dict(point_sources=changed))
    with pytest.raises(ValueError,match='invalid_refs'):
        generate([])
    assert len(calls)==2


def test_all_good_batch_no_extra_call(monkeypatch):
    calls=batches(monkeypatch,draft(['P1']))
    assert generate([])['points'][0]['refs']==['P1']
    assert len(calls)==1


def source_probe(monkeypatch, reply):
    docs=[dict(id='P3',text='显示积分；需记录原始凭证；弹窗是否可关闭？')]
    base=[dict(id='P3-1',source='P3',text='积分可见',kind='text',domain='app')]
    calls = batches(monkeypatch,dict(links={'P3.1':['P3-1'],'P3.2':'operations'}),reply)
    rows, receipt=model._reconcile_prd_sources_chunked('offline',docs,base,verify_sources=True)
    assert len(calls)==2 and set(calls[-1]['excerpts'])=={'P3.2','P3.3'}
    return rows,receipt


def test_missing_review_only_revisits_missing_and_deferred(monkeypatch):
    rows,r=source_probe(monkeypatch,dict(links={'P3.2':'operations','P3.3':'app'}))
    assert r['completed'] and r['pending']==[] and r['checked']==len(r['links'])==3
    assert r['links']['P3.1']==['P3-1'] and r['added']==['P3-2','P3-3']
    assert rows[1]['text']=='需记录原始凭证' and rows[-1]['text']=='弹窗是否可关闭？'
    assert r['recheck_request_ids']==['req2']


@pytest.mark.parametrize('links',[{'P3.2':['P1-1'],'P3.3':'app'}, {'P3.2':'operations','P3.3':'uncertain'},
                                  {'P3.2':'app','P3.3':'context'}, {'P3.2':'app','P3.3':['P3-2']},
                                  {'P3.2':'operations','P3.3':['P3-1']}, {'P3.2':'app','P3.3':'app','P7.1':'app'}])
def test_recheck_cannot_invent_ids_replace_prior_rows_or_skip_questions(monkeypatch,links):
    rows,r=source_probe(monkeypatch,dict(links=links))
    assert not r['completed'] and r['pending'] and r['links']['P3.1']==['P3-1']


def test_recheck_keeps_identical_source_numbers_in_long_document(monkeypatch):
    docs=[dict(id='P'+str(i),text='；'.join('退款原因'+str(j) for j in range(45))) for i in [1,2]]
    base=[dict(id=c['id']+'-1',source=c['id'],text='原渠道退款原因',kind='text',domain='app') for c in docs]
    def links(i):
        return {f'P{i}.{j}':[f'P{i}-1'] for j in range(1,46)}
    calls=batches(monkeypatch,dict(links=links(1)),dict(links={**links(2),'P2.45':'uncertain'}),
                  dict(links={'P2.45':'operations'}))
    rows,r=model._reconcile_prd_sources_chunked('offline',docs,base,verify_sources=True)
    assert len(calls)==3 and len(r['links'])==90 and r['completed']
    assert rows[-1]['text']=='退款原因44' and r['links']['P2.45']==['P2-2']
    assert r['recheck_request_ids']==['req3']


def test_only_retry_eligible_design_can_reenter():
    pin=('22','33','design',('33',))
    p=dict(status='design_failed',design_only_recovery=True,confirmed_prd_revision='rev',
           design=dict(status='design_failed',reason='invalid_refs',source_id='s',design_id='d'))
    assert flow._can_retry_generation(p,pin,'rev')
    assert not flow._can_retry_generation(p,None,'rev')
    assert not flow._can_retry_generation(p,pin,'other')
    for edit in (dict(status='completed'),dict(review_requested=True),dict(agiletc_url='x'),dict(design_node='completed'),
                 dict(full_lifecycle=True),dict(design_only_recovery=False),dict(design={'status':'design_completed'})):
        assert not flow._can_retry_generation(dict(p,**edit),pin,'rev')


@pytest.mark.parametrize('error',[None,'missing','case','rule','objection','same_case','bad_shape'])
def test_large_review_has_full_provenance_and_no_cross_batch_credit(monkeypatch,error):
    rules=[dict(id=f'P{i}-1',source=f'P{i}',text='余额不应减少',domain='app',kind='text') for i in range(1,94)]
    cases=[dict(id=f'C{i}',source_refs=[f'P{i}'],title='核对余额',steps=['比较余额'],expected='账户余额未减少') for i in range(1,94)]
    cases[0]['source_refs'].append('P93')
    result=dict(cases=cases,coverage=dict(requirements=[]),checks={})
    calls=[]
    def ask(_,content,system_prompt):
        body=json.loads(content[-1]['text'])
        calls.append(body)
        ids=[r['id'] for r in body['rules']]
        assert set(ids)==body['review_template']['coverage'].keys()
        assert json.loads(content[0]['text'])['title']=='兑换'
        coverage={rid:['C'+rid[1:-2]] for rid in ids}
        reject={}
        if len(calls)==1:
            if error=='missing':coverage.pop(ids[0])
            if error=='case':coverage[ids[0]]=['C93']
            if error=='rule':coverage['P93-1']=['C93']
            if error=='objection':reject['C93']=['不在本批']
            if error=='bad_shape':reject['C1']=[12]
            if error=='same_case':reject['C1']=['未经确认的额外限制']
        return dict(coverage=coverage,unsupported=reject),{},f'r{len(calls)}'
    monkeypatch.setattr(model,'_call',ask)
    review=model._audit_embedded_prd(result,rules,'offline',CONTENT)
    if error in (None,'same_case'):
        assert len(calls)>1 and len(review['request_ids'])==len(calls)
        assert review['completed']
        assert [r['id'] for call in calls for r in call['rules']]==[r['id'] for r in rules]
        assert set(c['id'] for call in calls for c in call['cases']) == {c['id'] for c in cases}
        assert review['uncovered_rule_ids']==(['P1-1'] if error else [])
    else:
        assert not review['completed'] and result['checks']['partial']


@pytest.mark.parametrize('text',['每人最多兑换3次：','失败后必须退款：','只允许本人：','仅周末可用：','满五次发奖：','不可重复领取：'])
def test_conditional_text_cannot_be_revoked_by_a_title_on_second_look(monkeypatch,text):
    docs=[dict(id='P1',text=text+'\n显示积分')]
    rules=[dict(id='P1-1',source='P1',domain='app',kind='text',text='显示积分')]
    batches(monkeypatch,dict(links={'P1.1':'uncertain'}),dict(links={'P1.1':'context'}))
    _, receipt=model._reconcile_prd_sources_chunked('offline',docs,rules,verify_sources=True)
    assert not receipt['completed'] and receipt['pending']==['P1.1']


def test_citation_recheck_truncation_does_not_reissue_the_whole_batch(monkeypatch):
    calls=[]
    def respond(_,content,system_prompt):
        calls.append(content)
        if len(calls)==1:
            return dict(draft(['P404']),api_scenarios=[dict(source_ref='P1')]),{},'start'
        if len(calls)==2:
            raise model._ResponseTooLong('response_too_large')
        return draft(['P1']), {}, 'extra'
    monkeypatch.setattr(model,'_call',respond)
    with pytest.raises(ValueError,match='invalid_refs'):
        generate([])
    assert len(calls)==2


@pytest.mark.parametrize('second', ['missing','duplicate','distinct'])
def test_one_endpoint_cannot_verify_multiple_different_reads(monkeypatch,second):
    from test_requirement_skill_embedded_api_design import answer, scene, QUERY
    wallet='按用户查询钱包积分余额'
    source=dict(title='积分页',app='sample',version='1',clauses=[dict(id='P1',text=QUERY+'；'+wallet)])
    rules=[dict(id=f'P1-{i}',source='P1',domain='app',kind='text',text=t) for i,t in enumerate([QUERY,wallet],1)]
    response=answer()
    items=[scene('P1-1')]
    if second!='missing':
        items.append(scene('P1-2'))
        if second=='distinct':
            items[-1].update(title='本人钱包余额',steps=['读取余额并和入账凭证比较'],expected='甲余额 30 分，乙余额为 20 分')
    response['cases'][0]['api_scenarios']=items
    response['cases'][0]['_api_rule_ids']=['P1-2']
    batches(monkeypatch,response)
    review={}
    data=model._generate_embedded_prd('offline',[dict(type='text',text=json.dumps(source))],'',rules,api_review=review)[0]
    assert '_api_rule_ids' not in data['cases'][0]
    result=model._validated_draft(data,{'P1':{}})
    result['coverage']=dict(requirements=[dict(audit_rule=r['id'],case_ids=['C1']) for r in rules])
    model._record_api_gaps(result,review)
    assert bool(result['questions']) == (second!='distinct')
    if result['questions']:
        assert 'P1-2' in result['questions'][0]


def test_interrupted_audit_retains_readback_without_granting_any_credit(monkeypatch):
    rules=[dict(id=f'P{i}-1',source=f'P{i}',text='余额不应减少',domain='app',kind='text') for i in range(1,94)]
    cases=[dict(id='C1',title='积分',steps=['记录钱包余额'],expected='账户余额未减少',source_refs=['P1'])]
    result=dict(cases=cases,coverage=dict(requirements=[]),checks={})
    def ask(_,content,system_prompt):
        data=json.loads(content[-1]['text'])
        if data['rules'][0]['id']!='P1-1':
            raise model._ResponseTooLong('response_too_large')
        return dict(coverage=data['review_template']['coverage'],unsupported={'C1':['不确定的限制']}),{},'first'
    monkeypatch.setattr(model,'_call',ask)
    review=model._audit_embedded_prd(result,rules,'offline',CONTENT)
    assert not review['completed'] and all(not row['case_ids'] for row in result['coverage']['requirements'])
    assert review['batch_progress']==[dict(request_id='first',reviewed=48,objections=['C1'])]
    assert review['missing_rule_count']==45


def test_timeout_only_splits_affected_long_batch_once_in_workbench(monkeypatch):
    rules=[dict(id=f'P{i}-1',source=f'P{i}',domain='app',text='余额不足时不扣款') for i in range(1,31)]
    seen=[]
    def call(_,content,system_prompt):
        ids=[r['id'] for r in json.loads(content[-1]['text'])['acceptance_inventory']]
        seen.append(ids)
        if len(seen)==2:
            raise ValueError('model_timeout')
        return draft([ids[0]]),{},'req'
    monkeypatch.setattr(model,'_call',call)
    log=[]
    rows=model._generate_embedded_prd('offline',CONTENT,'',rules,repairs=log,verify_sources=True)[0]
    assert len(seen)==4 and len(rows['cases'])==3 and seen[1]==seen[2]+seen[3]
    assert seen[0]+seen[1]==[r['id'] for r in rules] and '超时' in log[-1]['reason']


@pytest.mark.parametrize('verify,reason,count',[(False,'model_timeout',1),(True,'model_http_403',1),(True,'model_timeout',2)])
def test_no_unbounded_or_non_timeout_retries(monkeypatch,verify,reason,count):
    calls=[]
    def fail(*a,**kw):
        calls.append(1)
        raise ValueError(reason)
    monkeypatch.setattr(model,'_call',fail)
    with pytest.raises(ValueError,match=reason):
        model._generate_embedded_prd('offline',CONTENT,'',RULES,verify_sources=verify)
    assert len(calls)==count


def test_large_single_material_partition_keeps_all_ids(monkeypatch):
    rows=[dict(id=f'P1-{i}',source='P1',domain='app',text='状态'+str(i)) for i in range(1,46)]
    calls=[]
    def call(_,content,system_prompt):
        calls.append([r['id'] for r in json.loads(content[-1]['text'])['acceptance_inventory']])
        return draft(['P1']),{},'request'
    monkeypatch.setattr(model,'_call',call)
    model._generate_embedded_prd('offline',CONTENT,'',rows,verify_sources=True)
    assert max(map(len,calls))<=18 and sum(calls,[])==[r['id'] for r in rows]


def model_scope(note):
    row=dict(id='P12', text='【补充确认】'+note)
    return [dict(type='text',text=json.dumps(dict(title='机型',app='app',version='1',clauses=[row],
                                                  confirmed_criteria=[row]),ensure_ascii=False))]


@pytest.mark.parametrize('identifier',['EP3','KD-22','S1A'])
@pytest.mark.parametrize('target',['title','steps','expected','precondition','api'])
def test_out_of_scope_model_cannot_become_product_assertion(monkeypatch,identifier,target):
    source=model_scope(f'针对 EPONE 和 EP7，两种机型分别验收。{identifier} 本轮不测，不由此推断产品表现。')
    c=dict(draft(['P1'])['cases'][0],source_refs=['P1'])
    text=f'{identifier} 机型不显示入口'
    if target=='api':
        from test_requirement_skill_embedded_api_design import scene
        c['api_scenarios']=[dict(scene(),expected=text)]
    else:
        c[target]=[text] if target=='steps' else text
    batches(monkeypatch,dict(coverage={'P1-1':['C1']},unsupported={}))
    result=dict(cases=[c],coverage=dict(requirements=[]),checks={})
    audit=model._audit_embedded_prd(result,RULES[:1],'offline',source)
    assert audit['uncovered_rule_ids']==['P1-1']
    assert any(r.get('requires_correction') for r in result['coverage']['requirements'])
    assert 'C1' in audit['unsupported_cases']


@pytest.mark.parametrize('target',['EP7','EP3Plus','EP30','XEP3','EP3 本轮不测，EP7'])
def test_similar_identifiers_and_explicit_nonexecution_are_not_excluded(target):
    source=model_scope('EP3 本轮不测，不由此推断产品表现。')
    c=dict(source_refs=['P1'],title=f'{target} 展示入口',expected='有适配模型时展示入口')
    assert not list(model._effect_review({'C1':c},RULES[:1],source))


def test_scope_cannot_be_supplied_by_raw_document_or_open_question():
    c=dict(source_refs=['P1'],title='EP3 入口',expected='可找到模型')
    source=model_scope('EP3 本轮不测？')
    assert not list(model._effect_review({'C1':c},RULES[:1],source))
    raw=json.loads(model_scope('EP3 本轮不测。')[0]['text'])
    raw.pop('confirmed_criteria')
    assert not list(model._effect_review({'C1':c},RULES[:1],[dict(type='text',text=json.dumps(raw))]))


def test_manual_repair_receives_confirmed_constraints_but_not_out_of_batch_credit(monkeypatch):
    limits=json.loads(model_scope('EP3 本轮不测。')[0]['text'])['confirmed_criteria']
    calls=batches(monkeypatch,draft(['P12']))
    with pytest.raises(ValueError,match='invalid_refs'):
        model._repair_embedded_prd(draft(['P1']),RULES,dict(unsupported_cases={},uncovered_rule_ids=['P1-1']),
                                   'offline',criteria=limits)
    assert calls[0]['confirmed_criteria']==limits and calls[0]['allowed_source_ids']==['P1']


@pytest.mark.parametrize('first', ['invalid_model_response','model_timeout', 'model_request_failed',
                                   'response_too_large', 'invalid_mapping', 'unexpected_keys',
                                   'missing_key','model_http_403','model_http_429'])
@pytest.mark.parametrize('second',['ok','wrong_ref','timeout','unknown_key'])
def test_unreadable_review_can_only_use_the_existing_second_read(monkeypatch,first,second):
    docs=[dict(id='P8',text='出现故障；显示重新插拔；格式化 TF 卡')]
    base=[dict(id='P8-1',source='P8',text='出现故障',kind='text',domain='app'),
          dict(id='P8-2',source='P8',text='提示重新插拔',kind='text',domain='app')]
    calls=[]
    def read(_,content,system_prompt):
        body=json.loads(content[-1]['text'])
        calls.append(body)
        assert set(body['excerpts'])=={'P8.2','P8.3'}
        if len(calls)==1:
            if first=='invalid_mapping':return dict(links=[]),{},'bad1'
            if first=='unexpected_keys':return dict(links={'P9.1':'app'}),{},'bad1'
            raise ValueError(first)
        if second=='timeout':raise ValueError('model_timeout')
        reply={'P8.2':['P8-2'],'P8.3':'app'}
        if second=='wrong_ref':reply['P8.2']=['P9-1']
        if second=='unknown_key':reply['P9.1']='app'
        return dict(links=reply),{},'fixed'
    monkeypatch.setattr(model,'_call',read)
    rows,receipt=model._reconcile_prd_sources_chunked('offline',docs,base,verify_sources=True)
    retry=first not in ('missing_key','model_http_403','model_http_429')
    assert len(calls)==(2 if retry else 1)
    assert receipt['links']['P8.1']==['P8-1']
    if retry and second=='ok':
        assert receipt['completed'] and receipt['recheck_request_ids']==['fixed']
        assert rows[-1]['text']=='格式化 TF 卡' and rows[-1]['domain']=='app'
    else:
        assert not receipt['completed'] and receipt['pending'] and rows==base


def test_unverified_document_keeps_one_call_on_error(monkeypatch):
    calls=batches(monkeypatch,dict(links=None))
    _,r=model._reconcile_prd_sources_chunked('offline',[dict(id='P1',text='显示对应文案；展示说明；提示重试')],RULES)
    assert not r['completed'] and len(calls)==1
