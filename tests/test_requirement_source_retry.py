"""Frozen, local-only examples for targeted source retries."""
from copy import deepcopy
import hashlib
import json

import pytest

from task_server.services import requirement_design_model as model
from task_server.services import requirement_source_retry as retry


def fixture():
    source = dict(title='配置记录', clauses=[
        dict(id='P1', text='成功后显示新值。修改失败保留旧值。需求背景：'),
        dict(id='P2', text='按设备存储变更。重新进入后加载旧记录')], prototypes=[])
    rules = [dict(id=f'P{i}-1', source=f'P{i}', domain='app', kind='text', text=s)
             for i,s in enumerate(['保存成功后显示新值', '按设备存储变更'], 1)]
    prior = dict(checked=5, completed=False, links={'P1.1':['P1-1'], 'P2.1':['P2-1']},
                 added=[], reason='unresolved_statements', pending=['P1.2','P1.3','P2.2'],
                 issues={'P1.2':'invalid_reference','P1.3':'invalid_decision','P2.2':'invalid_reference'})
    return source, rules, prior


def run(monkeypatch, replies, *, args=None, limit=3):
    data = args or fixture()
    before = deepcopy(data)
    calls = []
    def ask(_, content, system_prompt):
        calls.append(json.loads(content[0]['text']))
        reply = replies[len(calls)-1]
        if isinstance(reply, Exception):
            raise reply
        return {'links':reply}, {}, f'local-{len(calls)}'
    monkeypatch.setattr(model, '_call', ask)
    rules, review = retry.retry_source_review('offline', *data, max_calls=limit)
    assert data == before
    assert len(calls) <= limit
    return rules, review, calls


def test_verified_additions_use_frozen_words_preserving_old_ids(monkeypatch):
    initial = {'P1.2':'app','P1.3':'context','P2.2':'operations'}
    rules, a, calls = run(monkeypatch, [initial, {'P1.2':'app','P2.2':'operations'}])
    assert len(calls)==2 and set(calls[0]['excerpts'])==set(initial)
    assert 'P1.3' not in calls[1]['excerpts'] and 'P1.1' not in calls[0]['excerpts']
    assert a['completed'] and a['pending']==[] and 'reason' not in a
    assert a['links']['P1.1']==['P1-1'] and a['links']['P2.1']==['P2-1']
    assert a['links']['P1.3']=='context' and a['decisions']['P1.3']['excerpt']=='需求背景：'
    assert {r['id']:r['text'] for r in rules if r['id'] in a['added']}=={
        'P1-2':'修改失败保留旧值', 'P2-2':'重新进入后加载旧记录'}


def test_conflicts_wrong_references_and_untrusted_context_remain_pending(monkeypatch):
    first={'P1.2':'context','P1.3':['P2-1'],'P2.2':'operations'}
    rules, a, calls = run(monkeypatch,[first,dict(first,**{'P2.2':'app'})])
    assert len(rules)==2 and not a['completed'] and a['pending']==fixture()[2]['pending']


def test_reused_wrong_claim_and_unknown_key_fail_closed(monkeypatch):
    first={'P1.2':['P1-1'],'P1.3':'context','P2.2':['P1-1'],'P2.9':'app'}
    rules, a, _ = run(monkeypatch,[first,first])
    assert len(rules)==2 and not a['completed'] and a['links']==fixture()[2]['links']


def test_budget_exhausted_keeps_prior_source_links_and_uncertain(monkeypatch):
    token = model._RUN_BUDGET.set(dict(limit=7,used=6))
    try:
        first={'P1.2':'app','P1.3':'context','P2.2':'uncertain'}
        rules, a, calls=run(monkeypatch,[first])
        assert model._RUN_BUDGET.get()['used']==7 and len(calls)==1
        assert not a['completed'] and set(a['pending'])=={'P1.2','P2.2'}
        assert len(rules)==2 and a['links']['P1.3']=='context'
    finally:
        model._RUN_BUDGET.reset(token)


def test_outage_and_zero_budget_do_not_mutate_archive(monkeypatch):
    _, review, calls = run(monkeypatch,[TimeoutError('private')])
    assert not review['completed'] and 'private' not in str(review) and len(calls)==1
    rules, review, calls = run(monkeypatch,[],limit=0)
    assert not calls and review==fixture()[2] and rules==fixture()[1]


@pytest.mark.parametrize('change',['references','count','collision','duplicate','old_context'])
def test_broken_snapshot_stops_before_request(monkeypatch, change):
    args=fixture()
    if change=='references':
        args[2]['links']['P1.1']=['P2-1']
    elif change=='count':
        args[2]['checked']+=1
    elif change=='collision':
        args[1].append(dict(args[1][0],id='P1-3'))
    elif change=='duplicate':
        args[2]['pending'].append('P1.2')
    else:
        args[2]['links']['P2.1']='context'
    with pytest.raises(ValueError):
        run(monkeypatch,[],args=args)


def test_real_pipeline_review_is_compatible_with_document_lines_and_gate(monkeypatch):
    from task_server.services import requirement_coverage as coverage
    from task_server.services import requirement_design_revision as revisions
    from task_server.services import requirement_design as designs

    source, rules, prior=fixture()
    source['id']=designs._source_id(source)
    initial={'P1.2':'app','P1.3':'context','P2.2':'app'}
    rules, a, calls=run(monkeypatch,[initial,{'P1.2':'app','P2.2':'app'}],args=(source,rules,prior))
    assert a['completed'] and a['checked']==5
    structure = dict(rules=rules,source_review=a,references=[])
    assert revisions.source_review(source,structure,{'P1':{},'P2':{}})['links']==a['links']
    audit = dict(completed=True,skill_revision=coverage.AUDIT_REVISION,rule_count=len(rules),source_review=a)
    result = dict(coverage=dict(requirements=[dict(audit_rule=row['id'],source=row['source']) for row in rules]),
                  cases=[],evidence=dict(embedded_prd_audit=audit))
    result['evidence']['audit_sha256']=coverage.audit_fingerprint(result)
    assert coverage.audit_complete(result)
    source['clauses'][0]['text'] += '。新增条款'
    with pytest.raises(ValueError):
        run(monkeypatch, [],args=(source,rules,a))


def test_long_snapshot_resumes_only_pending_keys_and_never_renumbers(monkeypatch):
    src = [dict(id=f'P{i}',text='。'.join(f'检查第{j}项状态' for j in range(1,28))) for i in (1,2)]
    source = dict(title='管理员设置', clauses=src, prototypes=[])
    rules = [dict(id=f'P{i}-{j}',source=f'P{i}',domain='app',kind='text',text=f'检查第{j}项状态')
             for i in (1,2) for j in range(1,28)]
    mapping = {f'P{i}.{j}':[f'P{i}-{j}'] for i in (1,2) for j in range(1,28)}
    asked = {key:refs for key,refs in mapping.items() if key in ['P1.1','P1.8','P2.1']
             or key.startswith('P1.') and 9<=int(key.split('.')[1])<=16}
    prior = dict(checked=54, links={k:v for k,v in mapping.items() if k not in asked}, added=[],
                 pending=list(asked), completed=False)
    out,a,calls=run(monkeypatch,[asked],args=(source,rules,prior),limit=2)
    assert len(calls)==1 and len(calls[0]['excerpts'])==11 and out==rules
    assert a['completed'] and a['links']==mapping


def test_deferred_proposal_requires_explicit_new_vote(monkeypatch):
    args=fixture()
    key=args[2]['pending'].pop()
    args[2]['issues'].pop(key)
    args[2]['deferred']={key:'operations'}
    updated, a, _=run(monkeypatch,[{key:'operations'}],args=args,limit=1)
    assert updated[-1]['text']=='重新进入后加载旧记录'
    assert a['links'][key]==['P2-2'] and not a['completed'] and 'deferred' not in a


def test_budget_over_many_pages_keeps_unasked_rows_pending(monkeypatch):
    rows=[dict(id=f'P{i}',text='设备连接，提示可用') for i in range(1,11)]
    rules=[dict(id=f'P{i}-1',source=f'P{i}',text='提示可用',domain='app',kind='text') for i in range(1,11)]
    source=dict(title='连接状态',clauses=rows,prototypes=[])
    prior=dict(checked=10,links={},added=[],completed=False,pending=[f'P{i}.1' for i in range(1,11)])
    answer={f'P{i}.1':[f'P{i}-1'] for i in range(1,4)}
    _, a,calls=run(monkeypatch,[answer],args=(source,rules,prior),limit=1)
    assert len(calls)==1 and a['links']==answer and len(a['pending'])==7 and not a['completed']

def test_resolve_unusable_links_only_after_independent_same_domain_votes(monkeypatch):
    token=model._RUN_BUDGET.set(dict(continuation=True,used=0,limit=12))
    try:
        first={'P1.2':['P2-1'],'P1.3':'context','P2.2':'uncertain'}
        answer={'P1.2':'app','P2.2':'operations'}
        rules, a, calls=run(monkeypatch,[first,answer,answer])
        assert a['completed'] and len(calls)==3
        assert set(calls[1]['excerpts'])==set(calls[2]['excerpts'])==set(answer)
        assert [x['text'] for x in rules if x['id'] in a['added']]==['修改失败保留旧值','重新进入后加载旧记录']
        _, a, _ =run(monkeypatch,[first,answer,dict(answer,**{'P1.2':'operations'})])
        assert a['pending']==['P1.2']
        _, a, _ =run(monkeypatch,[first,answer],limit=2)
        assert set(a['pending'])==set(answer)
    finally:
        model._RUN_BUDGET.reset(token)


def _archive(tmp_path,change=''):
    heading='页面与提示联动规则'
    columns=('模块','需求内容','页面')
    first='显示具体分类，如“系统异常”“下载异常”“设备异常”。'
    if change=='operation':
        first='点击下载异常文件。'
    notice='同上方标注图蓝框'
    more=['找不到分类时采用通用提示。','有原因时须显示两级。']
    table=[columns,('首要提示（红框）',' '.join([first,*more]),''),
           ('次要提示（蓝框）','按当前事件显示原因。',notice),
           ('帮助','按后台配置显示入口。','')]
    body=['原型体验','image.png','image.png','img_v3_02185_56f62663-9122-4c8f-82ce-974f9fa290cg.jpg',
          'image.png','正常操作时显示过程状态。',heading,*columns,table[1][0],first,*more,'image.png',
          *table[2],*table[3][:2],'image.png','image.png','后续章节']
    if change=='misplaced':body.insert(15,body.pop(-2))
    if change=='missing':body.pop(-2)
    if change=='extra':body.insert(-1,'image.png')
    if change=='action':body[-2]='image.png 用作下载文件名'
    if change=='wrong_body':table[1]=(table[1][0],first.replace('显示','隐藏'),'')
    if change=='wrong_mark':table[2]=(table[2][0],table[2][1],'参考另一张图')
    lines=[f'【PRD 文档表格 · {heading} 第 {n} 行】'+' ｜ '.join(cells) for n,cells in enumerate(table,1)]
    clauses=[dict(id='P1',text='\n'.join(body)),dict(id='P2',text='\n'.join(lines))]
    digest=lambda st:hashlib.sha256(st.encode()).hexdigest()
    app='test.app'
    source=dict(title='提示信息',app=app,version='a'*64,clauses=clauses,prototypes=[],
                source_type='excerpt',material_scope='refreshed',
                prd_file_sha256=digest('\n'.join(c['text'] for c in clauses)),
                requirement_ref=dict(source='feishu-project:offline',app_id=app,requirement_id='11',revision='a'*64))
    images=[1,2,3,4,1,3,4]
    if change=='other_hash':images[-1]=9
    if change=='non_unique':images[-1]=1
    if change=='swapped':images[-1],images[-3]=images[-3],images[-1]
    pictures=source['prototypes']
    for n,item in enumerate(images,1):
        caption='原型体验' if n<=4 else heading
        if n==6 and change=='caption':caption='附件列表'
        name=f'prototype-{n}.png'
        data=b'\x89PNG\r\n\x1a\n'+bytes([item])
        (tmp_path/name).write_bytes(data)
        pictures.append(dict(id=f'V{n}',kind='prd_image',file=name,caption=f'PRD 内嵌图片 {n} · {caption}',
                             sha256=hashlib.sha256(data).hexdigest()))
    _,_,fingerprint=model._input(source,tmp_path)
    if change=='prd':source['prd_file_sha256']='0'*64
    if change=='digest':fingerprint='f'*64
    if change=='unbound':source.pop('requirement_ref')
    rows,trace=retry.coverage.prd_review_text(clauses,source['title'],7,prd_images=pictures)
    units={f"{r['id']}.{n}":u for r in rows for n,u in enumerate(retry.coverage.source_units(r['text']),1)}
    marked=[k for k,v in units.items() if '.png' in v or '.jpg' in v]
    pending=marked[4:]
    links={k:[k.split('.')[0]+'-1'] for k in units if k not in pending}
    decisions={}
    for n,key in enumerate(marked[:4],1):
        links[key]='context'
        decisions[key]=dict(reason='原型体验附件',sources=['P1',f'V{n}'],excerpt=units[key])
    if change=='wrong_anchor':decisions[marked[0]]['sources']=['P1','V2']
    rules=[dict(source=v,id=v+'-1',domain='app',kind='text',text='核对事件及不同提示') for v in ('P1','P2')]
    for n in (1,2,4,5,7):
        key=f'V{n}'
        ops=images[n-1]==4
        rules.append(dict(id=key+'-1',source=key,domain='operations' if ops else 'app',
                          kind='operations' if ops else 'ui',text='核对后台配置' if ops else '检查提示区域'))
    if change=='rule_type':rules[-1]['kind']='text'
    if change=='rule_domain':rules[-1]['domain']='app'
    if change=='rule_name':rules[-1]['text']='image.png'
    references=[dict(source='V3',domain='reference',text='图中为“常见问题”详情页的视觉示意，布局仅作为 UI 参考。'),
                dict(source='V6',domain='reference',text='该图与V3内容一致，为“常见问题”详情页的视觉示意。')]
    if change=='reference':references[-1]['text']='缺失的材料，无法辨认'
    if change=='other_reference':references[-1]['text']=references[-1]['text'].replace('V3','V4')
    if change=='untitled':references[-1]['text']='仅供参考'
    if change=='missing_reference':references[-1].pop('text')
    issues=dict.fromkeys(pending,'uncertain')
    if change=='conflict':issues[pending[-1]]='conflicting_votes'
    prior=dict(checked=len(units),completed=False,links=links,pending=pending,added=[],issues=issues,
               document_lines=trace,decisions=decisions,reason='unresolved_statements',
               source_retries=[dict(calls=1,recovered=[],added=[],attempts=[dict(
                    request_id='original',keys=pending,votes=issues)])])
    return source,rules,prior,references,fingerprint


def _archive_retry(monkeypatch,inputs,*,targeted=True,limit=0):
    before=deepcopy(inputs)
    source,rules,prior,refs,fp=inputs
    token=model._RUN_BUDGET.set(dict(targeted=targeted,continuation=True,confirmations=[],limit=limit,used=0))
    monkeypatch.setattr(model,'_call',lambda *a,**kw:pytest.fail('no model call expected'))
    try:
        out,review=retry.retry_source_review('none',source,rules,prior,max_calls=limit,references=refs,
                                             verified_input_sha256=fp)
        assert not model._RUN_BUDGET.get()['used']
    finally:
        model._RUN_BUDGET.reset(token)
    assert out==rules and inputs==before
    retry._snapshot(source,out,review,refs)
    return review


@pytest.mark.parametrize('change',['','swapped'])
def test_group_proves_only_filenames_with_verified_previous_images(monkeypatch,tmp_path,change):
    inputs=_archive(tmp_path,change)
    source,rules,prior,refs,fp=inputs
    review=_archive_retry(monkeypatch,inputs,limit=2)
    assert review['completed'] and not review['pending'] and not review.get('issues')
    assert review['source_retries'][:-1]==prior['source_retries'] and review['added']==[]
    batch=review['source_retries'][-1]
    assert batch['calls']==0 and batch['attempts']==[]
    assert batch['image_group']['verified_input_sha256']==fp
    assert 'coverage' not in review
    for key in prior['pending']:
        assert review['links'][key]=='context'
        assert set(review['decisions'][key]['sources'])=={'P1','P2','V5','V6','V7'}
    assert _archive_retry(monkeypatch,(source,rules,review,refs,fp))==review


@pytest.mark.parametrize('change',['operation','misplaced','wrong_body','wrong_mark',
    'other_hash','non_unique','prd','digest','unbound','wrong_anchor','rule_type','rule_domain',
    'rule_name','reference','other_reference','untitled','missing_reference','conflict'])
def test_group_rejects_incomplete_or_ambiguous_evidence(monkeypatch,tmp_path,change):
    inputs=_archive(tmp_path,change)
    assert _archive_retry(monkeypatch,inputs)==inputs[2]


@pytest.mark.parametrize('change',['missing','extra','action','caption'])
def test_modified_archive_breaks_existing_filename_anchors(monkeypatch,tmp_path,change):
    inputs=_archive(tmp_path,change)
    with pytest.raises(ValueError,match='invalid_source_retry_snapshot'):
        _archive_retry(monkeypatch,inputs)


def test_group_requires_trusted_hash_targeted_mode_and_unmodified_image_bytes(monkeypatch,tmp_path):
    inputs=_archive(tmp_path)
    assert _archive_retry(monkeypatch,inputs,targeted=False)==inputs[2]
    assert _archive_retry(monkeypatch,(*inputs[:-1],None))==inputs[2]
    assert _archive_retry(monkeypatch,inputs)['completed']
    (tmp_path/'prototype-5.png').write_bytes(b'changed')
    with pytest.raises(ValueError,match='prototype_digest_mismatch'):
        model._input(inputs[0],tmp_path)


@pytest.mark.parametrize('bad',['source','removed','hash','rule','reference','anchor','business','extra'])
def test_machine_group_is_recomputed_and_cannot_exempt_a_product_condition(monkeypatch,tmp_path,bad):
    inputs=_archive(tmp_path)
    source,rules,prior,refs,fp=inputs
    checked=_archive_retry(monkeypatch,inputs)
    record=checked['source_retries'][-1]
    proof=record['image_group']
    if bad=='source':checked['decisions'][prior['pending'][0]]['sources']=['P1','V5']
    if bad=='removed':del record['image_group']
    if bad=='hash':proof['verified_input_sha256']='0'*64
    if bad=='rule':rules[-1]['text']='另一张图片的业务'
    if bad=='reference':refs[-1]['text']='仅显示参考'
    if bad=='anchor':proof['images'][1]['anchor']='V2'
    if bad=='extra':record['recovered'].append('P2.2')
    if bad=='business':
        checked['links']['P2.2']='context'
        checked['decisions']['P2.2']=checked['decisions'][prior['pending'][0]]
    with pytest.raises(ValueError,match='invalid_source_retry_snapshot'):
        retry._snapshot(source,rules,checked,refs)
