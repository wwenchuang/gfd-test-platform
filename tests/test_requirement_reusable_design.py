from copy import deepcopy

import pytest

from task_server.services import requirement_coverage as coverage
from task_server.services import requirement_design_model as model
from task_server.services import requirement_mobile_retry as retry
from task_server.services import requirement_reusable_design as reuse


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def unexpected(*a, **kw):
        pytest.fail('No model, network, or source ingestion expected')
    monkeypatch.setattr(model,'_request_model',unexpected)
    monkeypatch.setattr(model,'_call',unexpected)
    state = dict(targeted=True,continuation=True,used=4,limit=10)
    before = deepcopy(state)
    token = model._RUN_BUDGET.set(state)
    try:
        yield
        assert state == before
    finally:
        model._RUN_BUDGET.reset(token)


def check(key, text, api=False):
    row = dict(title=text,platforms=['android','ios'],precondition='测试账号有多条商品记录',
               steps=['从列表打开商品详情', '选择商品并查看该商品的详情页'],expected=text,
               evidence='完整操作录像和详情页截图',rule_ids=[key],api_scenarios=[])
    if api:
        row['api_scenarios'].append(dict(kind='normal',title='按账号读取',source_ref=key,
            precondition='两账号各有独立记录',steps=['查询当前用户的商品列表'],expected='仅返回当前用户的商品'))
    return row


def seal(prev):
    prev['evidence']['audit_sha256'] = coverage.audit_fingerprint(prev)


def sample():
    texts = ['展示当前商品的名称','显示当前商品的价格','查询当前用户的商品列表','展示商品余量']
    source=dict(title='商品详情',material_scope='refreshed',requirement_ref=dict(requirement_id='3'),
                clauses=[dict(id=f'P{i}',text='当前登录用户在打开商品详情后，应'+t+'。') for i,t in enumerate(texts,1)],prototypes=[],
                version='1',app='com.example')
    rules=[dict(id=c['id']+'-1',text=c['text'],source=c['id'],kind='text',domain='app')
           for c in source['clauses']]
    reply=dict(questions=['无库存时是否还展示价格？'],checks=[
        check('P1-1',texts[0]),check('P2-1','显示优惠前的价格'),check('P3-1',texts[2],True)])
    draft=retry.validated_batch(reply,rules[:3],{'P3-1'})
    draft['cases'][0]['plan']['prerequisites']=['准备两种不同名称的商品']
    _,manifest,h=model._input(source,None)
    prev=model._compile_design(draft,source,manifest,[])
    prev['coverage']['requirements']=[dict(audit_rule=r['id'],source=r['source'],text=r['text'],
        subject=r['text'],case_ids=[f'C{i}'] if i in (1,3) else []) for i,r in enumerate(rules,1)]
    prev['checks']['partial']=True
    review=dict(checked=4,added=[],pending=[],completed=True,links={r['source']+'.1':[r['id']] for r in rules})
    audit=dict(skill_revision=coverage.AUDIT_REVISION,source_review=review,rule_count=4,completed=True,
               unsupported_cases={'C2':['原文没有指定为优惠前价格']},suspended_links={'P2-1':['C2']},
               missing_rule_count=0,uncovered_rule_ids=['P2-1','P4-1'])
    prev['evidence']=dict(input_sha256=h,prompt_version=model.PROMPT_VERSION,
                          embedded_prd_audit=audit,source_manifest=manifest)
    seal(prev)
    return source,rules,prev,h


def redraft(prepared):
    tests=[check(r['id'],r['text'],r['id']=='P3-1') for r in prepared['rules']]
    draft=retry.validated_batch(dict(checks=tests,questions=['商品下架后是否显示？']),
                                prepared['rules'],{'P3-1'}&set(prepared['receipt']['rule_ids']))
    return model._merge_scoped_drafts(deepcopy(prepared['combined']), draft, 'New')


def test_only_evidenced_checks_survive_and_fresh_audit_has_no_inherited_links():
    args=sample()
    before=deepcopy(args)
    v=reuse.prepare(*args)
    kept=v['combined']
    assert [r['id'] for r in v['rules']]==['P2-1','P3-1','P4-1']
    assert v['receipt']['uncovered_rule_ids']==['P2-1','P4-1']
    assert v['receipt']['redo_cases'][0]['id']=='C2'
    assert v['receipt']['redo_cases'][0]['objections']==['原文没有指定为优惠前价格']
    assert 'missing_api_rule_ids' in v['receipt']['redo_cases'][1]['reasons']
    assert v['receipt']['retained_case_ids']==['C1']
    assert set(kept)=={'points','cases','questions'}
    assert kept['questions']==args[2]['questions']
    saved=kept['cases'][0]
    assert saved['_candidate_rules']==['P1-1']
    for key in ('precondition','steps','expected','plan','title'):
        assert saved[key]==args[2]['cases'][0][key]
    assert v['api_review']==dict(reads={'P3'},targets={'P3-1':'P3'},unbound=set(),claims={})
    assert not reuse.verify_replacements(v,kept)['complete']
    combined=redraft(v)
    assert reuse.verify_replacements(v,combined)==dict(complete=True,unresolved_case_ids=[],
            missing_rule_ids=[],rewritten_rule_ids=['P2-1','P3-1','P4-1'])
    src,_,prev,_=args
    result=model._compile_design(combined,src,prev['evidence']['source_manifest'],[])
    assert len(result['cases'])==4 and result['coverage']['requirements']==[]
    assert not coverage.audit_complete(result)
    assert args==before
    saved['steps'].clear()
    assert args==before
    with pytest.raises(ValueError):
        reuse.verify_replacements(v,kept)


def test_api_evidence_is_positional_and_part_of_signed_audit():
    src,rules,prev,h=sample()
    prev['evidence']['embedded_prd_audit']['api_rule_ids']={'C3':['P3-1']}
    with pytest.raises(ValueError):
        reuse.prepare(src,rules,prev,h)
    seal(prev)
    v=reuse.prepare(src,rules,prev,h)
    assert v['receipt']['retained_case_ids']==['C1','C3']
    api=v['combined']['cases'][1]
    assert api['_api_rule_ids']==['P3-1']
    assert api['api_scenarios']==prev['cases'][2]['api_scenarios']
    assert v['api_review']['claims']=={('C3',model._json(api['api_scenarios'][0])):{'P3-1'}}
    assert reuse.verify_replacements(v,redraft(v))['complete']
    for ids in ([],['P1-1'],['P3'],['P3-1','P3-1']):
        prev['evidence']['embedded_prd_audit']['api_rule_ids']={'C3':ids}
        seal(prev)
        assert 'C3' not in reuse.prepare(src,rules,prev,h)['receipt']['retained_case_ids']


@pytest.mark.parametrize('reason',('unverified','missing','wrong_ref','weak_expected','pending','automated',
                                   'bad_plan','blank_step','disputed','no_evidence','wrong_platform'))
def test_dubious_case_routed_for_rewrite(reason):
    src,rules,prev,h=sample()
    case=prev['cases'][0]
    audit=prev['evidence']['embedded_prd_audit']
    if reason=='unverified':audit.update(completed=False,reason='invalid_prd_review_case')
    if reason=='missing':prev['coverage']['requirements'][0]['case_ids']=[]
    if reason=='wrong_ref':case['source_refs']=['P2']
    if reason=='weak_expected':case['expected']='符合预期。'
    if reason=='pending':case['expected']='名称还待确认'
    if reason=='automated':case['plan']['kind']='ui'
    if reason=='bad_plan':case['plan']['prerequisites']=[None]
    if reason=='blank_step':case['steps']=['']
    if reason=='disputed':audit['unsupported_cases']['C1']=['没有依据']
    if reason=='no_evidence':case['plan']['evidence']=''
    if reason=='wrong_platform':case['plan']['platforms']=['unknown']
    seal(prev)
    v=reuse.prepare(src,rules,prev,h)
    assert 'P1-1' in v['receipt']['rule_ids'] and 'C1' not in v['receipt']['retained_case_ids']


@pytest.mark.parametrize('kind',('drop_old','drop_question','partial','repeat','bad_api','missing_api','guess_id'))
def test_require_full_rewrite_and_preserve_original_issues(kind):
    v=reuse.prepare(*sample())
    d=redraft(v)
    if kind=='drop_old':d['cases'].pop(0)
    if kind=='drop_question':d['questions'].pop(0)
    if kind=='partial':d['cases'].pop(3)
    if kind=='repeat':d['cases'][1]['expected']='显示优惠前的价格'
    if kind=='bad_api':d['cases'][2]['_api_rule_ids']=['P2-1']
    if kind=='missing_api':d['cases'][2].update(api_scenarios=[],_api_rule_ids=[])
    if kind=='guess_id':d['cases'][1]['_candidate_rules']=['P1-1']
    if kind in ('drop_old','drop_question','bad_api','guess_id'):
        with pytest.raises(ValueError):
            reuse.verify_replacements(v,d)
    else:
        check=reuse.verify_replacements(v,d)
        assert not check['complete']
        assert check['missing_rule_ids']==[dict(partial='P4-1',repeat='P2-1',missing_api='P3-1')[kind]]


def test_must_reverify_materials_and_keep_unreviewed_source_units():
    src,rules,prev,h=sample()
    audit=prev['evidence']['embedded_prd_audit']
    audit['source_review']['links'].pop('P4.1')
    audit['source_review'].update(completed=False,pending=['P4.1'])
    audit.update(completed=False,rule_review_completed=True,reason='incomplete_source_review')
    seal(prev)
    v=reuse.prepare(src,rules,prev,h)
    assert v['receipt']['pending_sources']==['P4.1']
    assert v['receipt']['retained_case_ids']==['C1']
    fresh=deepcopy(audit['source_review'])
    fresh.update(completed=True,pending=[],added=['P4-2'])
    fresh['links']['P4.1']=['P4-2']
    new=rules+[dict(rules[-1],id='P4-2')]
    v=reuse.prepare(src,rules,prev,h,rules=new,source_review=fresh)
    assert v['receipt']['added_rule_ids']==['P4-2']
    assert 'P4-2' in v['receipt']['rule_ids']
    with pytest.raises(ValueError):reuse.prepare(src,rules,prev,'other')
    with pytest.raises(ValueError):reuse.prepare(src,rules,prev,h,rules=new)
    new[0]=dict(new[0],text='替换原规则')
    with pytest.raises(ValueError):reuse.prepare(src,rules,prev,h,rules=new,source_review=fresh)


def test_cross_source_dispute_rechecks_both_refs_even_when_other_cases_cover_them():
    src,rules,prev,h=sample()
    # C2 is a combined check. C1 supporting P1 cannot repair the disputed C2 branch.
    prev['cases'][1].update(source_refs=['P1','P2'],point_ids=['T1','T2'])
    prev['evidence']['embedded_prd_audit']['suspended_links']['P1-1']=['C2']
    seal(prev)
    v=reuse.prepare(src,rules,prev,h)
    assert v['receipt']['retained_case_ids']==['C1']
    assert v['receipt']['redo_cases'][0]['rule_ids']==['P1-1','P2-1']
    combined=redraft(v)
    assert reuse.verify_replacements(v,combined)['complete']
    combined['cases'].pop(1)
    assert reuse.verify_replacements(v,combined)==dict(complete=False,unresolved_case_ids=['C2'],
            missing_rule_ids=['P1-1'],rewritten_rule_ids=['P2-1','P3-1','P4-1'])


def test_unknown_case_objection_reroutes_cited_source_without_proposing_a_link():
    src,rules,prev,h=sample()
    audit=prev['evidence']['embedded_prd_audit']
    audit.pop('suspended_links')
    fresh=deepcopy(audit['source_review'])
    fresh.update(added=['P2-2'])
    fresh['links']['P2.1']=['P2-1','P2-2']
    new=rules+[dict(rules[1],id='P2-2')]
    seal(prev)
    v=reuse.prepare(src,rules,prev,h,rules=new,source_review=fresh)
    assert v['receipt']['redo_cases'][0]['rule_ids']==['P2-1','P2-2']
    assert v['receipt']['redo_cases'][0]['case']['_candidate_rules']==[]
    assert v['receipt']['unsupported_cases']==audit['unsupported_cases']


def test_prior_pending_source_does_not_justify_reusing_its_only_case():
    src,rules,prev,h=sample()
    audit=prev['evidence']['embedded_prd_audit']
    audit['source_review']['links'].pop('P1.1')
    audit['source_review'].update(completed=False,pending=['P1.1'],issues={'P1.1':'invalid_reference'})
    audit.update(completed=False,rule_review_completed=True,reason='incomplete_source_review')
    seal(prev)
    v=reuse.prepare(src,rules,prev,h)
    assert v['receipt']['retained_case_ids']==[]
    assert v['receipt']['source_issues']=={'P1.1':'invalid_reference'}
    assert v['receipt']['pending_sources']==['P1.1']
    assert v['combined']['questions']==prev['questions']
    assert v['receipt']['rule_ids']==[r['id'] for r in rules]


@pytest.mark.parametrize('reuse_api',[False,True])
def test_targeted_generation_merges_retained_and_new_before_fresh_audit(monkeypatch,reuse_api):
    from task_server.services import requirement_focused_retry as focus
    src,rules,prev,h=sample()
    prev['evidence']['confirmed_design']=[]
    if reuse_api:
        prev['evidence']['embedded_prd_audit']['api_rule_ids']={'C3':['P3-1']}
        seal(prev)
    checkpoint=dict(rules=rules,result=prev,confirmations=[])
    content,manifest,_=model._input(src,None)
    content=focus.bind(content,[])
    review=prev['evidence']['embedded_prd_audit']['source_review']
    work=retry.prepare_revision(src,checkpoint,h,rules,review)
    api_review={'_reuse':work}
    log=[]
    captured=[]
    def group(engine,blocks,brief,group,targets,repairs,*,incomplete):
        captured.extend(r['id'] for r in group)
        assert brief['to_correct'][0]['objections']==['原文没有指定为优惠前价格']
        reply=dict(checks=[check(r['id'],r['text'],r['id']=='P3-1') for r in group],questions=[])
        return retry.validated_batch(reply,group,set(targets)&set(captured)),{},'offline'
    monkeypatch.setattr(retry,'_make_group',group)
    run=dict(model._RUN_BUDGET.get(),reuse_verified=True)
    token=model._RUN_BUDGET.set(run)
    try:
        updated,_,_=retry.design_checks('test',content,rules,prev,log,api_review)
        assert captured==(['P2-1','P4-1'] if reuse_api else ['P2-1','P3-1','P4-1'])
        assert not api_review.get('format_gaps') and log[-1]['verification']['complete']
        assert updated['questions']==prev['questions']
        assert [c['id'] for c in updated['cases']]==['C1','C2','C3','C4']
        assert set(run['design_candidates'])=={c['id'] for c in updated['cases']}
        api_id='C2' if reuse_api else 'C3'
        assert run['design_api_refs']=={api_id:['P3-1']}
        assert api_review['claims']=={(api_id,model._json(prev['cases'][2]['api_scenarios'][0])):{'P3-1'}}
        assembled=model._compile_design(updated,src,manifest,[])
        assert not coverage.audit_complete(assembled)
        assert all('_candidate_rules' not in c and '_api_rule_ids' not in c for c in assembled['cases'])
    finally:
        model._RUN_BUDGET.reset(token)


def with_unlinked_branch():
    src,rules,prev,h=sample()
    branch=deepcopy(prev['cases'][0])
    branch.update(id='C4',point_ids=['T4'],precondition='账号没有商品记录',
                  steps=['进入空商品列表'],expected='商品列表没有商品名称',title='空列表')
    prev['cases'].append(branch)
    prev['points'].append(dict(prev['points'][0],id='T4',title=branch['title'],expected=branch['expected']))
    seal(prev)
    return src,rules,prev,h


def test_unlinked_branch_is_only_rechecked_and_has_no_rewrite_credit():
    src,rules,prev,h=with_unlinked_branch()
    work=reuse.prepare(src,rules,prev,h)
    assert work['receipt']['retained_case_ids']==['C1']
    assert work['receipt']['recheck_case_ids']==['C4']
    assert work['receipt']['rule_ids']==['P2-1','P3-1','P4-1']
    saved=work['combined']['cases'][1]
    assert saved['_candidate_rules']==[]
    assert saved['steps']==prev['cases'][3]['steps']
    merged=redraft(work)
    assert reuse.verify_replacements(work,merged)['complete']
    result=model._compile_design(merged,src,prev['evidence']['source_manifest'],[])
    assert not result['coverage']['requirements'] and not coverage.audit_complete(result)
    merged['cases'][1]['_candidate_rules']=['P1-1']
    with pytest.raises(ValueError):
        reuse.verify_replacements(work,merged)
    prev['coverage']['requirements'][0]['case_ids']=[]
    seal(prev)
    work=reuse.prepare(src,rules,prev,h)
    assert work['receipt']['recheck_case_ids']==['C1','C4']
    assert 'P1-1' in work['receipt']['rule_ids']


@pytest.mark.parametrize('problem',['pending_material','objection','suspended','bad_ref','bad_plan','unknown_api',
                                    'unverified','pending_outcome','placeholder'])
def test_unlinked_problem_cannot_hide_in_recheck_queue(problem):
    src,rules,prev,h=with_unlinked_branch()
    case=prev['cases'][-1]
    audit=prev['evidence']['embedded_prd_audit']
    if problem=='pending_material':
        audit['source_review']['links'].pop('P1.1')
        audit['source_review'].update(completed=False,pending=['P1.1'])
        audit.update(completed=False,rule_review_completed=True,reason='incomplete_source_review')
    if problem=='objection':audit['unsupported_cases']['C4']=['该断言没有依据']
    if problem=='suspended':audit['suspended_links']['P1-1']=['C4']
    if problem=='bad_ref':case['source_refs']=['P2']
    if problem=='bad_plan':case['plan']['kind']='ui'
    if problem=='unknown_api':case['api_scenarios']=prev['cases'][2]['api_scenarios']
    if problem=='unverified':audit.update(completed=False,reason='invalid_prd_review_case')
    if problem=='pending_outcome':case['api_outcome_gaps']=[dict(source='P1',title='价格')]
    if problem=='placeholder':case['expected']='符合预期。'
    seal(prev)
    receipt=reuse.prepare(src,rules,prev,h)['receipt']
    assert not receipt['recheck_case_ids']
    assert 'C4' in {r['id'] for r in receipt['redo_cases']}
    assert 'P1-1' in receipt['rule_ids']


def test_unlinked_api_with_signed_origins_cannot_fill_read_gap():
    src,rules,prev,h=sample()
    prev['coverage']['requirements'][2]['case_ids']=[]
    audit=prev['evidence']['embedded_prd_audit']
    audit['api_rule_ids']={'C3':['P3-1']}
    prev['evidence']['confirmed_design']=[]
    seal(prev)
    checkpoint=dict(rules=rules,result=prev,confirmations=[])
    work=retry.prepare_revision(src,checkpoint,h,rules,audit['source_review'])
    assert work['receipt']['recheck_case_ids']==['C3']
    assert not work['api_review']['claims']
    assert 'P3-1' in work['receipt']['rule_ids']
    assert work['combined']['cases'][1]['_api_rule_ids']==['P3-1']


def test_same_source_original_and_pending_branches_visible_but_duplicates_cannot_rewrite(monkeypatch):
    from task_server.services import requirement_focused_retry as focus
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
    def group(engine,blocks,brief,group,targets,repairs,*,incomplete):
        assert [r['id'] for r in group]==['P2-1','P4-1','P1-2']
        checks=brief['existing_checks']
        assert [c['expected'] for c in checks]==[prev['cases'][i]['expected'] for i in (0,3)]
        for i,c in zip((0,3),checks):
            assert c['platforms']==prev['cases'][i]['plan']['platforms']
            assert c['steps']==prev['cases'][i]['steps'] and c['sources']==['P1']
            assert c['precondition']==prev['cases'][i]['precondition']
        parts=[check(r['id'],r['text']) for r in group[:2]]
        # Repeat P2 once and try to reuse an unlinked P1 branch under a fresh title.
        parts.append(dict(parts[0],title='名称不同，操作与结果相同'))
        parts.append(dict(check('P1-2',checks[1]['expected']),steps=checks[1]['steps'],
                          precondition=checks[1]['precondition'],title='仅修改标题'))
        draft=retry.validated_batch(dict(checks=parts,questions=['缺货时如何处理？']),group,set())
        draft['cases'][-1]['plan']['prerequisites']=checks[1]['prerequisites']
        return draft,{},'offline'
    monkeypatch.setattr(retry,'_make_group',group)
    run=dict(model._RUN_BUDGET.get(),reuse_verified=True)
    token=model._RUN_BUDGET.set(run)
    try:
        updated,_,_=retry.design_checks('test',focus.bind(content,[]),new,prev,log,api_review)
        assert log[-1]['recheck']==['C4'] and len(log[-1]['duplicates'])==2
        assert log[-1]['recheck_ids']=={'C4':'C3'}
        assert log[-1]['verification']['missing_rule_ids']==['P1-2']
        assert log[-1]['rewritten']==['P2-1','P4-1']
        assert api_review['format_gaps'][0][0]=='incomplete_replacement'
        assert len(updated['cases'])==len(updated['points'])==5
        assert '缺货时如何处理？' in updated['questions']
        assert run['design_candidates']['C3']==[]
        result=model._compile_design(updated,src,manifest,[])
        assert not result['coverage']['requirements'] and not coverage.audit_complete(result)
    finally:
        model._RUN_BUDGET.reset(token)


@pytest.mark.parametrize('field',['platforms','prerequisites','evidence','precondition','steps','expected','api','source'])
def test_distinct_checks_survive_compaction(field):
    work=reuse.prepare(*sample())
    merged=redraft(work)
    extra=deepcopy(merged['cases'][1])
    extra.update(id='Extra',point_ids=['AdditionalPoint'])
    point=dict(merged['points'][1],id='AdditionalPoint')
    if field=='platforms':extra['plan']['platforms']=['ios']
    if field=='prerequisites':extra['plan']['prerequisites']=['准备无库存商品']
    if field=='evidence':extra['plan']['evidence']='保留仓库库存与详情页数据'
    if field=='precondition':extra['precondition']='账号没有商品记录'
    if field=='steps':extra['steps']=['取消选择商品并返回']
    if field=='expected':extra['expected']='不显示商品价格'
    if field=='api':
        extra['_api_rule_ids']=['P2-1']
        extra['api_scenarios']=[dict(merged['cases'][2]['api_scenarios'][0],source_ref='P2')]
    if field=='source':
        extra['_candidate_rules']=['P4-1']
        point['refs']=['P4']
    merged['cases'].append(extra)
    merged['points'].append(point)
    before=deepcopy(merged)
    compact,duplicates=reuse.compact_replacements(work,merged)
    assert not duplicates and compact==before==merged
    assert reuse.verify_replacements(work,compact)['complete']


def test_new_audit_can_dispute_pending_and_withhold_previously_valid_link(monkeypatch):
    src,rules,prev,h=with_unlinked_branch()
    work=reuse.prepare(src,rules,prev,h)
    combined=redraft(work)
    result=model._compile_design(combined,src,prev['evidence']['source_manifest'],[])
    content,_,_=model._input(src,None)
    def review(engine,materials,instruction,inventory,cases,*args,**kwargs):
        assert inventory==rules
        assert {c['id'] for c in cases}=={c['id'] for c in combined['cases']}
        assert not any('_candidate_rules' in c for c in cases)
        return {r['id']:[] for r in inventory},{'C4':['原文没有明确该条件']},['offline']
    monkeypatch.setattr(model,'_review_rule_groups',review)
    receipt=model._audit_embedded_prd(result,rules,'test',content)
    assert receipt['unsupported_cases']=={'C4':['原文没有明确该条件']}
    assert 'P1-1' in receipt['uncovered_rule_ids']
    assert not any(row['case_ids'] for row in result['coverage']['requirements'])


def test_same_source_new_duplicate_preserves_explicit_hints_and_only_one_operation():
    work=reuse.prepare(*sample())
    work['rules'].append(dict(work['rules'][0],id='P2-2'))
    work['receipt']['rule_ids'].append('P2-2')
    merged=redraft(work)
    before=deepcopy(merged)
    compact,duplicates=reuse.compact_replacements(work,merged)
    assert merged==before and len(duplicates)==1
    assert compact['cases'][1]['_candidate_rules']==['P2-1','P2-2']
    assert len(compact['cases'])==len(compact['points'])==4
    assert reuse.verify_replacements(work,compact)['complete']
    merged['cases'][-1]['_candidate_rules']=['Unknown']
    with pytest.raises(ValueError):
        reuse.compact_replacements(work,merged)


def test_prior_uncontested_row_contrary_to_confirmed_cap_must_be_corrected():
    s,r,prev,h=sample()
    c=prev['cases'][0]
    c['title']='订单历史记录'
    c['expected']='若有初始值则共 11 行。'
    prev['evidence']['confirmed_design']=['订单历史最多展示 10 行，包含首行初始值。']
    seal(prev)
    frozen=deepcopy(prev)
    data=reuse.prepare(s,r,prev,h)
    assert c['id'] not in data['receipt']['retained_case_ids']
    row=next(x for x in data['receipt']['redo_cases'] if x['id']==c['id'])
    assert 'confirmed_limit_conflict' in row['reasons'] and '11 行' in row['objections'][-1]
    assert prev==frozen
