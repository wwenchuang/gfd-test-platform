"""Focused retries must retain unaffected checks and not inflate evidence."""
import json
from copy import deepcopy
import pytest
from task_server.services import requirement_design_model as model, requirement_mobile_retry as retry


def check(*keys):
    return dict(rule_ids=list(keys),title='验证 '+keys[0],precondition='当前设备在线',
                steps=['打开详情'],expected='显示对应状态',evidence='详情截图',
                platforms=['android','ios'],api_scenarios=[])


def rule(key):
    return dict(id=key,source=key.partition('-')[0],text='显示对应状态',domain='app')


def grouped(monkeypatch, rows, keys, *, cap=5, targets=()):
    prompts=[]
    def fake(engine, blocks, system_prompt):
        prompts.append(json.loads(blocks[-1]['text']))
        return rows[len(prompts)-1],{},'r'+str(len(prompts))
    monkeypatch.setattr(model,'_call',fake)
    logs=[]
    missing=[]
    token=model._RUN_BUDGET.set(dict(targeted=True,continuation=True,used=0,limit=cap,confirmations=[]))
    try:
        result=retry._make_group('local',[],{},list(map(rule,keys)),set(targets),logs,incomplete=missing)
        return result[0],prompts,logs,missing
    finally:
        model._RUN_BUDGET.reset(token)


def test_single_bad_image_api_only_reasks_the_affected_check(monkeypatch):
    bad=dict(check('V1-1'),api_scenarios=[dict(source_ref='V1-1')])
    rows=[dict(checks=[check('P1-1'),bad],questions=['状态切换时是否刷新？']),
          dict(checks=[check('V1-1')],questions=[])]
    before=deepcopy(rows)
    draft,prompts,logs,missing=grouped(monkeypatch,rows,['P1-1','V1-1'])
    assert rows==before and missing==[] and len(prompts)==2
    assert [r['id'] for r in prompts[1]['rules']]==['V1-1']
    assert prompts[1]['allowed_api_rule_ids']==[]
    assert [r['title'] for r in draft['cases']]==['验证 P1-1','验证 V1-1']
    assert draft['questions']==['状态切换时是否刷新？']
    assert logs[0]['error_code']=='invalid_api_scenario_source'
    assert logs[0]['pending_rule_ids']==['V1-1']


def test_intersecting_groups_retry_together(monkeypatch):
    rows=[dict(checks=[check('P1-1'),check('P1-2','P1-3'),dict(check('P1-3'),steps=[])],questions=[]),
          dict(checks=[check('P1-2','P1-3')],questions=[])]
    draft,prompts,logs,missing=grouped(monkeypatch,rows,['P1-1','P1-2','P1-3'])
    assert missing==[] and len(draft['cases'])==2
    assert [r['id'] for r in prompts[1]['rules']]==['P1-2','P1-3']


def test_incomplete_or_foreign_rows_cannot_be_skipped(monkeypatch):
    for bad in (check('P3-1'),dict(check('P1-2'),rule_ids=None),dict(check('P1-2'),scripts=['run'])):
        rows=[dict(checks=[check('P1-1'),bad],questions=[]),
              dict(checks=[check('P1-1'),check('P1-2')],questions=[])]
        draft,prompts,logs,missing=grouped(monkeypatch,rows,['P1-1','P1-2'])
        assert not missing and len(draft['cases'])==2
        assert len(prompts[1]['rules'])==2


def test_missing_required_read_does_not_cost_unrelated_image(monkeypatch):
    rows=[dict(checks=[check('V1-1'),check('P1-1')],questions=[])]
    draft,prompts,logs,missing=grouped(monkeypatch,rows,['P1-1','V1-1'],cap=1,targets=['P1-1'])
    assert [v['id'] for v in draft['cases']]==['C1'] and missing==['P1-1']
    assert len(prompts)==1 and logs[-1]['error_code']=='model_call_budget'


def test_long_review_recovers_late_bad_rows_and_never_assigns_unverified_hint(monkeypatch):
    # Each page needs its own corrected model reply. A global cap of two loses
    # the valid late rows even while the request still has room for all four.
    rules=[rule(f'P{n}-1') for n in range(1,86)]
    cases=[dict(id=f'C{n}',source_refs=[f'P{n}'],title='打开',steps=['查看'],expected='显示对应状态')
           for n in range(1,86)]
    calls=[]
    def fake(engine, content, system_prompt):
        body=json.loads(content[-1]['text'])
        calls.append(body)
        keys=list(body['review_template']['coverage'])
        assert list(body['same_source_case_ids'])==keys==list(body['check_first'])
        assert all(k.startswith('R') for k in keys)
        assert all(c==body['same_source_case_ids'][k] for k,c in body['check_first'].items())
        reply={k:[] for k in keys}
        if len(keys)>1:
            reply[keys[-1]]=['Redraft22C7']
        else:
            reply[keys[-1]]=body['same_source_case_ids'][keys[-1]]
        return dict(coverage=reply,unsupported={}),{},str(len(calls))
    monkeypatch.setattr(model,'_call',fake)
    token=model._RUN_BUDGET.set(dict(targeted=True, continuation=True,limit=15,used=0,
        design_candidates={f'C{n}':[f'P{n}-1','P1-1'] for n in range(1,86)}))
    recovery=[]
    try:
        result,_,_=model._review_rule_groups('offline',[dict(type='text',text='{}')],'',rules,cases,[],
                                              recovery=recovery,verified_mobile=True)
        assert len(result)==85 and result['P1-1']==[] and result['P84-1']==['C84']
        assert len([x for x in recovery if x.get('reason')=='invalid_case'])>=3
        assert model._RUN_BUDGET.get()['used']==len(calls)
    finally:
        model._RUN_BUDGET.reset(token)


def test_operator_decision_preserves_untruncated_original_rows_outside_local_sources():
    from task_server.services.requirement_focused_retry import decision_context
    table='【文档表格 页面规则 V3 第 2 行】设备 | 运行中 | 蓝色 | 呼吸'
    doc=dict(clauses=[dict(id='P1',text='旧分组'),dict(id='P2',text=table)])
    assert decision_context(doc,['V3'])=={}
    answers=['新固件按页面规则表核对']
    doc['operator_decisions']=answers
    other=decision_context(doc,['V3'])
    assert other==dict(operator_decisions=answers,related_original_text=['旧分组',table])
    assert decision_context(doc,['P2'])['related_original_text']==['旧分组']
    assert not any('id' in k for k in other)


def test_cross_table_review_carries_locations_without_adding_rule_or_case_links(monkeypatch):
    from task_server.services import requirement_focused_retry as focus
    calls=[]
    def context(document, refs):
        calls.append(set(refs))
        return dict(table_evidence={'check':'other row', 'source':'P2'})
    def fake(engine, content, system_prompt):
        body=json.loads(content[-1]['text'])
        assert body['table_evidence']['source']=='P2'
        assert all('C2' not in ids for ids in body['same_source_case_ids'].values())
        return dict(coverage={k:[] for k in body['review_template']['coverage']},unsupported={}),{},'1'
    monkeypatch.setattr(focus,'table_context',context)
    monkeypatch.setattr(model,'_call',fake)
    doc=dict(clauses=[dict(id='P1',text='状态'),dict(id='P2',text='颜色')],operator_decisions=[])
    token=model._RUN_BUDGET.set(dict(targeted=True,continuation=True,limit=4,used=0))
    try:
        links,_,_=model._review_rule_groups('offline',[dict(type='text',text=json.dumps(doc))],'',
                    [rule('P1-1')],[dict(id='C1',source_refs=['P1'],title='打开',steps=['查看'],expected='显示状态')],
                    [],recovery=[],verified_mobile=True)
        assert links=={'P1-1':[]} and calls==[{'P1'}]
    finally:
        model._RUN_BUDGET.reset(token)


def test_two_level_map_keeps_policy_separate_from_firmware_advice():
    from task_server.services.requirement_focused_retry import mapping_context
    from task_server.services.requirement_table_context import review_table_context
    def line(kind,n,*fields):
        return f"【PRD 文档表格 · {kind} 第 {n} 行】" + ' ｜ '.join(fields)
    policy=line("状态联动",2,"解决方案","仅在已配置时出现","","")
    inputs=[dict(id='P1',text="相同一级纵向合并，按序排列"),
            dict(id='P2',text=line("状态联动",1,"模块","需求","说明","页面")+'\n'+policy),
            dict(id='P3',text=line("汇总",1,"一级分类","二级分类","上报原文/判断条件","处理建议")+'\n'+
                                  line("汇总",2,"系统问题","下载失败","download_failed","联系管理员")),
            dict(id='P4',text=line("汇总",3,"","解压失败","unzip_failed",""))]
    before=deepcopy(inputs)
    m=mapping_context(dict(clauses=inputs),{'P4'})
    assert m['display_clauses']==[dict(source='P2',text=policy)]
    assert m['aligned_rows']==review_table_context(inputs,{'P4'})
    assert m['aligned_rows'][0]['rows'][0]['level1_source']=='P3'
    assert m['aligned_rows'][0]['rows'][0]['advice']==''
    assert inputs==before
    assert mapping_context(dict(clauses=inputs[1:]),{'P4'})=={}


@pytest.mark.parametrize("change,allowed", [({},True),({'expected':'状态错误'}, False),
    ({'step':'看一眼'},False),({'case':'C2'},False),({'quote':'其他段落的相似状态'},False)])
def test_mobile_reread_requires_verbatim_source_action_and_outcome(monkeypatch,change,allowed):
    calls=[]
    row=rule("P1-1")
    original="打开面板后显示对应状态"
    cases=[dict(id="C1",source_refs=["P1"],steps=["打开面板查看"],expected="显示对应状态"),
           dict(id="C2",source_refs=["P2"],steps=["打开面板查看"],expected="显示对应状态")]
    doc=dict(operator_decisions=[],clauses=[dict(id='P1',text=original),dict(id='P2',text="其他段落的相似状态")])
    content=[dict(type='text',text=json.dumps(doc))]
    def fake(engine,content,system_prompt):
        body=json.loads(content[-1]['text'])
        calls.append(body['candidates'])
        reply=dict(case='C1',step='打开面板查看',expected='显示对应状态',quote=original)
        reply.update(change)
        return dict(links={'P1-1':[reply]},unsupported={}),{},'r2'
    monkeypatch.setattr(model,'_call',fake)
    token=model._RUN_BUDGET.set(dict(targeted=True,continuation=True,limit=12,used=2,reuse_verified=True))
    try:
        hits={'P1-1':[]}
        errors={}
        trace=model._desktop_empty_review('offline',content,[row],cases,hits,errors,
                      candidate_rules={'C1':['P1-1'],'C2':['P1-1']},mobile=True)
        assert calls==[{'P1-1':['C1']}]
        assert hits=={'P1-1':['C1'] if allowed else []}
        assert not errors and trace[0]['initial_empty']==['P1-1']
    finally:
        model._RUN_BUDGET.reset(token)


@pytest.mark.parametrize("step,wrong",[
    ("重复调整，直到历史记录总行数（含首行）达到 11 行，再观察",True),
    ("查看历史记录，确认列表总行数为 12 行",True),
    ("提交第 11 次请求，再核对列表",False),
    ("历史记录总行数不应达到 11 行",False),
    ("观察历史记录总行数为 10 行",False),
    ("构造超过 10 行的历史数据，检查显示结果",False),
    ("另一个表格调整至第 11 行",False),
])
def test_count_limit_distinguishes_visible_rows_from_number_of_inputs(step,wrong):
    decision='参数历史最多展示 10 行，包含首行初始值。'
    doc=dict(operator_decisions=[decision],clauses=[])
    token=model._RUN_BUDGET.set(dict(targeted=True,confirmations=[decision]))
    case=dict(title='参数历史记录',steps=[step],source_refs=[],expected='初始值在首行')
    try:
        issues=list(model._effect_review({'C1':case},[],[dict(type='text',text=json.dumps(doc))]))
        assert bool(issues)==wrong
    finally:
        model._RUN_BUDGET.reset(token)


@pytest.mark.parametrize("confirmed", [True, False])
def test_page_repeats_only_bound_acceptance_decisions_without_extending_links(monkeypatch,confirmed):
    answers=['按新表，固件 ≥ 3.1 的连接失败为橙色常亮。']
    raw='【PRD 文档表格 · 状态 第 2 行】固件 ≥ 3.1 ｜ 连接失败 ｜ 橙色 ｜ 常亮'
    doc=dict(operator_decisions=answers,clauses=[dict(id='P1',text=raw),
                                                 dict(id='P2',text='新灯效执行条件')])
    before=deepcopy(doc)
    calls=[]
    def fake(engine, content, system_prompt):
        payload=json.loads(content[-1]['text'])
        calls.append(payload)
        if confirmed:
            assert payload['operator_decisions']==answers
            assert payload['related_original_text']==[raw]
            assert '不得要求用例再证明' in system_prompt
        else:
            assert 'operator_decisions' not in payload and 'related_original_text' not in payload
        key=next(iter(payload['review_template']['coverage']))
        assert payload['same_source_case_ids'][key]==['C1']
        return dict(coverage={key:[]},unsupported={'C1':['当前版本条件不完整']}),{},'req'
    monkeypatch.setattr(model,'_call',fake)
    cases=[dict(id=k,title='检查灯光',steps=['模拟连接错误'],expected='橙色常亮',source_refs=[ref])
           for k,ref in [('C1','P2'),('C2','P1')]]
    token=model._RUN_BUDGET.set(dict(targeted=True,continuation=True,limit=3,used=0,
                                     confirmations=answers if confirmed else []))
    try:
        links,issues,_=model._review_rule_groups('offline',[dict(type='text',text=json.dumps(doc))],'',
                   [rule('P2-1')],cases,[],recovery=[],verified_mobile=True)
    finally:
        model._RUN_BUDGET.reset(token)
    assert doc==before and len(calls)==1
    assert links=={'P2-1':[]} and issues=={'C1':['当前版本条件不完整']}


@pytest.mark.parametrize("expected,source,wrong",[
    ("列表最多展示 10 条调整记录（若有出厂值则共 11 行）。", "Offset 历史记录，首行显示出厂值", True),
    ("列表最多展示 10 条调整记录（若有出厂值则共 11 行）。", "交易记录，首行显示原始余额", False),
    ("有出厂值时列表共 10 行，最近 9 条记录。", "Offset 历史记录，首行显示出厂值", False),
    ("仅显示含出厂值的 10 行，测试数据共 11 行。", "Offset 历史记录，首行显示出厂值", False),
    ("有出厂值时列表不可共 11 行。", "Offset 历史记录，首行显示出厂值", False),
    ("有出厂值时列表共显示 11 行。", "Offset 历史记录，首行显示出厂值", True),
])
def test_count_includes_fixed_row_when_title_omits_field(expected,source,wrong):
    from task_server.services.requirement_focused_retry import impossible_display
    notes=['Offset 历史最多展示 10 行，包含首行出厂值。']
    row=dict(title='历史记录排序与数量限制',steps=['查看历史记录列表'],expected=expected,source_refs=['P2'])
    assert bool(impossible_display(row,notes,{'P1':'Offset 历史记录，首行显示出厂值','P2':source}))==wrong


def test_merged_level1_is_explicit_and_scoped_in_design_and_review(monkeypatch):
    from task_server.services.requirement_focused_retry import mapping_context
    def row(n,*cells):
        return f'【PRD 文档表格 · 详情 第 {n} 行】'+' ｜ '.join(cells)
    header=row(1,'一级分类','二级分类','触发条件','解决方式')
    first=row(2,'网络','请求失败','timeout','检查连接')
    second=row(3,'','下载中断','read_error','')
    third=row(4,'设备','电量不足','low_battery','充电')
    clauses=[dict(id='P1',text='相同一级纵向合并，保留原文。'),
             dict(id='P2',text=header+'\n'+first),dict(id='P3',text=second),dict(id='P4',text=third)]
    doc=dict(operator_decisions=[],clauses=clauses)
    expected=[dict(table='详情',source='P3',row=3,level2='下载中断',level1='网络',
                   level1_source='P2',level1_row=2,merge_sources=['P1'])]
    assert mapping_context(doc,{'P3'})['merged_level1']==expected
    assert 'merged_level1' not in mapping_context(doc,{'P4'})
    assert 'merged_level1' not in mapping_context(dict(clauses=clauses[1:]),{'P3'})
    def fake(engine, content, system_prompt):
        body=json.loads(content[-1]['text'])
        assert body['merged_level1']==expected
        assert 'merged_level1' in system_prompt
        assert body['table_context'][0]['rows'][0]['advice']==''
        assert list(body['same_source_case_ids'].values())==[['C1']]
        return dict(coverage=dict.fromkeys(body['review_template']['coverage'],[]),unsupported={}),{},'req'
    token=model._RUN_BUDGET.set(dict(targeted=True,continuation=True,limit=2,used=0))
    monkeypatch.setattr(model,'_call',fake)
    try:
        links,_,_=model._review_rule_groups('offline',[dict(type='text',text=json.dumps(doc))],'',
                   [rule('P3-1')],[dict(id='C1',source_refs=['P3']),dict(id='C2',source_refs=['P2'])],
                   [],recovery=[],verified_mobile=True)
        assert links=={'P3-1':[]}
    finally:
        model._RUN_BUDGET.reset(token)


def test_recheck_routes_only_exact_open_questions_to_each_actual_batch(monkeypatch):
    questions=['P2-1 失败提示按哪一栏？','P2-10 的标题？','P2 表格重名？',
               'P2-1 失败提示按哪一栏？','P2-1 与 V1-1 的对应关系？','P2.3 原句？',
               '其他无编号的问题','P22-1 应用哪个版本？']
    doc=dict(title='页面',version='v',clauses=[dict(id='P2',text='失败提示')],operator_decisions=[])
    previous=dict(questions=questions,cases=[],evidence=dict(embedded_prd_audit=dict(unsupported_cases={})))
    frozen=deepcopy(previous)
    prompts=[]
    def fake(engine,blocks,system_prompt):
        body=json.loads(blocks[-1]['text'])
        prompts.append(body)
        if len(prompts)==1:
            return dict(checks=[check('P2-1')],questions=[questions[0]]),{},'a'
        return dict(checks=[check('P2-10')],questions=[]),{},'b'
    monkeypatch.setattr(model,'_call',fake)
    token=model._RUN_BUDGET.set(dict(targeted=True,continuation=True,used=0,limit=4,confirmations=[]))
    try:
        draft,_,_=retry.design_checks('local',[dict(type='text',text=json.dumps(doc))],
                [rule('P2-1'),rule('P2-10')],previous,[],{})
    finally:
        model._RUN_BUDGET.reset(token)
    assert prompts[0]['previous_questions']==[questions[k] for k in [0,1,2,4,5]]
    assert prompts[1]['previous_questions']==[questions[k] for k in [1,2,5]]
    assert prompts[1]['allowed_rule_ids']==['P2-10']
    assert previous==frozen
    assert draft['questions']==[questions[0]]
    assert all(not row['operator_decisions'] for row in prompts)


@pytest.mark.parametrize('row', ['P2-10 文案','XP2-1','P2-1b','P2-1.2','V2-1 图示','P20 内容'])
def test_retry_no_id_prefix_or_other_material_match(row):
    assert retry._questions_for_rules([row],[rule('P2-1')])==[]


def test_quoted_question_routes_only_with_unique_complete_phrase(monkeypatch):
    rows=[dict(rule('P2-1'),text='超过约定时间未收到回执时，提示超时。'),
          dict(rule('P2-10'),text='未收到回执时，需要排查网络。')]
    qs=['原文“超过约定时间未收到回执”中的超时要如何观测？',
        '较短的“超时”说明', '多处均有的「未收到回执」', 'P2-8 与“超过约定时间未收到回执”有关吗？',
        '不同措辞“超过约定时间收到回执”', '跨行“超过约定时间\n未收到回执”',
        "关于 '超过约定时间未收到回执' 请确认", '图中‘需要排查网络’说明什么？']
    doc=dict(title='设备管理',version='v',clauses=[dict(id='P2',text='页面提示')],operator_decisions=[])
    prior=dict(questions=qs,cases=[],evidence=dict(embedded_prd_audit=dict(unsupported_cases={})))
    prompts=[]
    def fake(engine,blocks,system_prompt):
        prompts.append(json.loads(blocks[-1]['text']))
        return dict(checks=[check(rows[len(prompts)-1]['id'])],questions=[]),{},'ok'
    monkeypatch.setattr(model,'_call',fake)
    token=model._RUN_BUDGET.set(dict(targeted=True,continuation=True,used=0,limit=4,confirmations=[]))
    try:
        retry.design_checks('local',[dict(type='text',text=json.dumps(doc))],rows,prior,[],{})
    finally:
        model._RUN_BUDGET.reset(token)
    assert prompts[0]['previous_questions']==[qs[0],qs[6],qs[7]]
    assert prompts[1]['previous_questions']==[qs[7]]
    assert '_quoted_questions' not in prompts[0] and prior['questions']==qs


def _separate_policy_example():
    def line(name,n,*fields):
        return f'【PRD 文档表格 · {name} 第 {n} 行】'+' ｜ '.join(fields)
    return dict(operator_decisions=[], clauses=[
        dict(id='P1', text='同一一级分类纵向合并，保留正文。'),
        dict(id='P2', text=line('页面联动',1,'模块','要求')+'\n'+
             line('页面联动',2,'解决方案','未配置时不展示入口')),
        dict(id='P3', text=line('记录',1,'一级分类','二级分类','触发条件','处理建议')+'\n'+
             line('记录',2,'网络','连接超时','timeout','更换网络')),
        dict(id='P4', text=line('记录',3,'','连接中断','disconnect','重试'))])


def test_scope_plan_is_per_check_and_preserves_mixed_policy_evidence():
    from task_server.services import requirement_focused_retry as f
    doc=_separate_policy_example()
    refs={'P2','P3','P4'}
    brief=f.decision_context(doc,refs)
    assert 'display_clauses' in brief and brief['aligned_rows']
    cases=[dict(id='C1',source_refs=['P3','P4']),dict(id='C2',source_refs=['P2','P4']),
           dict(id='C3',source_refs=[]),dict(id='C4',source_refs=['P4','V1'])]
    rows=[dict(rule('P3-1'),id='R0002'),rule('P2-1'),rule('P4-1')]
    snapshot=deepcopy((brief,cases,rows))
    plan=f.mapping_checks(brief,rows,cases)
    assert plan['mapping_rule_ids']==['R0002','P4-1']
    assert plan['policy_source_ids']==['P2']
    assert plan['policy_candidate_rule_ids']==['P2-1']
    assert plan['mapping_case_ids']==['C1']
    assert plan['policy_case_ids']==['C2']
    assert (brief,cases,rows)==snapshot


def test_mapping_plan_is_not_inferred_without_verified_separate_table():
    from task_server.services import requirement_focused_retry as f
    doc=_separate_policy_example()
    for idx in (0,1,2):
        variant=deepcopy(doc)
        variant['clauses'].pop(idx)
        assert not f.mapping_checks(f.decision_context(variant,{'P4'}),[rule('P4-1')])
    doc['clauses'][2]['text']+='\n'+doc['clauses'].pop(1)['text']
    assert not f.mapping_checks(f.decision_context(doc,{'P3'}),[rule('P3-1')])


def test_mapping_plan_rebuilt_for_partial_group_and_page_policy_not_citable(monkeypatch):
    from task_server.services import requirement_focused_retry as f
    doc=_separate_policy_example()
    brief=f.decision_context(doc,{'P2','P3','P4'})
    calls=[]
    def fake(engine,blocks,system_prompt):
        body=json.loads(blocks[-1]['text'])
        assert 'mapping_checks' in system_prompt
        calls.append(body)
        keys=['P2-1','P3-1'] if len(calls)==1 else ['P4-1']
        return dict(checks=[check(k) for k in keys],questions=[]),{},str(len(calls))
    monkeypatch.setattr(model,'_call',fake)
    token=model._RUN_BUDGET.set(dict(targeted=True,continuation=True,used=0,limit=3))
    try:
        missing=[]
        draft,_,_=retry._make_group('local',[],brief,list(map(rule,['P2-1','P3-1','P4-1'])),
                                    set(),[],incomplete=missing)
    finally:
        model._RUN_BUDGET.reset(token)
    assert not missing and len(draft['cases'])==3
    assert calls[0]['mapping_checks']['policy_candidate_rule_ids']==['P2-1']
    assert calls[1]['mapping_checks']['policy_candidate_rule_ids']==[]
    assert calls[1]['mapping_checks']['mapping_rule_ids']==['P4-1']
    assert calls[1]['allowed_rule_ids']==['P4-1']


def test_mapping_checks_match_complete_body_mirror_not_first_mixed_paragraph():
    from task_server.services import requirement_focused_retry as f
    doc=_separate_policy_example()
    doc['clauses'][0]['text']+='\n背景和联动要求\n一级分类\n二级分类\n触发条件\n处理建议\n网络\n连接超时'
    doc['clauses'].insert(1,dict(id='P8',text='timeout\n更换网络\n连接中断\ndisconnect\n重试'))
    context=f.decision_context(doc,{'P8','P1'})
    assert f.mapping_checks(context,[rule('P1-2'),rule('P8-1')])['mapping_rule_ids']==['P8-1']
    doc['clauses'][1]['text']+='\n也可点击'
    assert not f.mapping_checks(f.decision_context(doc,{'P8'}),[rule('P8-1')])


def test_mapping_reviewer_uses_batch_aliases_and_does_not_award_coverage(monkeypatch):
    doc=_separate_policy_example()
    rows=[rule(f'P4-{n}') for n in range(1,82)]
    def fake(engine, content, system_prompt):
        body=json.loads(content[-1]['text'])
        policy=body['mapping_checks']
        assert policy['mapping_rule_ids']==list(body['review_template']['coverage'])
        assert all(k.startswith('R') for k in policy['mapping_rule_ids'])
        assert policy['mapping_case_ids']==['C1']
        assert policy['policy_source_ids']==['P2'] and not policy['policy_candidate_rule_ids']
        assert 'mapping_checks' in system_prompt
        return dict(coverage=dict.fromkeys(policy['mapping_rule_ids'],[]),unsupported={}),{},'req'
    token=model._RUN_BUDGET.set(dict(targeted=True,continuation=True,limit=12,used=0))
    monkeypatch.setattr(model,'_call',fake)
    try:
        links,_,_=model._review_rule_groups('offline',[dict(type='text',text=json.dumps(doc))],'',
                   rows,[dict(id='C1',source_refs=['P4'])],[],recovery=[],verified_mobile=True)
        assert links=={r['id']:[] for r in rows}
    finally:
        model._RUN_BUDGET.reset(token)
