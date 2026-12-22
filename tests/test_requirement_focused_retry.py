import pytest
from copy import deepcopy
from task_server.services import requirement_design_model as model, requirement_mobile_retry as retry
from task_server.services import requirement_focused_retry as f

def test_structured_questions_and_objections_keep_the_entire_claim():
    q=dict(source_ref='P4',question='此要求是否针对所有版本？',reason='范围未明确')
    assert f.prose(q)==model._json(q)
    assert f.prose('原句')=='原句'
    for val in [False, 23, [], {}, {'pass':True}, {'reason':' '}, None]:
        with pytest.raises(ValueError):
            f.prose(val)

def test_reopen_scope_only_and_require_fresh_evidence():
    units={'P1.1':'目标范围仅涉及设备启动页面','P1.2':'设备启动后应提示用户设置默认密码','P1.3':'重启以后不能默认自动登录'}
    rules=[dict(id='P1-1',source='P1',text=units['P1.1'])]
    review=dict(links={k:['P1-1'] for k in units},pending=[],completed=True,added=[])
    before=deepcopy(review)
    v=f.reopen(units,rules,review)
    assert v['pending']==['P1.2','P1.3'] and v['links']=={'P1.1':['P1-1']} and not v['completed']
    assert review==before and v['reopened']=={k:['P1-1'] for k in v['pending']}

def test_focus_never_silently_raises_budget(monkeypatch):
    cp=dict(targeted=True,confirmations=['版本说明按已确认口径'],previous_limit=50,
            result=dict(evidence=dict(model_calls=dict(limit=50,used=37,remaining=13))))
    monkeypatch.setattr(model,'_generate_design',lambda *a,**k: {'evidence':{}})
    with pytest.raises(ValueError): retry.continue_design({},None,cp,max_model_calls=60)
    cp['approved_limit']=60
    assert retry.continue_design({},None,cp,max_model_calls=60)['evidence']['model_calls']==dict(used=37,remaining=23,limit=60)
    with pytest.raises(ValueError): retry.continue_design({},None,dict(cp,confirmations=['']),max_model_calls=60)
    with pytest.raises(ValueError): retry.continue_design({},None,dict(cp,previous_limit=49),max_model_calls=60)

def test_missing_behavior_never_uses_a_scope_as_evidence(monkeypatch):
    from task_server.services.requirement_source_retry import retry_source_review
    source=dict(title='限位配置',clauses=[dict(id='P1',text='目标范围仅涉及设备启动页面。设备启动后应提示用户设置默认密码。重启以后不能默认自动登录')],prototypes=[])
    rules=[dict(id='P1-1',kind='text',domain='app',source='P1',text='目标范围仅涉及设备启动页面')]
    audit=dict(links={f'P1.{i}':['P1-1'] for i in range(1,4)},added=[],completed=True,pending=[],checked=3)
    token=model._RUN_BUDGET.set(dict(targeted=True,continuation=True,used=0,limit=10,confirmations=[]))
    try:
        for vote,complete in ((['P1-1'],False),('app',True)):
            monkeypatch.setattr(model,'_call',lambda *a,**k:({'links':{'P1.2':vote,'P1.3':vote}},{},'r'))
            out,review=retry_source_review('engine',source,rules,audit,max_calls=2)
            assert review['completed']==complete and len(out)==(3 if complete else 1)
            assert (not complete or review['links']['P1.2']==['P1-2'])
            assert audit['completed'] and audit['links']['P1.2']==['P1-1']
    finally:
        model._RUN_BUDGET.reset(token)


def _table_document(separator=' ｜ '):
    def row(title,n,*values):
        return f'【PRD 文档表格 · {title} 第 {n} 行】'+separator.join(values)
    details='状态表--------固件版本大于等于1.4时'
    mapping='新旧状态映射'
    return dict(clauses=[
        dict(id='P1',text=row('资料',1,'类型','用途')+'\n'+row('资料',2,'标题','说明')+'\n'
             +row(details,1,'分类','状态','颜色','显示方式','页面')),
        dict(id='P2',text=row(details,2,'交互状态','聆听中','紫色','慢闪 呼吸（与原来一致）','')+'\n'
             +row(details,3,'运行状态','执行中','青色','','')+'\n'
             +row(mapping,1,'原分类','原交互状态','新类型','显示规则')),
        dict(id='P3',text=row(mapping,2,'语音交互','聆听中','语音','紫色')+'\n'
             +row(mapping,3,'机器运行','运行中','打印状态','青色'))])


@pytest.mark.parametrize('separator',[' ｜ ',' | '])
def test_cross_table_lookup_is_an_exact_read_only_locator_not_a_citation(separator):
    doc=_table_document(separator)
    before=deepcopy(doc)
    data=f.table_context(doc,['P3'])
    evidence=data['table_evidence']
    assert f.decision_context(doc,['P3'])==data
    assert set(data)=={'table_evidence'} and len(evidence['tables'])==2
    first,second=evidence['tables']
    assert first['header_source']=='P1' and first['header_line']==3
    assert second['header_source']=='P2' and second['header_line']==3
    assert first['table'].endswith('固件版本大于等于1.4时')
    assert first['columns']==['分类','状态','颜色','显示方式','页面']
    assert first['rows']==[dict(row=2,source='P2',line=1,in_batch=False,
                                cells=['交互状态','聆听中','紫色','慢闪 呼吸（与原来一致）',''])]
    assert [r['cells'] for r in second['rows']]==[['语音交互','聆听中','语音','紫色'],['机器运行','运行中','打印状态','青色']]
    assert all(r['in_batch'] for r in second['rows'])
    assert [match['value'] for match in evidence['candidate_matches']]==['聆听中']
    assert doc==before
    data['table_evidence']['tables'][0]['rows'].clear()
    assert doc==before and f.table_context(doc,['P3'])['table_evidence']['tables'][0]['rows']


def test_in_batch_rows_stay_separate_even_when_headers_and_physical_pages_overlap():
    doc=_table_document()
    data=f.table_context(doc,['P2','P3'])['table_evidence']
    assert len(data['tables'])==2
    assert data['tables'][0]['rows'][1]['cells']==['运行状态','执行中','青色','','']
    assert all(r['in_batch'] for t in data['tables'] for r in t['rows'])
    assert [m['value'] for m in data['candidate_matches']]==['聆听中']
    assert f.TABLE_GUIDANCE in f.DESIGN and f.TABLE_GUIDANCE in f.REVIEW


@pytest.mark.parametrize('bad',['row_gap','different_state','partial','same_color','duplicate_key',
                                 'wrong_width','bad_header','empty','plain_text','mixed','foreign'])
def test_table_lookup_never_borrows_an_unverified_effect(bad):
    doc=_table_document()
    head,one,two=doc['clauses']
    if bad=='row_gap':one['text']=one['text'].replace('第 2 行','第 4 行')
    if bad=='different_state':two['text']=two['text'].replace('聆听中','聆听结束')
    if bad=='partial':two['text']=two['text'].replace('聆听中','聆听')
    if bad=='same_color':two['text']=two['text'].replace('原交互状态','类别').replace('聆听中','其他阶段')
    if bad=='duplicate_key':one['text']=one['text'].replace('执行中','聆听中')
    if bad=='wrong_width':one['text']=one['text'].replace('紫色 ｜ 慢闪','紫色 慢闪')
    if bad=='bad_header':head['text']=head['text'].replace('显示方式','颜色')
    if bad=='empty':one['text']=one['text'].replace('聆听中','')
    if bad=='plain_text':one['text']=one['text'].replace(' ｜ ',' ')
    if bad=='mixed':one['text']=one['text'].replace('紫色 ｜ 慢闪','紫色 | 慢闪')
    if bad=='foreign':one['id']='P55'
    data=f.table_context(doc,['P3']).get('table_evidence',{})
    assert not data.get('candidate_matches') and '慢闪' not in str(data)


def test_scope_without_a_citable_table_cannot_inherit_unrelated_rows_or_new_refs():
    doc=_table_document()
    assert f.table_context(doc,['V3'])=={}
    assert f.table_context(doc,[])=={}
    assert f.table_context({'clauses':[dict(id='P3',text='状态 颜色\n聆听 紫色')]},['P3'])=={}
    doc['operator_decisions']=['按当前版本核实。']
    data=f.decision_context(doc,['P3'])
    assert data['operator_decisions']==doc['operator_decisions']
    assert data['related_original_text']==[r['text'] for r in doc['clauses'][:2]]
    assert data['table_evidence']==f.table_context(doc,['P3'])['table_evidence']


@pytest.mark.parametrize('heading',['文档表格 · ','文档表格　','内嵌电子表格 · '])
def test_state_only_row_has_no_effect_and_empty_leading_group_stays_empty(heading):
    def row(table,no,cells):
        return f'【PRD {heading}{table} 第 {no} 行】{cells}'
    first='状态详情--------固件版本大于等于1.0.0.x时展示新标识'
    other='设备状态映射'
    source=dict(clauses=[
        dict(id='P5',text=row(first,1,'分类 | 状态 | 颜色 | 灯效 | 页面')),
        dict(id='P6',text=row(first,2,'交互状态 | 聆听中 | 紫色 | 慢闪呼吸（原有） |')),
        dict(id='P7',text='\n'.join([row(other,1,'原分类 | 原灯语状态 | 新版灯语 | 展示规则'),
                                    row(other,2,'设备连接 | 待机 | 机器空闲 | 蓝色'),
                                    row(other,3,' | 初始化中 | 机器运行中 | 蓝色')])),
        dict(id='P8',text=row(other,4,'语音交互 | 聆听中 | 语音 | 紫色'))])
    index=f.table_context(source,['P8'])['table_evidence']
    assert [t['header_source'] for t in index['tables']]==['P5','P7']
    assert index['candidate_matches']==[dict(role='状态',value='聆听中',locations=[
        dict(source='P6',line=1,column=2),dict(source='P8',line=1,column=2)])]
    own=f.table_context(source,'P7')['table_evidence']
    assert own['tables'][0]['rows'][-1]['cells']==['','初始化中','机器运行中','蓝色']
    assert not own['candidate_matches'] and '慢闪' not in str(own)
