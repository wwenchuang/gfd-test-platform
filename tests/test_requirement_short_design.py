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
    return dict(objections=[],checks=[dict(goal=f'G{i}',case='' if i==2 and not filled else ('R1_' if i==2 else '')+c['id'],
                  quote='' if i==2 and not filled else c['expected'],gap='缺布局' if i==2 and not filled else '')
                  for i,c in enumerate(draft([1,2,3])['cases'],1)])


def run(monkeypatch,tmp_path,replies,limit=50):
    def model(name,content,*,system_prompt):
        assert '历史经验仅迁移验证方法' in system_prompt
        assert json.loads(content[0]['text'])['clauses']==source()['clauses']
        return replies.pop(0), {}, 'sample'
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
    assert result['checks']['review_required'] and 'R1_C2' in [c['id'] for c in result['cases']]


def test_no_regression(monkeypatch,tmp_path):
    rejected=audit(True)
    rejected['checks'][0].update(case='',quote='',gap='不充分')
    result=run(monkeypatch,tmp_path,[draft([2]), rejected])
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
    reply['checks'][2].update(wrong)
    checked=design._review(reply,goals,value,s)
    assert checked['covered']==2 and checked['checks'][2]['gap']
