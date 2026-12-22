import json
import pytest
from task_server.services import requirement_mobile_retry as r

def example():
    s=dict(title='表单',requirement_ref={'requirement_id':'123'},material_scope='refreshed',clauses=[dict(id='P1',text='修改后点击保存，列表页面显示新值')],
           prototypes=[dict(id='V1',kind='prd_image')])
    rule=dict(id='P1-1',domain='app',source='P1',text='修改后点击保存，列表页面显示新值')
    cp=dict(input_sha256='b'*64,rules=[rule],source_review=dict(completed=True,added=[],
       pending=[],links={'P1.1':['P1-1']},checked=1),failure='invalid_steps',
       model_calls=dict(used=48,remaining=132,limit=180))
    content=[dict(type='text',text=json.dumps(s)),dict(type='text',text='{"id":"V1"}'),dict(type='image_url')]
    return s,cp,content,dict(P1=dict(kind='clause'),V1=dict(kind='prototype'))

@pytest.mark.parametrize('reference',[True,False])
def test_checked_partial_images_never_exempted_by_omission(monkeypatch,reference):
    s,cp,body,manifest=example()
    seen=[]
    def call(engine,blocks,system_prompt):
        assert json.loads(blocks[0]['text'])['clauses']==[]
        seen.append(json.loads(blocks[1]['text'])['id'])
        row=dict(kind='reference',rules=[],reference_note='仅展示背景') if reference else dict(kind='ui',rules=['保存按钮'])
        return dict(sources=[dict(row,id='V1')]),{},'req'
    monkeypatch.setattr(r.model,'_call',call)
    rules,refs=r.resume_inventory('local',s,cp,body,manifest,cp['input_sha256'])
    assert seen==['V1'] and len(refs)==int(reference) and len(rules)==2-int(reference)
    assert len(cp['rules'])==1 and rules[0]==cp['rules'][0]

@pytest.mark.parametrize('bad',['link','missing','result','hash','failure'])
def test_invalid_inventory_never_calls_model(bad,monkeypatch):
    s,cp,body,manifest=example()
    if bad=='link': cp['source_review']['links']['P1.1']=['P2-1']
    elif bad=='missing': cp['rules']=[]
    elif bad=='result': cp['result']={}
    elif bad=='hash': cp['input_sha256']='a'*64
    else: cp['failure']='unknown'
    monkeypatch.setattr(r.model,'_call',lambda *a,**k:pytest.fail())
    with pytest.raises(ValueError):
        r.resume_inventory('local',s,cp,body,manifest,'b'*64)
