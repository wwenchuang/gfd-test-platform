"""Only verified, source-bound evidence can answer a repeated PRD question."""
import json
import pytest
from task_server.services import requirement_design_model as model


def setup_review():
    question = '针对AB one和AB7机型用户进行活动推送？'
    answer = 'ABONE、AB7和其他机型的用户均应收到活动推送。'
    notes = dict(id='P6', text='【补充确认】'+answer+'推送与入口可见性是两个条件。各机型的活动入口可见范围待确认。')
    document = dict(clauses=[
        dict(id='P2', text='活动说明\n人群规则\n'+question),
        dict(id='P3', text='【PRD 文档表格 · 需求详情 第 2 行】人群规则 ｜ '+question+' ｜'),
        notes], confirmed_criteria=[dict(notes)])
    rules = [dict(id=ref+'-2', source=ref, text='人群规则待确认：'+question) for ref in ('P2','P3')]
    rules.extend([dict(id='P6-4', source='P6', text=answer),
                  dict(id='P6-5', source='P6', text='各机型的活动入口可见范围待确认。')])
    cases = [dict(id='C'+str(i), title=name+' 用户收到活动推送', source_refs=['P2','P3','P6'],
                  precondition='准备'+name+'测试账号，允许接收通知',
                  steps=['按账号与推送批次核对接收端记录','另行记录入口可见情况'],
                  expected=name+'用户属于推送范围，接收端应能查到该次活动消息。仅有后台记录不足以证明收到。')
             for i,name in enumerate(('ABONE','AB7','其他机型'),1)]
    cases.append(dict(id='C4', title='活动入口可见性', source_refs=['P6'], precondition='活动进行中',
                      steps=['对照各类机型记录入口可见性'], expected='入口可见范围待确认，仅记录实测结果'))
    reply = dict(coverage={'P2-2':[], 'P3-2':[], 'P6-4':['C1','C2','C3'], 'P6-5':['C4']}, unsupported={})
    return document, rules, cases, reply


def review(monkeypatch, document, rules, cases, reply):
    prompts = []
    def respond(_, content, system_prompt):
        prompts.append(system_prompt)
        return reply,{},'independent-review'
    monkeypatch.setattr(model,'_call',respond)
    result = dict(checks=dict(partial=False),cases=cases,coverage=dict(requirements=[]))
    audit = model._audit_embedded_prd(result, rules, 'offline',[dict(type='text',text=json.dumps(document))])
    assert len(prompts)==1
    return result, audit, prompts[0]


def test_same_question_twice_confirmed_criteria_reviewed(monkeypatch):
    result,audit,prompt = review(monkeypatch,*setup_review())
    assert audit['completed'] and audit['uncovered_rule_ids']==[]
    assert not result['checks']['partial']
    assert '已答复' in prompt
    assert audit['confirmed_question_links']=={'P2-2':'P6-4','P3-2':'P6-4'}
    assert [r['case_ids'] for r in result['coverage']['requirements']]==[['C1','C2','C3']]*3+[['C4']]


@pytest.mark.parametrize('change',('no confirmation','drift','conditional','not_duplicate','other campaign',
                                    'unreviewed','unsupported','only two','entry only','different model',
                                    'wrong result','not cited','unresolved entry','contradiction','missing review'))
def test_no_credit_for_ambiguous_or_insufficient_evidence(monkeypatch,change):
    doc,rules,cases,reply=setup_review()
    if change=='no confirmation':doc.pop('confirmed_criteria')
    if change=='drift':doc['confirmed_criteria'][0]['text']+='这是另一条需求。'
    if change=='conditional':
        doc['clauses'][-1]['text']=doc['clauses'][-1]['text'].replace('均应','是否均应')
        doc['confirmed_criteria']=[dict(doc['clauses'][-1])]
    if change=='not_duplicate':doc['clauses'][0]['text']+='仅公司账号。'
    if change=='other campaign':rules[0]['text']=rules[0]['text'].replace('活动推送','短信推送')
    if change=='unreviewed':reply['coverage']['P6-4']=[]
    if change=='unsupported':reply['unsupported']['C2']='材料冲突'
    if change=='only two':reply['coverage']['P6-4'].remove('C3')
    if change=='entry only':cases[0]['steps']=['打开入口']
    if change=='different model':cases[0]['expected']=cases[0]['expected'].replace('ABONE','AB7')
    if change=='wrong result':cases[0]['expected']='ABONE用户不应收到活动推送'
    if change=='not cited':cases[2]['source_refs'].remove('P3')
    if change=='unresolved entry':cases[0]['expected']+='活动入口必须可见。'
    if change=='contradiction':
        other=dict(id='P7',text='【补充确认】AB7 用户不接收本次活动推送。')
        doc['clauses'].append(other)
        doc['confirmed_criteria'].append(other)
    if change=='missing review':reply['coverage'].pop('P3-2')
    result,audit,_=review(monkeypatch,doc,rules,cases,reply)
    assert not audit.get('confirmed_question_links')
    assert {'P2-2','P3-2'} <= set(audit['uncovered_rule_ids'])
    assert result['checks']['partial']

@pytest.mark.parametrize('failure',('silent exception','mixed metadata','other topic','only title',
                                   'receipt denied','client assumption','missing precondition'))
def test_same_answer_with_an_exception_is_not_an_unconditional_resolution(monkeypatch,failure):
    doc,rules,cases,reply=setup_review()
    if failure=='silent exception':
        doc['clauses'][-1]['text']+='AB7 用户不接收活动推送。'
        doc['confirmed_criteria']=[dict(doc['clauses'][-1])]
    if failure=='mixed metadata':
        doc['clauses'][1]['text']=doc['clauses'][1]['text'].replace('人群规则','付费用户范围')
    if failure=='other topic':
        cases[0]['expected']='ABONE用户应能查到个人消息。'
    if failure=='only title':cases[0]['precondition']='一台其他机型'
    if failure=='missing precondition':cases[0]['precondition']=''
    if failure=='receipt denied':
        cases[0]['expected']='ABONE用户不应能查到活动消息。'
    if failure=='client assumption':
        cases[0]['expected']+='所有机型都能看到入口。'
    result,audit,_=review(monkeypatch,doc,rules,cases,reply)
    assert not audit.get('confirmed_question_links')
    assert {'P2-2','P3-2'} <= set(audit['uncovered_rule_ids'])
