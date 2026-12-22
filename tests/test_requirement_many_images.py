"""Offline coverage of large Feishu image collections. No external services."""
import hashlib
import json
from copy import deepcopy

import pytest

from task_server.services import requirement_design_model as m, requirement_design_revision as revision
from test_prd_inventory_batches import material

def example(tmp_path, frames=2, embedded=34):
    source=dict(title='筛选',app='demo',version='2',source_type='excerpt',
                requirement_ref=dict(source='feishu-project:demo', app_id='demo', revision='2', requirement_id='123'),
                clauses=[dict(id='P1',text='筛选后，按颜色分组')],prototypes=[],figma_refs=[])
    for i in range(1,frames+embedded+1):
        data=b'\x89PNG\r\n\x1a\n'+bytes([i])
        p=dict(id=f'V{i}',file=f'prototype-{i}.png',sha256=hashlib.sha256(data).hexdigest(),caption='筛选画板')
        if i>frames:
            p.update(kind='prd_image',caption=f'PRD 内嵌图片 {i-frames} · 筛选 · 文档表格第 {i} 行第 3 列')
        else:
            source['figma_refs'].append(dict(file_key='abc',node_id=f'2:{i}',version='2'))
        source['prototypes'].append(p)
        (tmp_path/p['file']).write_bytes(data)
    return source

def inputs(n=36, common=True):
    content,manifest=material(['筛选后，按颜色分组'],n)
    rules=[dict(id=ref+'-1',source=ref,text='显示分组'+ref,kind='text' if ref=='P1' else 'ui',domain='app') for ref in manifest]
    points=[];cases=[]
    for i,ref in enumerate(manifest,1):
        pt=dict(id=f'T{i}',title='分组'+ref,expected='可见分组'+ref,refs=[ref]+(['P1'] if common and ref!='P1' else []))
        points.append(pt)
        cases.append(dict(id=f'C{i}',point_ids=[pt['id']],title=pt['title'],precondition='有不同颜色的记录',
                          steps=['查看分组'+ref],expected=pt['expected']))
    draft=dict(points=points,cases=cases,questions=[])
    return content,manifest,rules,draft

def photos(blocks):
    seen=[]
    for pos,b in enumerate(blocks):
        if b['type']=='image_url':
            label=json.loads(blocks[pos-1]['text'])
            assert label['id']==b['image_url']['url']
            seen.append(label['id'])
    assert len(seen)<=12 and len(seen)==len(set(seen))
    return set(seen)

@pytest.mark.parametrize('frames,pictures', [(12, 48), (0, 49), (12, 49), (0, 74), (0, 84), (12, 84)])
def test_large_input_all_photos_hashed_and_provenance_is_not_lost(tmp_path, frames, pictures):
    source=example(tmp_path,frames,pictures)
    count = frames + pictures
    content,manifest,digest=m._input(source,tmp_path)
    assert len(manifest)==count+1 and len(content)==2*count+1
    assert json.loads(content[-2]['text'])['caption']==source['prototypes'][-1]['caption']
    assert manifest[f'V{count}']['sha256']==source['prototypes'][-1]['sha256']
    source['prototypes'][-1]['caption']+='其他位置'
    assert m._input(source,tmp_path)[2]!=digest
    (tmp_path/f'prototype-{count}.png').write_bytes(b'bad')
    with pytest.raises(ValueError,match='prototype_digest_mismatch'):
        m._input(source,tmp_path)

@pytest.mark.parametrize('frames,pictures,mode',[(13,1,''),(0,m.MAX_PRD_IMAGES+1,''),(12,m.MAX_PRD_IMAGES+1,''),(1,12,'manual'),(1,12,'mismatch'),(1,12,'outoforder')])
def test_only_bound_prd_images_qualify_for_the_extra_slots(tmp_path,frames,pictures,mode):
    source=example(tmp_path,frames,pictures)
    if mode=='manual':source.pop('requirement_ref')
    if mode=='mismatch':source['version']='3'
    if mode=='outoforder':source['prototypes'].reverse()
    with pytest.raises(ValueError,match='invalid_prototypes'):
        m._input(source,tmp_path)

def test_transport_never_posts_the_full_oversized_envelope(monkeypatch):
    monkeypatch.setattr(m,'dashscope_base_url',lambda:pytest.fail('must stop before network setup'))
    with pytest.raises(ValueError,match='invalid_prototypes'):
        m._call('offline',material([],13)[0])

@pytest.mark.parametrize('refreshed',[True,False])
def test_large_generation_references_are_local_and_complete(monkeypatch,refreshed):
    content,manifest,rules,draft=inputs(36,False)
    seen=[]
    def generate(engine,blocks,*,system_prompt):
        explicit=set(json.loads(blocks[-1]['text'])['allowed_source_ids'])
        assert photos(blocks)=={ref for ref in explicit if ref.startswith('V')}
        seen.extend(explicit)
        ii=[n for n,key in enumerate(manifest)if key in explicit]
        return dict(points=[draft['points'][i]for i in ii],cases=[draft['cases'][i] for i in ii],questions=[]),{},'draft'
    monkeypatch.setattr(m,'_call',generate)
    result,_,_=m._generate_embedded_prd('offline',content,'',rules,refreshed=refreshed,verify_sources=True)
    assert set(seen)==manifest.keys() and len(result['cases'])==37

@pytest.mark.parametrize('failure',['none','incomplete','timeout','objection'])
def test_revision_rechecks_every_visual_and_shared_text_claim(tmp_path,monkeypatch,failure):
    source=example(tmp_path)
    content,manifest,rules,draft=inputs()
    _,manifest,_=m._input(source,tmp_path)
    plan=dict(parent='a'*32,parent_digest='0'*64,rules=rules,draft=draft,references=[],
              source_review=dict(links={'P1.1':['P1-1']},added=[],decisions={}))
    calls=[]
    def audit(engine,blocks,*,system_prompt):
        images=photos(blocks)
        body=json.loads(blocks[-1]['text'])
        cases=body['cases']
        assert json.loads(blocks[0]['text'])['clauses']==source['clauses']
        assert {r for c in cases for r in c['source_refs']if r.startswith('V')}<=images
        assert {r['source'] for r in body['rules']if r['source'].startswith('V')}<=images
        calls.append(images)
        if len(calls)==2 and failure=='timeout':raise TimeoutError()
        coverage={r['id']:[c['id'] for c in cases if r['source'] in c['source_refs']] for r in body['rules']}
        if len(calls)>=2 and failure=='incomplete':coverage.pop('P1-1',None)
        objection={cases[0]['id']:['颜色未确认']} if len(calls)==1 and failure=='objection' else {}
        return dict(coverage=coverage,unsupported=objection),{},f'check-{len(calls)}'
    monkeypatch.setattr(m,'_call',audit)
    monkeypatch.setattr(m,'_repair_embedded_prd',lambda *a,**kw: (_ for _ in ()).throw(ValueError()))
    result=revision.compile_review(source,plan,content,manifest,'f'*64)
    receipt=result['evidence']['embedded_prd_audit']
    if failure in ('timeout','incomplete'):
        assert not receipt['completed'] and result['checks']['partial']
        assert not any(r['case_ids'] for r in result['coverage']['requirements'] if 'audit_rule' in r)
    else:
        assert receipt['completed'] and set.union(*calls)==set(manifest)-{'P1'}
        assert len(receipt['request_ids'])==len(calls)>=3
        assert bool(receipt['unsupported_cases'])==(failure=='objection')
        assert bool(result['checks']['partial'])==(failure=='objection')
        if failure=='none':
            row=next(r for r in result['coverage']['requirements'] if r.get('audit_rule')=='P1-1')
            assert set(row['case_ids'])=={c['id']for c in draft['cases']}

def test_large_correction_retains_authoritative_cases_and_covers_every_gap(monkeypatch):
    content,manifest,rules,draft=inputs(34,False)
    old=deepcopy(draft)
    missing=rules[1:]
    calls=[]
    def repair(engine,blocks,*,system_prompt):
        data=json.loads(blocks[-1]['text'])
        actual=photos(blocks)
        assert actual==set(data['allowed_source_ids'])
        calls.append(actual)
        rows=[dict(rule_ids=[r['id']],title='画板'+r['source'],steps=['核对字段'],expected='显示分组'+r['source'],
                   replaces=[],precondition='已取得画面',evidence='同状态截图')for r in data['required_rules']]
        return dict(checks=rows,questions=[]),{},'correction'
    monkeypatch.setattr(m,'_call',repair)
    result=m._repair_embedded_prd(draft,rules,dict(uncovered_rule_ids=[r['id'] for r in missing],unsupported_cases={}),
                                  'offline',source_content=content)
    assert draft==old and set.union(*calls)==set(manifest)-{'P1'}
    assert result['cases'][:len(old['cases'])]==old['cases']
    assert len({c['id'] for c in result['cases']})==len(old['cases'])+len(missing)


def test_table_screenshot_keeps_its_exact_row_even_after_ordinary_context_limit(monkeypatch):
    near='【PRD 文档表格 · 切片 第 26 行】层高 ｜ 已选数值 ｜ 图示'
    unrelated='【PRD 文档表格 · 其他 第 26 行】颜色 ｜ 某色 ｜ 图示'
    content,_=material([str(i)*832 for i in range(5)]+[unrelated,near],34)
    caption='PRD 内嵌图片 34 · 切片 · 文档表格第 26 行第 3 列'
    content[-2]['text']=json.dumps(dict(id='V34',caption=caption,kind='prd_image'))
    rule=dict(id='V34-1',source='V34',domain='app',kind='ui',text='层高可见')
    def check(engine,blocks,*,system_prompt):
        body=json.loads(blocks[-1]['text'])
        assert photos(blocks)=={'V34'} and json.loads(blocks[0]['text'])['caption']==caption
        assert body['allowed_source_ids']==['V34']
        assert near in body['comparison_text'] and unrelated not in body['comparison_text']
        return dict(points=[dict(id='T1',refs=['V34'],title='查看层高',expected='数值可见')],
                    cases=[dict(id='C1',point_ids=['T1'],title='查看层高',expected='数值可见',
                                precondition='已有设置',steps=['查看层高'])],questions=[]),{},'r'
    monkeypatch.setattr(m,'_call',check)
    m._generate_embedded_prd('offline',content,'',[rule],refreshed=True,verify_sources=True)
    m._repair_embedded_prd(dict(points=[],cases=[],questions=[]),[rule],
                           dict(uncovered_rule_ids=['V34-1'],unsupported_cases={}),'offline',source_content=content)


def test_oversized_indivisible_visual_assertion_blocks_before_request(monkeypatch):
    content,manifest,rules,_=inputs(13)
    result=dict(cases=[dict(id='C1',source_refs=list(manifest))],coverage={'requirements':[]},checks={})
    monkeypatch.setattr(m,'_call',lambda *a,**k:pytest.fail('must not send a fragmented claim'))
    receipt=m._audit_embedded_prd(result,rules,'offline',content)
    assert not receipt['completed'] and result['checks']['partial']


def test_optional_picture_page_cannot_suppress_new_active_rules(monkeypatch):
    content,manifest,rules,_=inputs(13)
    result=dict(cases=[dict(id='C1',source_refs=['P1'])],coverage={'requirements':[]},checks={})
    seen=set()
    def reply(model,blocks,*,system_prompt):
        seen.update(photos(blocks))
        if blocks[-1]['type']=='image_url':
            return dict(sources=[dict(id='V13',kind='ui',rules=['有新的业务图示'])]),{},'new'
        return dict(coverage={'P1-1':['C1']},unsupported={}),{},'one'
    monkeypatch.setattr(m,'_call',reply)
    receipt=m._audit_embedded_prd(result,rules[:1],'offline',content)
    assert seen==set(manifest)-{'P1'}
    assert not receipt['completed'] and result['checks']['partial']
