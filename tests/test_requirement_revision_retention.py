from copy import deepcopy
import json
import pytest

from task_server.services import requirement_focused_retry as focus, requirement_design_model as model


def example():
    row=dict(id='A1',title='当前值',precondition='已连接',expected='显示当前值',
             steps=['查询并检查显示'],point_ids=['T1'],
             plan=dict(kind='manual',evidence='截图',platforms=['android','ios'],prerequisites=[]),
             api_scenarios=[dict(kind='consistency',source_ref='P1',title='获取值',
                                 steps=['对照查询返回'],precondition='已连接',expected='数据与界面值一致')])
    point=dict(id='T1',title=row['title'],expected=row['expected'],refs=['P1'])
    draft=dict(cases=[row],points=[point],questions=['是否允许离线刷新？'])
    update=dict(precondition='设备在线且已绑定',steps=['点刷新并对照设备实际值'],expected='显示与设备相同的数值',
                evidence='界面及查询结果',api=[dict(steps=['读取设备并核对查询结果'],expected='返回数据和设备读数一致')])
    return draft,update


def test_patch_keeps_platforms_api_and_all_open_questions():
    draft,update=example()
    old=deepcopy(draft)
    revised,changes=focus.apply_corrections(draft,{'A1':update},{'A1':['缺少对照步骤']})
    assert old==draft and len(changes)==1
    case,=revised['cases']
    assert case['id']!='A1' and case['point_ids']==['T1']
    assert case['expected']==revised['points'][0]['expected']==update['expected']
    assert case['plan']['platforms']==['android','ios'] and revised['questions']==draft['questions']
    api,=case['api_scenarios']
    assert api['source_ref']=='P1' and api['kind']=='consistency'
    assert api['expected']==update['api'][0]['expected']
    assert model._validated_draft(revised,{'P1'})['cases'][0]['expected']==update['expected']


@pytest.mark.parametrize('bad',[
    {'api':[]},{'api':[dict(steps=['读取'],expected='HTTP 200')]},
    {'api':[dict(steps=['读取'],expected='显示当前值',source_ref='P2')]},
    {'expected':''},{'steps':[]},{'platforms':['ios']},{'source_refs':['P3']},
    {'scripts':[]},{'id':'A2'},{'questions':[]},{'coverage':'99%'}])
def test_failed_api_change_retains_the_entire_original(bad):
    draft,update=example()
    revised,records=focus.apply_corrections(draft,{'A1':dict(update,**bad)},{'A1':['核对读数']})
    assert draft==revised and not records


def test_cannot_amend_accepted_case_or_move_a_shared_point():
    draft,update=example()
    assert focus.apply_corrections(draft,{'A1':update},{'X':['异议']})==(draft,{})
    draft['cases'].append(dict(draft['cases'][0],id='A2',title='另一条'))
    assert focus.apply_corrections(draft,{'A1':update},{'A1':['异议']})==(draft,{})


def test_no_op_keeps_objection():
    draft,update=example()
    c=draft['cases'][0]
    update.update(steps=c['steps'],expected=c['expected'],precondition=c['precondition'],
                  api=[{k:v for k,v in c['api_scenarios'][0].items() if k in ('steps','expected')}])
    assert focus.apply_corrections(draft,{'A1':update},{'A1':['异议']})==(draft,{})


def test_merged_case_correction_must_preserve_read_claims(monkeypatch):
    draft,update=example()
    orig=deepcopy(draft)
    scenario=draft['cases'][0]['api_scenarios'][0]
    claims={('A1',model._json(scenario)):{'P1-2'}}
    audit=dict(unsupported_cases={'A1':['应逐项对照设备值']})
    inputs=[dict(type='text',text=model._json(dict(clauses=[dict(id='P1',text='读取当前设备值')])))]
    def call(*a,**k):
        return dict(corrections=dict(A1=update)),{},'request1'
    monkeypatch.setattr(model,'_call',call)
    log=[]
    result=focus.correct_integrated('test',inputs,[],draft,audit,log,dict(claims=claims))
    case=result['cases'][0]
    assert draft==orig and case['id']!='A1' and log[0]['revisions']=={'A1':case['id']}
    assert claims[(case['id'],model._json(case['api_scenarios'][0]))]=={'P1-2'}
    assert audit['unsupported_cases']=={'A1':['应逐项对照设备值']}


def _revision_context():
    question = '首次连接成功是否保存记录？'
    note = 'P1 视觉还原待核实'
    text = '首次连接成功后保存记录'
    doc = dict(clauses=[dict(id='P1', text=text+'。')], operator_decisions=[])
    content = [dict(type='text', text=model._json(doc))]
    rules = [dict(id='P1-1', source='P1', text=text+'。')]
    draft, _ = example()
    draft['questions'] = [question, note]
    original = model._validated_draft(draft, {'P1'})
    original['coverage'] = dict(requirements=[dict(source='P1', audit_rule='P1-1', case_ids=['A1'])])
    original['cases'][0]['source_refs'] = ['P1']
    candidate = deepcopy(original)
    candidate['cases'][0].update(title=text, precondition='新设备', steps=['完成首次连接并查看记录'], expected=text)
    candidate['questions'] = [note, 'P2 解除绑定时是否保存记录？']
    return content, rules, original, candidate, dict(completed=True, unsupported_cases={})


@pytest.mark.parametrize('reuse', [False, True])
@pytest.mark.parametrize('failure', [None, 'replay', 'timeout', 'wrong_case'])
def test_focused_revision_requires_two_new_concordant_proofs(monkeypatch, reuse, failure):
    content, rules, original, candidate, audit = _revision_context()
    question, note = original['questions']
    prior = dict(calls=1, pending=['Q1'])
    snapshot = deepcopy((original, prior, candidate))
    requests = []

    def reply(engine, blocks, *, system_prompt):
        payload = json.loads(blocks[-1]['text'])
        assert payload['questions'] == {'Q1': question}
        assert set(payload['cases']) == {'A1'}
        expected, = payload['cases']['A1']['expected']
        requests.append(payload)
        n = len(requests)
        if failure == 'timeout' and n == 2:
            raise TimeoutError()
        cid = 'A9' if failure == 'wrong_case' and n == 2 else 'A1'
        row = ['answered', 'P1.1', cid, 1, expected]
        if reuse:
            row = ['answered', ['P1-1'], ['P1.1'], cid, 1, expected, '首次连接成功后保存记录']
        return dict(reviews={'Q1': row}), {}, 'same' if failure == 'replay' else f'req{n}'

    monkeypatch.setattr(model, '_call', reply)
    budget = dict(targeted=True, reuse_verified=reuse, used=4, limit=10)
    token = model._RUN_BUDGET.set(budget)
    try:
        log = model._review_revision_questions('fixture', content, rules, original, prior, candidate, audit,
                                               protected=[note], reserve=4, allow_calls=True)
    finally:
        model._RUN_BUDGET.reset(token)
    assert len(requests) == 2 and budget['used'] == 6
    assert (original, prior, dict(candidate, questions=snapshot[2]['questions'])) == snapshot
    assert log['previous'] == prior and log['pending_questions'] == candidate['questions']
    assert candidate['questions'] == ([question] if failure else []) + snapshot[2]['questions']
    assert log['revision_review']['resolved'] == ([] if failure else ['Q1'])


@pytest.mark.parametrize('reason', ['same', 'unlinked', 'disputed', 'reserve', 'regressed', 'unrelated'])
def test_unchanged_or_ineligible_repair_never_consumes_budget(monkeypatch, reason):
    content, rules, original, candidate, audit = _revision_context()
    question, note = original['questions']
    old, = original['cases']
    vote = dict(case='A1', **{k:old[k] for k in ('steps','expected','precondition')})
    prior = dict(evidence_review=dict(questions=[
        dict(status='resolved', text=question, votes=[vote, deepcopy(vote)])]))
    original['questions'] = [note]
    if reason in ('same', 'unlinked', 'disputed'):
        candidate['cases'] = deepcopy(original['cases'])
    if reason == 'unlinked':
        candidate['coverage']['requirements'][0]['case_ids'] = []
    if reason == 'disputed':
        audit['unsupported_cases'] = {'A1': ['没有原文依据']}
    if reason == 'unrelated':
        prior = {}
    monkeypatch.setattr(model, '_call', lambda *a, **k: pytest.fail('unexpected review'))
    budget = dict(targeted=True, reuse_verified=True, used=5 if reason=='reserve' else 0, limit=10)
    token = model._RUN_BUDGET.set(budget)
    try:
        log = model._review_revision_questions('fixture', content, rules, original, prior, candidate, audit,
                                               protected=[note], reserve=4, allow_calls=reason!='regressed')
    finally:
        model._RUN_BUDGET.reset(token)
    if reason in ('same', 'unrelated'):
        assert question not in candidate['questions'] and log is prior
    else:
        assert question in candidate['questions'] and log['reopened'] == [question]
        assert not model._repair_verdict(audit, model._design_coverage_gaps(original),
                                         model._design_coverage_gaps(candidate))['accepted']


@pytest.mark.parametrize('used,replay,expected_calls,accepted', [
    (19, False, 7, True), (19, True, 7, False), (30, False, 5, False)])
def test_only_adopt_fully_reaudited_repairs(monkeypatch, tmp_path, used, replay, expected_calls, accepted):
    from task_server.services import requirement_coverage as c, ui_case_draft_service as u, requirement_mobile_retry as retry, requirement_design_model as model
    source=dict(title='首次连接',app='app',version='v',requirement_ref={'requirement_id':'123'},
                 material_scope='refreshed',source_type='excerpt',prototypes=[],clauses=[
                     dict(id='P1',text='设备首次连接成功后，自动保存本次连接记录。')])
    rule=dict(id='P1-1',source='P1',text='设备首次连接成功后，自动保存本次连接记录。',domain='app')
    review=dict(completed=False,checked=1,pending=['P1.1'],links={},added=[],issues={'P1.1':'invalid_reference'})
    audit=dict(source_review=review,completed=False,reason='incomplete_source_review',rule_count=1,
                unsupported_cases={},skill_revision=c.AUDIT_REVISION)
    prev=dict(evidence=dict(model_calls=dict(limit=40,used=used,remaining=40-used),input_sha256=model._input(source,None)[2],
                 embedded_prd_audit=audit,prompt_version=model.PROMPT_VERSION),cases=[],
                 coverage={'requirements':[dict(audit_rule=rule['id'],source='P1',text=rule['text'])]})
    prev['evidence']['audit_sha256']=c.audit_fingerprint(prev)
    calls=[]
    def ask(engine,blocks,system_prompt):
        d=json.loads(blocks[-1]['text'])
        calls.append(d)
        if 'excerpts' in d and 'reply_template' in d:
            return {'links':{'P1.1':['P1-1']}},{},'a'
        if 'required_reads' in d:
            return dict(questions=[],checks=[dict(rule_ids=['P1-1'],platforms=['ios','android'],title='首次连接',
                steps=['完成设备首次连接'],precondition='新设备',expected='设备首次连接成功',evidence='截图')]),{},'b'
        if 'review_template' in d:
            updated = any('required_rules' in p for p in calls)
            return dict(coverage={k:['RepairC1'] if updated else [] for k in d['review_template']['coverage']},unsupported={}),{},'c'
        if 'required_rules' in d:
            return dict(questions=['首次连接成功是否保存记录？'],checks=[dict(rule_ids=['P1-1'],replaces=[],title='连接记录',
                steps=['完成首次连接并查看记录'],precondition='新设备',expected='设备首次连接成功后，自动保存本次连接记录',evidence='截图')]),{},'d'
        if 'questions' in d and 'cases' in d:
            cid,=d['cases']
            expected,=d['cases'][cid]['expected']
            return dict(reviews=dict(Q1=['answered','P1.1',cid,1,expected])),{},'repeat' if replay else 'q'+str(len(calls))
        raise AssertionError(list(d))
    checkpoint=dict(rules=[rule],result=prev,confirmations=['按正文核对记录'],targeted=True,approved_limit=40,previous_limit=40)
    monkeypatch.setattr(u, '_top3_examples', lambda *a: [])
    monkeypatch.setattr(model, 'dashscope_text_model', lambda: 'fixture')
    monkeypatch.setattr(model, '_call', ask)
    r = retry.continue_design(source, tmp_path, checkpoint, max_model_calls=40)
    evidence = r['evidence']
    assert evidence['model_calls']['used'] == used + expected_calls
    assert len(calls) == expected_calls and 'review_template' in calls[4]
    assert evidence['repairs'][-1]['accepted'] is accepted
    if accepted:
        assert c.audit_complete(r) and not r['questions']
        proof = evidence['question_review']['revision_review']
        assert proof['resolved'] == ['Q1'] and proof['calls'] == 2
        assert r['cases'][-1]['id'] == proof['questions'][0]['votes'][0]['case'] == 'RepairC1'
    else:
        assert evidence['embedded_prd_audit']['uncovered_rule_ids'] == ['P1-1']
        assert [case['id'] for case in r['cases']] == ['C1']
        assert 'revision_review' not in evidence['question_review']
