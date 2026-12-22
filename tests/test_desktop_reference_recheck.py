"""No real model, external system or product network."""
import copy
import json
from unittest.mock import patch

import pytest
from task_server.services import requirement_design_model as m

def fixture():
    group=[dict(id='P1-1',source='P1',domain='app',text='打开作品'),dict(id='P1-2',source='P1',domain='app',text='展示名称')]
    def check(ids):
        return dict(rule_ids=ids,title='打开作品',steps=['打开作品并核实名称'],expected='名称与源文件一致',
                    precondition='PC 客户端与已知作品',evidence='截图',confirmed_refs=['P2'])
    reply=dict(checks=[check(['P1-2']),check(['P1-1','other-batch']),check(['P1-1'])],questions=['保留问题'])
    reply['checks'][2]['confirmed_refs']=['foreign']
    reply['checks'][1]['api_scenarios']=[{'source_ref':'P1'}]
    brief=dict(acceptance_inventory=group,confirmed_criteria=[dict(id='P2',text='已有确认')])
    fixed={'item2':{'rule_ids':['P1-1','P1-2']},'item3':{'confirmed_refs':['P2']}}
    return reply,brief,fixed

def test_reference_recheck_must_not_change_assertions_or_api_or_valid_neighbors():
    draft,brief,fixed=fixture()
    original=copy.deepcopy(draft)
    repairs=[]
    with patch.object(m,'_call',return_value=({'links':fixed},{},'ref-check')) as call:
        m._recheck_desktop_refs('offline',draft,brief,[],repairs)
    body=json.loads(call.call_args.args[1][-1]['text'])
    assert set(body['items'])=={'item2','item3'}
    assert 'other-batch' not in str(body) and 'foreign' not in str(body)
    original['checks'][1]['rule_ids']=['P1-1','P1-2']
    original['checks'][2]['confirmed_refs']=['P2']
    assert draft==original
    assert repairs[0]['request_id']=='ref-check' and repairs[0]['fixed']==2
    with patch.object(m,'_call',side_effect=AssertionError):
        m._recheck_desktop_refs('offline',draft,brief,[],repairs)

@pytest.mark.parametrize('error',['unknown','empty','duplicate','wrong_scope','drop_neighbor','unexpected_field','missing_key','timeout','invalid_confirmation'])
def test_failed_reattribution_cannot_approve_or_shorten_scope(error):
    draft,brief,fixed=fixture()
    original=copy.deepcopy(draft)
    if error=='unknown':fixed['item2']['rule_ids']=['P1-1','P1-3']
    if error=='empty':fixed['item2']['rule_ids']=[]
    if error=='duplicate':fixed['item2']['rule_ids']=['P1-1','P1-1']
    if error=='wrong_scope':fixed['item2']['rule_ids']=['P2']
    if error=='drop_neighbor':fixed['item2']['rule_ids']=['P1-2']
    if error=='unexpected_field':fixed['item2']['expected']='wrong'
    if error=='missing_key':del fixed['item3']
    if error=='invalid_confirmation':fixed['item3']['confirmed_refs']=[]
    with patch.object(m,'_call',return_value=({'links':fixed},{},'abc'),
                      side_effect=ValueError('model_timeout') if error=='timeout' else None) as call:
        m._recheck_desktop_refs('offline',draft,brief,[],[])
    assert call.call_count==1
    gaps=[]
    clean=m._manual_supplement(draft,brief['acceptance_inventory'],format_gaps=gaps,confirmations=['P2'])
    assert gaps and len(clean['cases'])<3
    assert original['checks'][0]==draft['checks'][0]
    for i in (1,2):
        assert original['checks'][i]['expected']==draft['checks'][i]['expected']
    if error!='invalid_confirmation':
        assert draft['checks'][1]==original['checks'][1]

def test_only_reference_errors_can_go_to_content_repair():
    assert m._repairable_desktop_citations([('invalid_manual_rule_ids_13',''),('invalid_manual_confirmed_refs_7','')])
    for k in ['invalid_refs','invalid_manual_steps_2','invalid_api_scenario','invalid_manual_title_2','invalid_manual_rule_ids_1_2_type']:
        assert not m._repairable_desktop_citations([('invalid_manual_rule_ids_2',''),(k,'')])

@pytest.mark.parametrize('missing_shape,recheck_ok',[(False,True),(False,False),(True,False)])
def test_automatic_design_one_format_retry_per_group(missing_shape,recheck_ok):
    meta=dict(title='模型',version='1',app='test',design_target='desktop_client',
              clauses=[{'id':'P1','text':'展示对应的名称'}])
    rules=[dict(source='P1',id='P1-'+str(i),text=str(i),domain='app') for i in range(1,82)]
    calls=[]
    def request(_,content,system_prompt):
        body=json.loads(content[-1]['text'])
        ids=[r['id'] for r in body['acceptance_inventory']]
        assert ids==body['allowed_rule_ids']
        calls.append(body)
        if len(calls)==1 and missing_shape:
            return {},{},'bad-shape'
        if 'items' in body:
            assert not missing_shape
            return {'links':{'item1':{'rule_ids':ids if recheck_ok else ['outside']}}},{},'recheck'
        row=fixture()[0]['checks'][0]
        row.update(rule_ids=['outside'] if ids[0]=='P1-1' else ids,confirmed_refs=[])
        return dict(checks=[row],questions=[]),{},'req'
    errors,repairs=[],[]
    with patch.object(m,'_call',side_effect=request):
        draft=m._generate_embedded_prd('model',[dict(type='text',text=json.dumps(meta))],
                 'schema',rules,repairs=repairs,verify_sources=True,format_gaps=errors,api_review={})[0]
    assert len(calls)==6
    assert len(draft['cases'])==(5 if recheck_ok else 4)
    assert bool(errors)!=recheck_ok
    assert not missing_shape or not any('items' in b for b in calls)
    if recheck_ok:
        assert repairs[0]['accepted'] and draft['cases'][0]['_candidate_rules']==[r['id'] for r in rules[:18]]

def test_unresolved_citation_never_releases_even_after_supplement(tmp_path):
    from task_server.services import requirement_coverage as coverage
    source=dict(source_type='excerpt',app='test',version='v1',title='桌面端测试',
                requirement_ref=dict(source='feishu-project:p',requirement_id='1',app_id='test',revision='v1'),
                design_target='desktop_client',clauses=[dict(id='P1',text='关闭窗口')],prototypes=[])
    rules=[dict(source='P1',id='P1-1',text='关闭窗口',kind='text',domain='app')]
    def generated(*args,**kwargs):
        kwargs['format_gaps'].append(('invalid_manual_rule_ids_2','第二条引用错误'))
        kwargs['api_review'].update(reads=set(),targets={},unbound=set(),claims={})
        row=fixture()[0]['checks'][0]
        row.update(rule_ids=['P1-1'],confirmed_refs=[])
        return m._manual_supplement(dict(checks=[row],questions=[]),rules),{},'initial'
    primary=dict(completed=True,missing_rule_count=0,uncovered_rule_ids=['P1-1'],unsupported_cases={})
    follow=dict(primary,uncovered_rule_ids=[])
    with patch.object(m,'_inventory_embedded_prd',return_value=(rules,[])), \
         patch.object(m,'_generate_embedded_prd',side_effect=generated), \
         patch.object(m,'_audit_embedded_prd',side_effect=[primary,follow]), \
         patch.object(m,'_repair_embedded_prd',side_effect=lambda d,*a,**kw:d) as repair, \
         patch.object(m,'_call',side_effect=AssertionError):
        result=m.generate(source,tmp_path)
    assert repair.call_count==1 and result['checks']['partial']
    assert not result['checks']['draft_complete']
    gaps=coverage.review_gaps(result)
    assert gaps and gaps[0]['code']=='design_incomplete'
    assert coverage.design_sync_coverage(result,dict(design_sync_policy=coverage.DESIGN_SYNC_POLICY),gaps)=={}
