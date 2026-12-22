"""Local design repros for split visual evidence and rejected-case repair."""
from copy import deepcopy
import json

import pytest

from task_server.services import requirement_design_model as model
from test_prd_inventory_batches import material


def case(ref, key='1'):
    point = dict(id='T'+key, title='卡片计数', expected='展示可核验的计数', refs=[ref])
    row = dict(id='C'+key, title='核对卡片计数', precondition='选择打印量和评论量不同的模型',
               steps=['查看卡片计数'], expected='计数等于评论量', point_ids=[point['id']])
    return point, row


def correction(ref='V1-1'):
    return dict(title='区分图示和正文', precondition='示例计数与实测记录不同',
                steps=['比对图示中的图标和显示值'], expected='记录差异，不以图标推断统计口径',
                evidence='截图与脱敏样本', rule_ids=[ref])


RULES = [dict(source='P1', id='P1-1', text='卡片字段包含打印数', domain='app', kind='text'),
         dict(source='V1', id='V1-1', text='卡片图示含计数图标', domain='app', kind='ui')]
PRD = ['卡片字段包含打印数', '当前机型已绑定']


def test_image_inventory_can_compare_an_earlier_table_without_granting_credit(monkeypatch):
    content, manifest = material(PRD + ['补充依据'+str(i) for i in range(6)], 1)
    calls = []
    def call(name, blocks, *, system_prompt):
        doc = json.loads(blocks[0]['text'])
        calls.append(doc)
        rows = [dict(id=c['id'],kind='text',rules=[c['text']]) for c in doc['clauses']]
        if len(blocks)>1:
            rows.append(dict(id='V1',kind='ui',rules=['显示计数图标']))
        return dict(sources=rows),{},'offline'
    monkeypatch.setattr(model, '_call', call)
    rules, _ = model._inventory_embedded_prd('offline',content,manifest)
    assert calls[-1]['clauses']==[]
    assert PRD[0] in calls[-1]['comparison_text']
    assert [r['source'] for r in rules] == list(manifest)


@pytest.mark.parametrize('citation', ['V1','P1'])
def test_visual_draft_cannot_cite_context_text(monkeypatch, citation):
    content,_=material(PRD,1)
    seen=[]
    def call(name,blocks,*,system_prompt):
        brief = json.loads(blocks[-1]['text'])
        seen.append(brief)
        point,row = case(citation)
        return dict(points=[point],cases=[row],questions=[]),{},'offline'
    monkeypatch.setattr(model, '_call',call)
    if citation=='P1':
        with pytest.raises(ValueError,match='invalid_refs'):
            model._generate_embedded_prd('offline',content,'',RULES[1:])
    else:
        model._generate_embedded_prd('offline',content,'',RULES[1:])
    assert seen[0]['allowed_source_ids'] == ['V1']
    assert PRD[0] in seen[0]['comparison_text']


def test_repair_uses_only_cited_pixels_and_keeps_unaddressed_objection(monkeypatch):
    content, _ = material(PRD,2)
    p1,c1=case('P1')
    p2,c2=case('V1','2')
    p3,c3=case('P2','3')
    draft = dict(points=[p1,p2,p3],cases=[c1,c2,c3],questions=['计数图标含义待确认'])
    frozen=deepcopy(draft)
    audit=dict(uncovered_rule_ids=['P1-1','V1-1'], unsupported_cases={'C1':['读错统计量'],'C2':['图中没有字段名']})
    calls=[]
    def call(name,blocks,*,system_prompt):
        calls.append(blocks)
        return dict(checks=[correction()],questions=[]),{},'offline'
    monkeypatch.setattr(model, '_call',call)
    updated=model._repair_embedded_prd(draft,RULES,audit,'offline',source_content=content)
    assert draft==frozen
    assert updated['cases']==[c1,c3,updated['cases'][-1]]
    assert updated['cases'][-1]['id']=='RepairC1'
    assert updated['questions']==draft['questions']
    blocks,=calls
    assert blocks[:-1]==content[1:3]
    payload=json.loads(blocks[-1]['text'])
    assert payload['source_excerpts']==[dict(id='P1',text=PRD[0])]
    assert payload['rejected_points']==[p1,p2]
    assert payload['allowed_source_ids']==['P1','V1']


def test_gap_repair_cannot_use_other_images_or_unlisted_prose(monkeypatch):
    content,_=material(PRD,2)
    point,row=case('P1')
    audit=dict(uncovered_rule_ids=['V1-1'],unsupported_cases={})
    def call(name,blocks,*,system_prompt):
        brief=json.loads(blocks[-1]['text'])
        assert brief['allowed_source_ids']==['V1']
        assert PRD[0] in brief['comparison_text']
        return dict(checks=[correction('P1-1')],questions=[]),{},'offline'
    monkeypatch.setattr(model,'_call',call)
    with pytest.raises(ValueError,match='invalid_rule_ids'):
        model._repair_embedded_prd(dict(points=[point],cases=[row],questions=[]),RULES,audit,
                                   'offline',source_content=content)


@pytest.mark.parametrize('replacement,kept', [(['C1'], ['C2']), ([], ['C1','C2']), (None,['C1','C2'])])
def test_case_scoped_repair_does_not_retire_another_model_on_same_row(monkeypatch, replacement, kept):
    p1,c1=case('P1')
    p2,c2=case('P1','2')
    c1['title'], c2['title'] = '机型 A', '机型 B'
    draft=dict(points=[p1,p2],cases=[c1,c2],questions=[])
    audit=dict(uncovered_rule_ids=['P1-1'],unsupported_cases={'C1':['机型 A 断言有误'],'C2':['机型 B 断言有误']})
    check=correction('P1-1')
    if replacement is not None:
        check['replaces'] = replacement
    monkeypatch.setattr(model,'_call',lambda *a,**kw: (dict(checks=[check],questions=[]),{},'offline'))
    updated = model._repair_embedded_prd(draft,RULES,audit,'offline')
    assert [c['id'] for c in updated['cases']] == kept + ['RepairC1']


@pytest.mark.parametrize('invalid', [['C2'],['C1','C1'],['C3'],'C1'])
def test_repair_may_replace_only_rejected_manual_cases(monkeypatch,invalid):
    p1,c1=case('P1')
    p2,c2=case('P1','2')
    c2['plan'] = {'kind': 'api'}
    draft=dict(points=[p1,p2],cases=[c1,c2],questions=[])
    audit=dict(uncovered_rule_ids=['P1-1'],unsupported_cases={'C1':['待补依据'],'C2':['接口资料缺失']})
    check=dict(correction('P1-1'),replaces=invalid)
    monkeypatch.setattr(model,'_call',lambda *a,**kw: (dict(checks=[check],questions=[]),{},'offline'))
    with pytest.raises(ValueError,match='invalid_replaces'):
        model._repair_embedded_prd(draft,RULES,audit,'offline')
