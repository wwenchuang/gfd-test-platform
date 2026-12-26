import json
import pytest
from task_server.services import short_design as design, short_design_context as context
from task_server.services import requirement_design_model as engine


def source(text='展示开关+页面布局'):
    return dict(title=text, app='com.kfb.model', version='1', clauses=[dict(id='P1', text=context.TITLE+text)],
                prototypes=[], material_scope='description_only',
                requirement_ref=dict(source='feishu-project:abc', app_id='com.kfb.model', requirement_id='42'))


def draft(numbers,kind='manual'):
    points, cases = [], []
    for i in numbers:
        expected = ['','开关状态与预置值一致','页面布局与样本一致','切换后两处结果与样本一致'][i]
        points.append(dict(id=f'T{i}',title=f'目标{i}',expected=expected,refs=['P1']))
        cases.append(dict(id=f'C{i}',title=f'检查操作{i}',precondition='准备样本',steps=[f'核对样本{i}'],
                          expected=expected,point_ids=[f'T{i}'],
                          plan=dict(kind=kind, platforms=['unknown'], evidence='拍照对照', prerequisites=[])))
    return dict(points=points,cases=cases,questions=[])


def audit(filled=False):
    return dict(objections=[],checks=[dict(goal=f'G{i}',case='' if i==2 and not filled else ['C1','R1_C1','C2'][i-1],
                  quote='' if i==2 and not filled else c['expected'],gap='缺布局' if i==2 and not filled else '')
                  for i,c in enumerate(draft([1,2,3])['cases'],1)])


def run(monkeypatch,tmp_path,replies,limit=50):
    def model(name,content,*,system_prompt):
        assert '历史经验仅迁移验证方法' in system_prompt
        assert json.loads(content[0]['text'])['clauses']==source()['clauses']
        response=replies.pop(0)
        if 'cases' in response:
            response={'questions':[],'items':[dict(c,goal='G'+c['id'][1:]) for c in response['cases']]}
        return response, {}, 'sample'
    monkeypatch.setattr(engine,'_call',model)
    monkeypatch.setattr(engine,'dashscope_text_model',lambda:'test')
    replies[:0]=[dict(extra=[],objects=['开关','布局'],questions=[]), draft([1,3]), audit()]
    return engine.generate(source(),tmp_path,max_model_calls=limit)


def test_recheck(monkeypatch,tmp_path):
    result=run(monkeypatch,tmp_path,[draft([2]),audit(True)])
    review=result['evidence']['scenario_review']
    assert [a['covered'] for a in review['rounds']]==[2,3]
    assert review['complete'] and len(review['initial']['cases'])==2
    assert result['evidence']['model_calls']==dict(used=5,limit=12,remaining=7)
    assert result['checks']['review_required'] and 'R1_C1' in [c['id'] for c in result['cases']]


def test_no_regression(monkeypatch,tmp_path):
    rejected=audit(True)
    rejected['checks'][0].update(case='',quote='',gap='不充分')
    result=run(monkeypatch,tmp_path,[draft([2]), rejected, draft([2]), rejected])
    assert len(result['cases'])==2 and result['checks']['partial']
    assert not result['evidence']['repairs'][0]['accepted']


def test_stop_before_next_call(monkeypatch,tmp_path):
    result=run(monkeypatch,tmp_path,[],3)
    assert result['evidence']['model_calls']['used']==3
    assert result['checks']['partial'] and len(result['cases'])==2


def test_source_scope_and_fallback(monkeypatch):
    s=source('EP7耗材适配+rfid适配')
    assert not context.applies(dict(s,material_scope='refreshed'))
    assert not context.applies(dict(s,app='other'))
    assert not context.applies(dict(s,prototypes=[{}]))
    assert not context._matches(s['title'],'EPONE耗材适配')
    monkeypatch.setattr(context,'authorized',lambda *_:False)
    assert context.enrich(s,'u','n') is s
    monkeypatch.setattr(context,'authorized',lambda *_:True)
    for name in ('_baselines','_history','_catalog'):
        monkeypatch.setattr(context,name,lambda *_: (_ for _ in ()).throw(PermissionError()))
    enriched=context.enrich(s,'u','n')
    assert enriched['_short_context']['catalog']==dict(status='restricted',items=[])
    assert len(enriched['_short_context']['hints'])==2
    assert design.inventory(enriched)==design.inventory(s)
    assert [g['kind'] for g in design.inventory(s)].count('api')==2


def test_api_is_only_a_candidate():
    s=source()
    m={'P1':{'kind':'clause'}}
    result=design._draft(draft([1],'api'),s,m,[])
    assert result['cases'][0]['api_scenarios'][0]['source_ref']=='P1'
    invalid=draft([1],'api')
    invalid['cases'][0]['expected']='HTTP 200'
    with pytest.raises(ValueError):
        design._draft(invalid,s,m,[])


@pytest.mark.parametrize('wrong',[dict(case='missing'),dict(quote='无依据'),dict(case='C1',quote='开关状态与预置值一致')])
def test_invalid_evidence_only_affects_one_goal(wrong):
    s=source()
    goals=[dict(g, id=f'G{i}') for i,g in enumerate(design.inventory(s),1)]
    value=draft([1,2,3])
    for c in value['cases']:
        c['source_refs']=['P1']
    reply=audit(True)
    reply['checks'][1].update(case='C2')
    reply['checks'][2].update(case='C3')
    reply['checks'][2].update(wrong)
    checked=design._review(reply,goals,value,s)
    assert checked['covered']==2 and checked['checks'][2]['gap']


def test_bad_api_row_and_unknown_platform_do_not_discard_batch():
    s=source()
    goals=[dict(id='G1',source='P1',kind='api',goal='只读对照'),
           dict(id='G2',source='P1',kind='risk',goal='核对旧记录')]
    bad,good=draft([1,2])['cases']
    bad.update(goal='G1',expected='HTTP 200')
    good.update(goal='G2',plan=dict(kind='manual',platforms=['EP7']))
    issues=[]
    result=design._compose(dict(items=[bad,good],questions=[]),goals,s,{'P1':{'kind':'clause'}},[],'',issues)
    assert [i['goal'] for i in issues]==['G1']
    assert result['cases'][0]['plan']['platforms']==['unknown']
    assert len(result['cases'])==1 and len(result['points'])==1


def test_authorized_catalog_never_supplies_product_facts(monkeypatch,tmp_path):
    s=source('EP7耗材适配+rfid适配')
    s['_short_context']=dict(hints=[dict(title='不要移植',kind='历史验证方法',method='采用独立样本')],
        catalog=dict(status='checked',items=[dict(title='自动调整颜色')]))
    used=[]
    def model(name,content,*,system_prompt):
        payload=json.loads(content[0]['text'])
        assert '自动调整颜色' not in str(payload) and '不要移植' not in str(payload)
        assert payload['methods']==['采用独立样本']
        if 'core' in payload:
            return dict(extra=[],objects=['A'],questions=[]),{},'plan'
        if 'cases' not in payload:
            batch=payload['goals']
            used.extend(g['id'] for g in batch)
            return dict(items=[dict(goal=g['id'],title='核对'+g['id'],precondition='准备独立样本',
                        steps=['读取样本'+g['id']]+(['切回原样本'] if '切回' in g['goal'] else []),expected=g['id']+'与实际样本一致') for g in batch],questions=[]),{},'draft'
        cases=payload['cases']
        return dict(checks=[dict(goal=g['id'],case=c['id'],quote=c['expected'],gap='')
                     for g,c in zip(payload['goals'],cases)],objections=[]),{},'review'
    monkeypatch.setattr(engine,'_call',model)
    result=engine.generate(s,tmp_path)
    a=result['evidence']['scenario_review']
    assert a['complete'] and len(used)==len(set(used))==len(design.inventory(s))>8
    assert sum(bool(c.get('api_scenarios')) for c in result['cases'])==2
    assert len({c['id'] for c in result['cases']})==len(used)


@pytest.mark.parametrize('step,expected,warning',[
    ('尝试进行后续操作（如开始打印或使用）','记录绑定状态','限只读'),
    ('分别核对视觉识别结果与读卡结果','两处一致','实现方式'),
    ('重新接入','3秒内恢复','时限依据'),
    ('检查是否显示历史剩余量','没有沿用错误的历史数据',''),
    ('不要开始打印','状态与样本一致',''),
])
def test_readback_does_not_edit_the_original(step,expected,warning):
    from copy import deepcopy
    result=draft([1])
    result['cases'][0].update(steps=[step],expected=expected)
    before=deepcopy(result)
    notes=design.safety_notes(source(),result)
    assert result==before
    assert (warning in notes['C1']) if warning else not notes
    if '秒' in expected:
        assert not design.safety_notes(source('要求3秒内恢复'), result)
