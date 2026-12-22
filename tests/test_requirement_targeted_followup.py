"""An opportunity for a bounded correction never certifies the candidate."""
import json
from copy import deepcopy
import pytest
from task_server.services import requirement_design_model as model


def audit(missing, objections, **updates):
    data = dict(completed=True, uncovered_rule_ids=list(missing),
                unsupported_cases={k:['依据有误'] for k in objections}, request_ids=['r1','r2'])
    return {**data,**updates}


@pytest.mark.parametrize(('missing','issues','done','expected'),[
    (['P1-1'],['R1'], True,True),
    (['P1-1'],['R1','R2'],True,False),
    (['P1-2'],['R1'],True,False),
    (['P1-1','P2-1'],[], True,False),
    (['P1-1'],['R1'],False,False),
    ([],['R1'],True,True),
])
def test_progress_can_schedule_but_not_promote(missing,issues,done,expected):
    initial=audit(['P1-1'],['C1','C2'])
    amended=audit(missing,issues,completed=done)
    assert model._repair_progress(initial,amended) is expected
    verdict=model._repair_verdict(amended,{'C1','C2','P1-1'},{'R1','P1-1'})
    assert not verdict['accepted']


@pytest.mark.parametrize('focused,limit,kind,count,ok',[
    (True,5,'manual',1,True), (False,10,'manual',1,False),
    (True,None,'manual',1,False), (True,10,'api',1,False),
    (True,5,'manual',7,False), (True,6,'manual',7,True),
    (True,5,'manual',6,True),
])
def test_combined_case_followup_requires_original_api_path_and_budget(focused,limit,kind,count,ok):
    rows=[dict(id=f'C{i}',plan={'kind':kind},api_scenarios=[{'id':'read'}]) for i in range(count)]
    a=audit([], [c['id'] for c in rows])
    token=model._RUN_BUDGET.set(dict(targeted=focused,used=0,limit=limit))
    try:
        assert model._followup_possible(a,{'cases':rows},[{'type':'text'}]) is ok
        assert model._RUN_BUDGET.get()['used']==0
    finally:
        model._RUN_BUDGET.reset(token)


def test_first_pass_mobile_supplement_only_sees_questions_for_current_gaps(monkeypatch):
    def row(key, text):
        return dict(id=key,source=key.partition('-')[0],text=text)
    rules=[row('P1-1','展示已确认记录'),row('P1-10','区分两种设备'),row('P2-1','区分两种设备')]
    questions=['P1-1 对应记录如何显示？','P1-10 如何区分？','如何“展示已确认记录”？',
               '“区分两种设备”依据哪个状态？','无定位的旧问题']
    first=dict(title='查看设备',rule_ids=['P1-10'],precondition='已连接测试设备',steps=['进入页面'],
               expected='显示当前设备',evidence='设备截图')
    draft=model._manual_supplement(dict(checks=[first],questions=questions),rules)
    before=deepcopy(draft)
    content=[dict(type='text',text=json.dumps(dict(clauses=[dict(id='P1',text='展示已确认记录')])))]
    def reply(m, parts, **kw):
        payload=json.loads(parts[-1]['text'])
        assert payload['previous_questions']==[questions[0],questions[2]]
        assert payload['allowed_rule_ids']==['P1-1']
        assert 'confirmed_criteria' not in payload
        return dict(checks=[dict(first,title='查看记录',rule_ids=['P1-1'],expected='展示已确认记录',replaces=[])],
                    questions=[]),{},'req'
    monkeypatch.setattr(model,'_request_model',reply)
    result=model._repair_embedded_prd(draft,rules,audit(['P1-1'],[]),'fixture',source_content=content,recovery=[])
    assert draft==before and result['questions']==questions


@pytest.mark.parametrize('mode', ['ok','repeat','timeout','no_budget','new_issue','misbound'])
def test_dedup_retries_only_remaining_rule_and_never_manufactures_credit(monkeypatch,mode):
    from task_server.services import requirement_mobile_retry as retry, requirement_focused_retry as focus
    from test_requirement_reusable_design import with_unlinked_branch, check, seal
    src,rules,prev,h=with_unlinked_branch()
    prev['evidence']['confirmed_design']=[]
    audit=prev['evidence']['embedded_prd_audit']
    audit['api_rule_ids']={'C3':['P3-1']}
    seal(prev)
    new=rules+[dict(rules[0],id='P1-2',text='空商品列表的展示')]
    review=deepcopy(audit['source_review'])
    review.update(added=['P1-2'])
    review['links']['P1.1'].append('P1-2')
    work=retry.prepare_revision(src,dict(rules=rules,result=prev,confirmations=[]),h,new,review)
    content,manifest,_=model._input(src,None)
    api_review={'_reuse':work}
    log=[]
    original=deepcopy(prev)
    calls=[]
    def group(engine,blocks,brief,group,targets,repairs,*,incomplete):
        checks=brief['existing_checks']
        parts=[check(r['id'],r['text']) for r in group[:2]]
        parts.append(dict(check('P1-2',checks[1]['expected']),steps=checks[1]['steps'],
                          precondition=checks[1]['precondition'],title='只改标题'))
        draft=retry.validated_batch(dict(checks=parts,questions=['缺货时如何处理？']),group,set())
        draft['cases'][-1]['plan']['prerequisites']=checks[1]['prerequisites']
        return draft,{},'offline'
    def generate(_,blocks,system_prompt):
        body=json.loads(blocks[-1]['text'])
        calls.append(body)
        assert body['allowed_rule_ids']==['P1-2'] and len(body['existing_checks'])>=2
        if mode=='timeout':
            raise TimeoutError('private')
        part=check('P1-2','无商品时出现空列表')
        if mode=='repeat':
            prior=body['existing_checks'][1]
            part.update(steps=prior['steps'],precondition=prior['precondition'],expected=prior['expected'])
        if mode=='misbound':
            part['rule_ids']=['P4-1']
        return dict(checks=[part],questions=['检查新疑问？'] if mode=='new_issue' else []),{},'retry'
    monkeypatch.setattr(retry,'_make_group',group)
    monkeypatch.setattr(model,'_request_model',generate)
    budget=dict(targeted=True,continuation=True,used=4,limit=10 if mode=='no_budget' else 28,reuse_verified=True)
    token=model._RUN_BUDGET.set(budget)
    try:
        final,_,_=retry.design_checks('local',focus.bind(content,[]),new,prev,log,api_review)
    finally:
        model._RUN_BUDGET.reset(token)
    assert prev==original and '缺货时如何处理？' in final['questions']
    assert len(calls)==(0 if mode=='no_budget' else 1)
    assert 'private' not in str(log)
    if mode in ('ok','new_issue'):
        assert log[-1]['verification']['complete'] and not api_review.get('format_gaps')
        assert len(final['cases'])==6
        if mode=='new_issue':
            assert '检查新疑问？' in final['questions']
    else:
        assert log[-1]['verification']['missing_rule_ids']==['P1-2']
        assert api_review['format_gaps'][0][0]=='incomplete_replacement'
        assert len(final['cases'])==5


@pytest.mark.parametrize('mode',['ok','foreign','unknown','partial','claim','not_duplicate','missing','mixed'])
def test_retry_after_compaction_binds_same_inventory_and_original_questions(mode):
    from task_server.services import requirement_mobile_retry as retry
    from test_requirement_reusable_design import sample,seal
    token=model._RUN_BUDGET.set(dict(targeted=True))
    try:
        src,rules,prev,h=sample()
        prev['evidence']['confirmed_design']=[]
        a=prev['evidence']['embedded_prd_audit']
        note='原有用例和接口场景尚未逐项完成修订，请核对本轮记录。'
        a['format_issues']=[note]
        prev['questions'].append(note)
        case=dict(requested=['P1-1','P2-1'],rewritten=['P2-1'],
                  duplicates=[dict(id='New1_C1', kept='C1',rule_ids=['P1-1'])],
                  verification=dict(complete=False,missing_rule_ids=['P1-1'],rewritten_rule_ids=['P2-1'],
                                    unresolved_case_ids=['C7']))
        prev['evidence']['repairs']=[case]
        if mode=='foreign':
            case['verification']['missing_rule_ids']=['P99-1']
        if mode=='mixed':
            a['format_issues'].append('引用未核实')
        if mode=='unknown':
            a['format_issues']=['其他待核引用']
        if mode=='partial':
            a['missing_rule_count']=1
        if mode=='claim':
            case['verification']['complete']=True
        if mode=='not_duplicate':
            case['duplicates']=[]
        if mode=='missing':
            prev['evidence']['repairs']=[]
        seal(prev)
        frozen=deepcopy(prev)
        item=retry.prepare_revision(src,dict(rules=rules,result=prev,confirmations=[]),h,rules,a['source_review'])
        if mode=='ok':
            assert item and 'P1-1' in item['receipt']['rule_ids']
            assert item['combined']['questions']==prev['questions']
            assert item['receipt']['retry_duplicate_rules']==['P1-1']
        else:
            assert item is None
        assert prev==frozen
    finally:
        model._RUN_BUDGET.reset(token)
