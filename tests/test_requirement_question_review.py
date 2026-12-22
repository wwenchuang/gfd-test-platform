"""Offline checks for disposition of questions raised by a partial batch."""
import base64
from copy import deepcopy
import json
import socket
import pytest
from task_server.services import requirement_question_review as qr
from task_server.services import requirement_design_model as model


PICTURE = '来源 P1 提到“原型体验”中有 image.png，但输入材料中未提供具体的图片文件或其编号'
TRIGGERS = 'P2-23 提到“页面 loading 获取 offset”，这与 P2-19“点击获取当前值按钮，读取固件值”是否存在逻辑冲突？'
ASK = '保存成功后列表是否自动刷新？'
OUTSIDE = '本期是否需要支持桌面端导出？'
KEEP = ['请明确 10 条是否包含出厂值', '未指明具体排列顺序，是否有强制的排序规则',
        '请确认失败回滚是在 UI 层还是网络重新同步', 'P2 规则缺少对应的只读接口场景，请补核数据。',
        'P1 原型图和正文矛盾，是否执行正文？', 'API 缺口未完成', '当前缺少 Figma，是否按示例验收？',
        '请明确默认状态。', '以下规则尚未获得有效检查，请补齐并重新核对。']
PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a6nQAAAAASUVORK5CYII=')


def materials():
    clauses = [dict(id='P1',text='原型体验\nimage.png'),
               dict(id='P2',text='页面 loading 获取 offset。点击获取当前值按钮，读取固件值。'),
               dict(id='P3',text='保存成功后列表自动刷新。'),
               dict(id='P4',text='本期不支持桌面端导出。')]
    rules = [dict(id='P2-23', source='P2', text='页面 loading 获取 offset'),
             dict(id='P2-19', source='P2', text='点击获取当前值按钮，读取固件值'),
             dict(id='P3-1', source='P3', text='保存成功后列表自动刷新')]
    return [dict(type='text',text=model._json(dict(title='测试需求', clauses=clauses))),
            dict(type='text',text=model._json(dict(id='V1',kind='prd_image',caption='PRD 内嵌图片 1 · 原型体验'))),
            dict(type='image_url',image_url=dict(url='data:image/png;base64,'+base64.b64encode(PNG).decode()))], rules


def vote(data, decision, reason, *keys):
    inventory={**data['statements'],**data['rules'],**data['attachments']}
    return dict(decision=decision,reason=reason,evidence=[dict(id=k,quote=inventory[k]) for k in keys])


def suggest(data):
    return {PICTURE: vote(data,'attachment_present','原型体验章节的文件名已与独立图片对应。','P1.2','V1'),
            TRIGGERS: vote(data,'distinct_triggers','页面加载与点击按钮分别触发获取操作，可独立验证。','P2-23','P2-19'),
            ASK: vote(data,'answered','正文明确保存成功后列表自动刷新。','P3.1'),
            OUTSIDE: vote(data,'outside','本期明确排除了桌面端导出功能。','P4.1')}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def deny(*a,**kw):
        pytest.fail('No network, model or external action is allowed in this test')
    monkeypatch.setattr(socket.socket,'connect',deny)
    monkeypatch.setattr(model,'_call',deny)


def run(monkeypatch, questions, *, alter=None, inputs=None, limit=2, replay=False, missing=False):
    content,rules=inputs or materials()
    draft=dict(questions=questions,cases=[dict(id='C1',steps=['点击按钮'],expected='仍须单独审核')],
               points=[{'id':'A'}],checks={'draft_complete':False},coverage={'requirements':[]})
    before=deepcopy([content,rules,draft])
    calls=[]
    def reply(engine,blocks,*,system_prompt):
        assert engine=='offline' and model._RUN_BUDGET.get()
        assert len(blocks)==1 and blocks[0]['type']=='text'
        data=json.loads(blocks[0]['text'])
        assert not set(data).intersection({'previous','votes','cases','first','reasons'})
        calls.append((data,system_prompt))
        decisions={k:deepcopy(suggest(data).get(q,vote(data,'keep','现有材料不能直接回答这个问题。')))
                   for k,q in data['questions'].items()}
        response=dict(reviews=decisions)
        if alter:
            alter(len(calls),data,response)
        return response,{},None if missing else ('duplicate' if replay else 'request-'+str(len(calls)))
    monkeypatch.setattr(model,'_call',reply)
    revised,log=qr.review_questions('offline',content,rules,draft,max_calls=limit)
    assert [content,rules,draft]==before
    assert revised is not draft and revised['cases'] is not draft['cases']
    assert {**revised,'questions':draft['questions']}==draft
    assert log['calls']==len(calls)<=limit
    assert [q['text'] for q in log['questions']]==questions
    return revised['questions'],log,calls


def test_original_examples_preserve_real_ambiguities_and_only_detach_twice_verified_questions(monkeypatch):
    rest,log,calls=run(monkeypatch,[PICTURE,TRIGGERS,*KEEP])
    assert rest==KEEP and log['resolved']==['Q1','Q2']
    assert len(calls)==2 and calls[0][1]!=calls[1][1]
    assert all(set(data['questions'])=={'Q1','Q2'} for data,_ in calls)
    assert all(len(q['votes'])==2 for q in log['questions'][:2])
    assert log['questions'][0]['votes'][0]['evidence'][1]['id']=='V1'
    assert log['questions'][1]['votes'][0]['decision']=='distinct_triggers'
    assert all(q['reason']=='protected' for q in log['questions'][2:])
    assert model._RUN_BUDGET.get() is None


def test_cross_batch_answer_and_explicit_exclusion_keep_duplicates_in_history(monkeypatch):
    rest,log,calls=run(monkeypatch,[ASK,ASK,OUTSIDE,KEEP[0],KEEP[0],KEEP[0]+'。'])
    assert rest==[KEEP[0],KEEP[0]+'。']
    assert log['duplicates']==dict(Q2='Q1',Q5='Q4') and log['pending']==['Q4','Q6']
    assert list(calls[1][0]['questions'])==['Q1','Q3']
    assert log['resolved']==['Q1','Q3']


@pytest.mark.parametrize('change',['wrong_source','partial','no_reason','invented','other_evidence','contrary',
                                   'override','missing','unknown','outage','replay','no_id','type','extra'])
def test_one_bad_reply_never_drops_question(monkeypatch,change):
    def alter(n,data,response):
        if n!=2:
            return
        item=response['reviews']['Q1']
        if change=='wrong_source':item['evidence'][0]['id']='P99.1'
        if change=='partial':item['evidence'][0]['quote']='列表自动刷新'
        if change=='no_reason':item['reason']='已明确'
        if change=='invented':item['evidence'][0]['quote']='修改失败后清空所有数据'
        if change=='other_evidence':item['evidence'][0].update(id='P3-1',quote='保存成功后列表自动刷新')
        if change=='contrary':item['decision']='keep'
        if change=='override':item['expected']='不可冒充门禁通过'
        if change=='missing':response['reviews'].pop('Q1')
        if change=='unknown':response['reviews']['Q2']=deepcopy(item)
        if change=='outage':raise TimeoutError('do not leak')
        if change=='type':item['decision']=[]
        if change=='extra':response['status']='pass'
    rest,log,_=run(monkeypatch,[ASK],alter=alter,replay=change=='replay',missing=change=='no_id')
    assert rest==[ASK] and not log['resolved'] and log['calls']==2
    assert 'do not leak' not in json.dumps(log)


@pytest.mark.parametrize('change',['lost','broken','wrong_heading','duplicate','unknown_source','active_upload','visual'])
def test_filename_is_not_proof_of_image_availability_or_contents(monkeypatch,change):
    content,rules=materials()
    if change=='lost':content=content[:1]
    if change=='broken':content[-1]['image_url']['url']='data:image/png;base64,***'
    if change=='wrong_heading':content[1]['text']=content[1]['text'].replace('原型体验','首页')
    if change=='duplicate':content[0]['text']=content[0]['text'].replace('image.png','image.png\\nimage.png')
    if change=='unknown_source':rules[0]['source']='P90'
    if change=='active_upload':content[0]['text']=content[0]['text'].replace('原型体验','点击上传图片\\n原型体验')
    text=PICTURE + ('，请核对按钮位置' if change=='visual' else '')
    def alter(n,data,response):
        response['reviews']['Q1']=dict(decision='attachment_present',reason='图片实物存在，原型体验文件名正确。',
              evidence=[dict(id='P1.2',quote='image.png'),dict(id='V1',quote='PRD 内嵌图片 1 · 原型体验')])
    rest,log,_=run(monkeypatch,[text],alter=alter,inputs=(content,rules))
    assert rest==[text] and not log['resolved']


@pytest.mark.parametrize('change',['only','same_trigger','no_click','incomplete','asserted','different','negative'])
def test_distinct_actions_require_two_complete_compatible_branches(monkeypatch,change):
    content,rules=materials()
    if change=='only':rules[1]['text']='仅点击按钮，读取当前值'
    if change=='same_trigger':rules[1]['text']='页面加载获取当前值'
    if change=='no_click':rules[1]['text']='读取当前值'
    if change=='different':rules[1]['text']='点击删除按钮，删除历史记录'
    if change=='negative':rules[1]['text']='点击获取当前值按钮，不读取固件值'
    def alter(n,data,response):
        if change=='incomplete':
            response['reviews']['Q1']['evidence'].pop()
    q=TRIGGERS.replace('是否存在逻辑冲突','存在逻辑冲突') if change=='asserted' else TRIGGERS
    rest,log,_=run(monkeypatch,[q],alter=alter,inputs=(content,rules))
    assert rest==[q] and not log['resolved']


def test_insufficient_credits_do_not_start_an_unfinishable_review(monkeypatch):
    budget=dict(limit=60,used=59,continuation=True)
    token=model._RUN_BUDGET.set(budget)
    try:
        rest,log,calls=run(monkeypatch,[ASK],limit=8)
        assert rest==[ASK] and not calls and budget['used']==59
        budget['used']=58
        rest,log,calls=run(monkeypatch,[ASK],limit=8)
        assert rest==[] and len(calls)==2 and budget['used']==60
    finally:
        model._RUN_BUDGET.reset(token)


def test_only_invalid_row_is_held(monkeypatch):
    def alter(n,data,response):
        if n==1:response['reviews']['Q1']['evidence']=[]
    rest,log,calls=run(monkeypatch,[ASK,OUTSIDE],alter=alter)
    assert rest==[ASK] and log['resolved']==['Q2']
    assert list(calls[1][0]['questions'])==['Q2']


def test_no_questions_or_reserved_items_never_use_credits(monkeypatch):
    for questions in ([],KEEP):
        rest,log,calls=run(monkeypatch,questions)
        assert rest==questions and not calls
    with pytest.raises(ValueError):
        run(monkeypatch,[ASK],limit=True)


@pytest.mark.parametrize('change', ['opposite', 'stale', 'missing_condition', 'scope', 'different_value'])
def test_two_reviews_cannot_resolve_an_unproven_answer(monkeypatch, change):
    content, rules = materials()
    doc = json.loads(content[0]['text'])
    question = ASK
    if change == 'opposite':
        doc['clauses'].append(dict(id='P5', text='保存成功后列表不会自动刷新。'))
    elif change == 'different_value':
        doc['clauses'][2]['text'] = '保存成功后列表自动刷新，保留 10 条。'
        doc['clauses'].append(dict(id='P5', text='保存成功后列表自动刷新，保留 20 条。'))
    elif change == 'stale':
        doc['clauses'][2]['text'] = '保存操作需要用户确认。'
    elif change == 'missing_condition':
        question = '保存成功后列表是否自动刷新并且发送通知？'
    else:
        question = OUTSIDE
        doc['clauses'][3]['text'] = '本期增加桌面端导出。'
    content[0]['text'] = model._json(doc)

    def alter(n, data, response):
        if change == 'missing_condition':
            response['reviews']['Q1'] = suggest(data)[ASK]
        elif change == 'stale':
            response['reviews']['Q1'] = vote(data, 'answered', '正文明确保存成功后列表自动刷新。', 'P3-1')

    rest, log, _ = run(monkeypatch, [question], alter=alter, inputs=(content, rules))
    assert rest == [question] and not log['resolved']


def test_keep_preserves_valid_citations_and_reason_in_log(monkeypatch):
    def alter(n, data, response):
        response['reviews']['Q1'] = vote(data, 'keep', '保存成功后列表自动刷新，但不明确是否发送通知。', 'P3.1')
    question = '保存成功后列表是否自动刷新并且发送通知？'
    rest, log, _ = run(monkeypatch, [question], alter=alter)
    assert rest == [question] and log['calls'] == 1
    vote_record = log['questions'][0]['votes'][0]
    assert vote_record['decision'] == 'keep' and vote_record['evidence'][0]['id'] == 'P3.1'


def test_questions_past_budget_stay_in_order(monkeypatch):
    questions = [ASK] + [f'本期是否会开放功能{i}？' for i in range(9)]
    rest, log, calls = run(monkeypatch, questions, limit=3)
    assert rest == questions[1:]
    assert log['calls'] == 2 and len(calls[0][0]['questions']) == 8
    assert log['pending'] == [f'Q{i}' for i in range(2, 11)]
