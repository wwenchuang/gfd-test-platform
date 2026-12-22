import json
import pytest
from unittest.mock import patch
from task_server.services import requirement_design_model as m

def read(raw, decisions):
    with patch.object(m,'_call',side_effect=[({'links':{'P1.1':v}}, {}, f'req{i}') for i,v in enumerate(decisions)]) as call:
        out, review = m._reconcile_prd_sources('offline',[dict(id='P1',text=raw+'\n另一行无关功能')],
             [dict(source='P1',id='P1-1',text='另一行无关功能')],recheck=True,desktop=True)
    return out,review,[json.loads(c.args[1][0]['text']) for c in call.call_args_list]

@pytest.mark.parametrize('text',['一、目的','三、产品方案','2.2. 核心页面：','2.7 产品目标','二、需求详情'])
def test_numbered_title_requires_explicit_decision(text):
    _,pending,_=read(text,['uncertain']*2)
    assert not pending['completed'] and pending['pending']==['P1.1']
    _,review,_=read(text,['context']*2)
    assert review['completed'] and review['links']['P1.1']=='context'

@pytest.mark.parametrize('text',['1.2.3 登录后返回首页','一、仅本人可见','二、产品方案需首次登录',
    '1. 目的：禁止发布','展示字段：金额','一、需求范围外','1.2.3. 新语言切换','是否可以查看','3.2. 帐号绑定'])
def test_impossible_to_classify_business_text_as_heading(text):
    _,r,_=read(text,['context']*2)
    assert not r['completed'] and r.get('issues',{}).get('P1.1')=='invalid_decision'

def test_no_default_vote_or_guess_on_incomplete_source():
    raw='提交成功后返回工作区'
    out,r,calls=read(raw,['uncertain','app'])
    assert all(x['reply_template']=={'links':{'P1.1':None}} for x in calls)
    assert calls[1]['recheck_reasons']=={'P1.1':'uncertain'}
    assert out[-1]['text']==raw and r['added']==['P1-2']
    out,r,_=read(raw,[None,None])
    assert not r['completed'] and not r['added'] and len(out)==1
