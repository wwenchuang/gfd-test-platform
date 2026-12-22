from task_server.services import requirement_design_model as m
import json
from unittest.mock import patch
import pytest

def setup(fn=None,desk=True):
    rules=[dict(id=f'P1-{i}',source='P1',text='状态'+str(i),domain='app') for i in range(1,82)]
    criteria=[dict(id='P2',text='【补充确认】从来源端同步')]
    meta=dict(app='foo',title='读取状态',version='1',clauses=[dict(id='P1',text='展示状态')]+criteria,
              confirmed_criteria=criteria)
    if desk:
        meta.update(design_target='desktop_client')
    calls=[]
    def call(model,blocks,system_prompt):
        group=json.loads(blocks[-1]['text'])['acceptance_inventory']
        calls.append((group,system_prompt))
        item=dict(rule_ids=[r['id'] for r in group],title='状态核对'+group[0]['id'],precondition='PC 桌面客户端',
                  steps=['核查状态'],expected='已同步',evidence='窗口截图',confirmed_refs=['P2'])
        d=dict(checks=[item],questions=[])
        if fn:fn(d,len(calls))
        return d,{},'abc'
    def run(gaps):
        with patch.object(m,'_call',side_effect=call):
            return m._generate_embedded_prd('model',[dict(type='text',text=json.dumps(meta))],
                        'general design prompt',rules,verify_sources=True,format_gaps=gaps,api_review={})[0]
    return run,calls

def test_pc_local_points():
    run,calls=setup()
    gaps=[]
    draft=run(gaps)
    assert len(calls)==5 and not gaps
    assert all('rule_ids' in s and 'confirmed_refs' in s for _,s in calls)
    assert all(p['refs']==['P1','P2'] for p in draft['points'])
    assert len(set(p['id'] for p in draft['points']))==5
    assert all(c['point_ids']==[p['id']] for c,p in zip(draft['cases'],draft['points']))
    assert m._validated_draft(draft,{'P1':{},'P2':{}})['checks']['draft_complete']

@pytest.mark.parametrize('field,value', [('rule_ids',['P1-55']),('rule_ids',['P2']),
                        ('confirmed_refs',['P8']),('confirmed_refs','P2'),('scripts',{'android':'run'})])
def test_foreign_key_or_mobile_script_never_approved(field,value):
    run,calls=setup(lambda d,n: d['checks'][0].update({field:value}) if n==1 else None)
    gaps=[]
    d=run(gaps)
    assert gaps and len(d['cases'])==4

def test_supplement_not_inferred():
    run,_=setup(lambda d,n:d['checks'][0].pop('confirmed_refs'))
    assert all(p['refs']==['P1'] for p in run([])['points'])

def test_ambiguous_shape():
    run,_=setup(lambda d,n:d.update(points=[],cases=[]))
    with pytest.raises(ValueError,match='ambiguous'):
        run([])

def test_mobile_app_schema_remains_separate():
    run,calls=setup(desk=False)
    with pytest.raises(ValueError,match='invalid_points'):
        run([])
    assert 'general design prompt' in calls[0][1]

def test_business_prompts_present_for_every_desktop_batch():
    run,calls=setup()
    run([])
    assert all('general design prompt' in s for _,s in calls)

def test_no_other_batches_in_automatic_index():
    run,calls=setup(lambda d,n:d['checks'][0].update(rule_ids=['P1-1']) if n==3 else None)
    gaps=[]
    d=run(gaps)
    assert gaps
    assert d['cases'][0]['_candidate_rules']==[r['id'] for r in calls[0][0]]
    assert d['cases'][1]['id']=='Batch2C1'
    assert d['cases'][1]['_candidate_rules']==[r['id'] for r in calls[1][0]]
    assert all(c['id']!='Batch3C1' for c in d['cases'])
    compiled=m._validated_draft(d,{'P1':{},'P2':{}})
    assert all('_candidate_rules' not in c and '复核索引' not in c['plan']['evidence'] for c in compiled['cases'])

@pytest.mark.parametrize('valid,wrong_source,expected_calls',[(True,False,2),(False,False,2),(True,True,1)])
def test_automatic_index_is_only_a_candidate(valid,wrong_source,expected_calls):
    d=[dict(type='text',text=json.dumps(dict(design_target='desktop_client')))]
    rules=[dict(id='P1-1',source='P1',text='模型应保存成功')]
    case=dict(id='C1',source_refs=['P2' if wrong_source else 'P1'],steps=['确认保存文件'],expected='可以读取文件',
              plan=dict(kind='manual',platforms=['unknown'],evidence='导出截图'))
    primary=dict(coverage={'P1-1':[]},unsupported={})
    proof=dict(case='C1',step='确认保存文件',expected='可以读取文件' if valid else '伪造了预期')
    reader=dict(links={'P1-1':[proof]},unsupported={})
    result=dict(coverage=dict(requirements=[]),cases=[case],checks={})
    with patch.object(m,'_call',side_effect=[(primary,{},'main'),(reader,{},'reader')]) as calls:
        receipt=m._audit_embedded_prd(result,rules,'offline',d,candidate_rules={'C1':['P1-1']})
    assert calls.call_count==expected_calls,receipt
    assert receipt['uncovered_rule_ids']==([] if valid and not wrong_source else ['P1-1']),receipt
    assert '_candidate_rules' not in str(calls.call_args_list[0])
    assert '复核索引' not in case['plan']['evidence']
