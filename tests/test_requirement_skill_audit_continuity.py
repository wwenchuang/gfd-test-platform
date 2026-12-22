"""Continuity between the model audit, stored draft, human review and smoke reuse."""
import hashlib
import json
import sqlite3
from copy import deepcopy

import pytest
import test_requirement_skill_stability as sample
from task_server.services import (requirement_coverage as coverage, requirement_design_model as model,
                                  requirement_design_review as review, requirement_design as designs,
                                  requirement_scripts as scripts, ui_execution_store as store)


def generated(monkeypatch, tmp_path, issues=(), *, unlinked=False, calendar=False):
    data = sample.source(tmp_path)
    inventory = sample.inventory()
    case = sample.draft()
    if calendar:
        data['clauses'][0]['text'] = '笔记保留一个月以上'
        data['material_scope'] = 'refreshed'
        inventory['sources'][0]['rules'] = ['笔记保留一个月以上']
        case['cases'][0]['expected'] = '笔记保留至少30天'
    mapping = {'P1-1': ['C1']}
    if unlinked:
        inventory['sources'][0]['rules'].append('取消后回到列表')
        mapping['P1-2'] = []
    objections = {'C1': list(issues)} if issues else {}
    sample.reply(monkeypatch, inventory, case, dict(coverage=mapping, unsupported=objections), TimeoutError())
    return data, model.generate(data, tmp_path)


def decide(source, design, *, count=None):
    decisions = {}
    for item in list(review.findings(design))[:count]:
        decisions[item['id']] = review.validate_finding(design, source, item['id'], 'P1',
            source['clauses'][0]['text'], '人工已核对这一条业务条件及预期')
    return {'coverage_review': {'run':'run', 'findings': decisions}}


def test_human_review_can_recover_only_an_originally_audited_match(monkeypatch, tmp_path):
    source, design = generated(monkeypatch, tmp_path, ('扣分条件待核实','账户余额变化待核实'))
    original = deepcopy(design)
    assert sample.blockers(design)
    receipt = decide(source, design)
    assert review.apply_decisions(design, 'stale', receipt) is design
    partial = review.apply_decisions(design,'run',decide(source, design, count=1))
    assert sample.blockers(partial) and len(list(review.findings(partial))) == 1
    checked = review.apply_decisions(design, 'run', receipt)
    assert not sample.blockers(checked)
    assert checked['coverage']['requirements'][-1]['case_ids'] == ['C1']
    assert checked['evidence']['embedded_prd_audit']['unsupported_cases'] == {}
    assert checked['evidence']['embedded_prd_audit']['uncovered_rule_ids'] == []
    assert design == original
    assert review.apply_decisions(checked, 'run', receipt) == checked


def test_human_explanation_cannot_create_missing_or_calendar_coverage(monkeypatch, tmp_path):
    source, design = generated(monkeypatch, tmp_path, ('原文未定义扣分',), unlinked=True)
    checked = review.apply_decisions(design, 'run', decide(source, design))
    assert [r['case_ids'] for r in checked['coverage']['requirements'] if r.get('audit_rule')] == [['C1'],[]]
    assert sample.blockers(checked)
    source, design = generated(monkeypatch, tmp_path, ('期限待确认',), calendar=True)
    checked = review.apply_decisions(design, 'run', decide(source, design))
    assert sample.blockers(checked)


@pytest.mark.parametrize('field',['steps','expected','precondition','source_refs','api_scenarios',
                                  'rule','evidence','subject','case_ids','bad_clause','missing_audit'])
def test_readback_does_not_reuse_an_audit_after_an_input_changes(monkeypatch, tmp_path,field):
    _, result = generated(monkeypatch,tmp_path)
    result = json.loads(json.dumps(result))
    assert not sample.blockers(result)
    row = result['coverage']['requirements'][-1]
    if field=='rule':
        row['audit_rule']='P1-20'
    elif field=='subject':
        row['subject']='其他要求'
    elif field=='case_ids':
        row['case_ids']=['C1','C8']
    elif field=='missing_audit':
        del result['evidence']['embedded_prd_audit']
    elif field=='bad_clause':
        result['evidence']['source_manifest']['P1']['sha256']='0'*64
    elif field=='evidence':
        result['evidence']['embedded_prd_audit']['source_review'].update(checked=1,links={'P1.1':['P1-1']})
    else:
        result['cases'][0][field] = ['P1','P2'] if field=='source_refs' else ['other']
    assert sample.blockers(result)


@pytest.mark.parametrize('mode',['empty','excerpt','clause','changed_case','changed_source'])
def test_unbound_decision_cannot_clear_an_objection(monkeypatch,tmp_path,mode):
    source, design=generated(monkeypatch,tmp_path, ('条件待核对',))
    if mode=='changed_source':
        source['clauses'][0]['text']='未经复核的新条款'
        with pytest.raises(ValueError):
            decide(source,design)
        return
    receipt=decide(source,design)
    record=next(iter(receipt['coverage_review']['findings'].values()))
    if mode=='empty':
        record.clear()
    elif mode=='changed_case':
        design['cases'][0]['expected']='已改为扣除积分'
    else:
        record[mode]='changed'
    checked=review.apply_decisions(design,'run',receipt)
    assert sample.blockers(checked) and list(review.findings(checked))


@pytest.mark.parametrize('match,plain_api', [(True, False), (False, False), (False, True)])
def test_historical_navigation_must_not_erase_embedded_rules(monkeypatch,tmp_path,match,plain_api):
    data=sample.source(tmp_path)
    data.update(id='f'*64,requirement_ref={'source':'workbench'})
    draft=sample.draft()
    draft['cases'][0].update(title='兑换入口冒烟', plan=dict(kind='ui',platforms=['android'],evidence='账户变动',prerequisites=[]))
    data.pop('requirement_ref')
    sample.reply(monkeypatch,sample.inventory(),draft,dict(coverage={'P1-1':['C1']},unsupported={}))
    result=model.generate(data,tmp_path)
    if plain_api:
        from test_requirement_skill_api_outcomes import check
        data['clauses'][0]['text'] = '发放失败，积分明细无扣款'
        draft['cases'][0]['api_scenarios'] = [check('积分明细无扣款')]
        draft['cases'].append(dict(sample.draft()['cases'][0], id='C2', title='兑换详情'))
        sample.reply(monkeypatch, draft, TimeoutError(), TimeoutError())
        result = model.generate(data, tmp_path)
        assert 'embedded_prd_audit' not in result['evidence']
    data['requirement_ref']={'source':'workbench'}
    initial=deepcopy(result)
    previous=deepcopy(result['cases'][0])
    if plain_api:
        previous.pop('api_scenarios')
    if not match:
        previous.update(expected='完全不同的预期')
    script='aiTap: 兑换'
    revision=hashlib.sha256(script.encode()).hexdigest()
    previous['scripts']={plat:dict(ready=True,yaml_content=script,revision=revision) for plat in ['android','ios']}
    history=tmp_path/'history.db'
    with sqlite3.connect(history) as db:
        db.executescript('CREATE TABLE batches(ui_batch_id,owner_user_id,app_id,status,created_ns);'
                         'CREATE TABLE case_attempts(ui_batch_id,case_id,platform,case_revision,status,attempt_no);'
                         "INSERT INTO batches VALUES('batch','qa','app','passed',1);")
        for plat in ('android','ios'):
            db.execute("INSERT INTO case_attempts VALUES('batch',?,?,?,'passed',1)",
                       ('req-'+data['id'][:24]+'-C1-'+plat,plat,revision))
    conn=sqlite3.connect(':memory:')
    conn.row_factory=sqlite3.Row
    conn.execute('CREATE TABLE designs(owner, source, status, result, finished)')
    conn.execute("INSERT INTO designs VALUES('qa',?,'completed',?,2)", (data['id'],json.dumps(dict(cases=[previous]))))
    monkeypatch.setattr(designs,'_db',lambda:conn)
    monkeypatch.setattr(store,'default_db_path',lambda:history)
    scripts.recover_passed_smoke('qa',data,result)
    conn.close()
    assert result['coverage']==initial['coverage'] and result['points']==initial['points']
    assert not sample.blockers(result)
    if match:
        assert set(result['cases'][0]['scripts'])=={'android'}
    else:
        assert result==initial


@pytest.mark.parametrize('links', [['C1', 'C2'], ['C2']])
def test_other_valid_case_cannot_hide_a_conflicting_limit(monkeypatch, tmp_path, links):
    clause = '笔记保留一个月以上'
    src = sample.source(tmp_path, text=clause)
    src.update(material_scope='refreshed')
    draft = sample.draft(expected='笔记必须保留至少30天')
    draft['cases'].append(dict(draft['cases'][0], id='C2', title='临界日', expected=clause))
    sample.reply(monkeypatch, dict(sources=[dict(id='P1', kind='text', rules=[clause])]), draft,
                 dict(coverage={'P1-1': links}, unsupported={}), TimeoutError())
    design = model.generate(src, tmp_path)
    checked = review.apply_decisions(design, 'run', decide(src, design))
    assert sample.blockers(checked)
    assert not list(review.findings(design))
    assert checked['evidence']['embedded_prd_audit']['unsupported_cases'].keys() == {'C1'}
    assert [r['case_ids'] for r in checked['coverage']['requirements'] if r.get('audit_rule')] == [['C2']]
