"""Desktop is a verified Feishu design scope, not a new execution platform."""
from copy import deepcopy
import json
import pytest
from task_server.services import (
    feishu_development_design as feishu, requirement_design as designs, requirement_design_model as model,
    requirement_design_revision as revision, requirement_coverage as coverage, requirement_scripts as scripts,
    ui_case_draft_service as mobile,
)

CFG=dict(project_key='p',app_id='app',user_id='owner',design_target='desktop_client')
EVENT=dict(source='feishu-project:p',requirement_id='42',revision='rev',app_id='app',title='PC 客户端',
           acceptance_criteria=['筛选后，按颜色分组'])
READ='完成筛选后，服务端返回当前用户模型列表'

def store(tmp_path,monkeypatch,*,cfg=CFG,event=EVENT):
    monkeypatch.setattr(designs,'_root',lambda:tmp_path)
    sid=feishu.store_source(cfg,event,None)
    with designs._db() as db:
        return designs._source(db,'owner',sid)[1]

def proposal(text,kind='manual',platform='unknown',api=False):
    case=dict(id='C1',point_ids=['T1'],title='核对筛选',precondition='PC 桌面客户端有红蓝两组',
              steps=['选择颜色筛选'],expected=text,plan=dict(kind=kind,platforms=[platform],
              evidence='保留筛选前后的窗口截图',prerequisites=[]))
    if api:
        case['api_scenarios']=[dict(title='读取模型列表',source_ref='P1',kind='normal',
                                    steps=['查询当前账号的模型'],expected='仅含当前账号模型',precondition='两账号数据不同')]
    point=dict(id='T1',title='核对分组',expected=text,refs=['P1'])
    return dict(parent='1'*32,parent_digest='2'*64,references=[],
                rules=[dict(id='P1-1',source='P1',text=text,domain='app',kind='text')],
                draft=dict(points=[point],cases=[case],questions=[]),
                source_review=dict(links={'P1.1':['P1-1']},added=[],decisions={}))

def test_only_policy_can_select_desktop_and_binding_changes_input(tmp_path,monkeypatch):
    normal={k:v for k,v in CFG.items()if k!='design_target'}
    desktop=store(tmp_path,monkeypatch)
    regular=store(tmp_path,monkeypatch,cfg=normal)
    assert desktop.get('design_target')=='desktop_client' and 'design_target' not in regular
    assert desktop['id']!=regular['id']
    raw,_,digest=model._input(desktop,tmp_path)
    assert json.loads(raw[0]['text'])['design_target']=='desktop_client'
    assert model._input(regular,tmp_path)[2]!=digest
    for change in [dict(app='other'),dict(version='wrong'),dict(requirement_ref={}),dict(design_target='web')]:
        with pytest.raises(ValueError):
            model._input(dict(desktop,**change),tmp_path)

@pytest.mark.parametrize('cfg,event',[(dict(CFG,project_key='x'),EVENT),(dict(CFG,app_id='x'),EVENT),
     (dict(CFG,design_target='web'),EVENT),(CFG,dict(EVENT,requirement_id='not_a_story')),
     (CFG,dict(EVENT,source='manual'))])
def test_target_is_not_a_client_override(tmp_path,monkeypatch,cfg,event):
    with pytest.raises(ValueError,match='prd_document_out_of_scope'):
        store(tmp_path,monkeypatch,cfg=cfg,event=event)

def test_generation_does_not_consult_mobile_history_and_reviews_source_units(tmp_path,monkeypatch):
    source=store(tmp_path,monkeypatch)
    plan=proposal(EVENT['acceptance_criteria'][0]);calls=[]
    monkeypatch.setattr(mobile,'_top3_examples',lambda *args:pytest.fail('desktop must not use mobile baselines'))
    def reconcile(engine,clauses,rules,*,verify_sources):
        assert verify_sources
        return rules,dict(plan['source_review'],completed=True,checked=1,pending=[])
    monkeypatch.setattr(model,'_reconcile_prd_sources_chunked',reconcile)
    def call(engine,blocks,*,system_prompt):
        assert 'PC 桌面客户端' in system_prompt and scripts.INSTRUCTIONS not in system_prompt
        body=json.loads(blocks[-1]['text']);calls.append(body)
        if 'review_template' in body:
            return dict(coverage={'P1-1':['C1']},unsupported={}),{},'audit'
        if 'acceptance_inventory' in body:
            assert body['design_target']=='desktop_client'
            return deepcopy(plan['draft']),{},'draft'
        return dict(sources=[dict(id='P1',kind='text',rules=[plan['rules'][0]['text']])]),{},'inventory'
    monkeypatch.setattr(model,'_call',call)
    result=model.generate(source,tmp_path)
    assert len(calls)==3 and coverage.audit_complete(result)
    assert not result['checks']['partial'] and 'scripts' not in result['cases'][0]

@pytest.mark.parametrize('kind,platform,api,accepted',[
    ('ui','android',False,False),('ui','ios',False,False),('ui','web',False,False),
    ('manual','web',False,False),('api','unknown',True,False),('api','service',False,False),
    ('api','service',True,True),('manual','unknown',True,True),('manual','unknown',False,False)])
def test_targeted_revision_rechecks_platform_and_business_api(tmp_path,monkeypatch,kind,platform,api,accepted):
    source=store(tmp_path,monkeypatch,event=dict(EVENT,acceptance_criteria=[READ]))
    content,manifest,digest=model._input(source,tmp_path)
    plan=proposal(READ,kind,platform,api)
    monkeypatch.setattr(scripts,'prepare',lambda *args:pytest.fail('never emit phone scripts'))
    def call(engine,blocks,*,system_prompt):
        assert 'PC 桌面客户端' in system_prompt
        if 'review_template' not in json.loads(blocks[-1]['text']):raise ValueError('no second proposal')
        return dict(coverage={'P1-1':['C1']},unsupported={}),{},'audit'
    monkeypatch.setattr(model,'_call',call)
    result=revision.compile_review(source,plan,content,manifest,digest)
    assert not result['cases'][0].get('scripts')
    assert result['checks']['partial']!=accepted
    if not accepted:
        assert any(g['code']=='scope_uncovered' for g in coverage.review_gaps(result))

def test_scope_change_is_not_a_visual_only_edit():
    original=dict(prototypes=[dict(id='V1',sha256='old')])
    current=dict(prototypes=[dict(id='V1',sha256='new')],design_target='desktop_client')
    assert not revision._changed_frames(original,current)


def test_desktop_will_not_reuse_cached_phone_smoke(monkeypatch):
    from task_server.services import ui_execution_store as history
    monkeypatch.setattr(history,'default_db_path',lambda:pytest.fail('must not read phone history'))
    frozen=dict(design_target='desktop_client',requirement_ref={'requirement_id':'42'})
    result=dict(coverage={'requirements':[]},cases=[dict(title='入口冒烟',id='C1')])
    scripts.recover_passed_smoke('owner',frozen,result)
    assert not result['cases'][0].get('scripts')


def test_desktop_manual_case_cannot_hide_phone_navigation(tmp_path,monkeypatch):
    source=store(tmp_path,monkeypatch)
    content,manifest,_=model._input(source,tmp_path)
    plan=proposal(EVENT['acceptance_criteria'][0])
    plan['draft']['cases'][0]['navigation']=['首页','设置']
    result=model._compile_design(plan['draft'],source,manifest,coverage.inventory(source))
    concerns=list(model._effect_review({'C1':result['cases'][0]},plan['rules'],content))
    assert len(concerns)==1 and concerns[0][0]=='C1' and 'PC 桌面客户端' in concerns[0][1]


def test_persisted_story_revision_and_release_label_are_distinct(tmp_path,monkeypatch):
    source=store(tmp_path,monkeypatch)
    meta={k:v for k,v in source.items() if k!='id'}
    meta['version']='V2.0.8'
    sid=designs._store('owner',meta,{})
    with designs._db() as db:
        stored=designs._source(db,'owner',sid)[1]
    assert stored['requirement_ref']['revision']=='rev'
    assert json.loads(model._input(stored,tmp_path)[0][0]['text'])['version']=='V2.0.8'
    with pytest.raises(ValueError,match='prd_document_out_of_scope'):
        model._input(dict(stored,version='V2.0.9'),tmp_path)


def test_desktop_repair_works_without_claiming_phone_support(tmp_path,monkeypatch):
    source=store(tmp_path,monkeypatch)
    content,manifest,digest=model._input(source,tmp_path)
    plan=proposal(EVENT['acceptance_criteria'][0],kind='ui',platform='web')
    original=deepcopy(plan)
    def answer(engine,blocks,*,system_prompt):
        assert 'PC 桌面客户端' in system_prompt
        body=json.loads(blocks[-1]['text'])
        if 'review_template' in body:
            return dict(coverage={'P1-1':[body['cases'][0]['id']]},unsupported={}),{},'checked'
        assert body['design_target']=='desktop_client'
        return dict(checks=[dict(rule_ids=['P1-1'],replaces=['C1'],title='桌面筛选颜色',
                precondition='PC 桌面客户端已打开',steps=['执行颜色筛选'],
                expected='列表按颜色分组',evidence='保存桌面窗口截图')],questions=[]),{},'repair'
    monkeypatch.setattr(model,'_call',answer)
    result=revision.compile_review(source,plan,content,manifest,digest)
    assert not result['checks']['partial'] and result['evidence']['repairs'][0]['accepted']
    assert result['cases'][0]['plan']['platforms']==['unknown'] and plan==original
