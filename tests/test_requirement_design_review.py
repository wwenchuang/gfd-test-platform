from contextlib import contextmanager
import json
import sqlite3

import pytest

from task_server.services import requirement_command_jobs as jobs, requirement_design_review as review


def sample_design():
    return {
        'cases': [{'id': 'C1', 'title': '只允许企业账号导出', 'source_refs': ['P1']}],
        'checks': {'draft_complete': True, 'partial': True, 'unreferenced_source_ids': [], 'uncovered_point_ids': []},
        'coverage': {'requirements': [
            {'source': 'P1', 'subject': '仅企业账号可导出', 'case_ids': ['C1']},
            {'source': 'P1', 'subject': '误称来源没有定义账号限制', 'audit_case': 'C1', 'case_ids': []},
            {'source': 'P1', 'subject': '超时后可以重新尝试', 'audit_rule': 'P1-2', 'case_ids': []},
        ]},
    }


SOURCE = {'requirement_ref': {'requirement_id': '17'}, 'clauses': [{'id': 'P1', 'text': '仅企业账号可导出。等待超时后可以重试。'}]}


def test_only_the_cited_audit_finding_is_cleared_for_same_run():
    initial = sample_design()
    finding, = review.findings(initial)
    data = review.validate_finding(initial, SOURCE, finding['id'], 'P1', '仅企业账号可导出。', '结果与账号范围一致')
    receipt = {'coverage_review': {'run': 'run', 'findings': {finding['id']: data}}}
    assert review.apply_decisions(initial, 'other', receipt) is initial
    reviewed = review.apply_decisions(initial, 'run', receipt)
    assert list(review.findings(reviewed)) == []
    assert len(list(review.findings(initial))) == 1
    assert reviewed['checks']['partial']
    assert reviewed['coverage']['requirements'][-1]['audit_rule'] == 'P1-2'
    with pytest.raises(ValueError, match='未在所选材料'):
        review.validate_finding(initial, SOURCE, finding['id'], 'P1', '所有账号可导出。', '说明')
    with pytest.raises(ValueError, match='来源已变化'):
        review.validate_finding(initial, SOURCE, finding['id'], 'P2', '仅企业账号可导出。', '说明')


def test_workbench_saves_review_for_owned_active_draft(monkeypatch, tmp_path):
    @contextmanager
    def db():
        with sqlite3.connect(tmp_path/'workbench.db') as con:
            con.row_factory = sqlite3.Row
            yield con

    monkeypatch.setattr(jobs.designs, '_db', db)
    monkeypatch.setattr(jobs.designs, '_source', lambda con, owner, sid: (owner, SOURCE))
    initial = sample_design()
    finding, = review.findings(initial)
    state = {'status': 'prd_design_coverage_pending', 'updated_at': 100,
             'design': {'design_id': 'active-run', 'source_id': 'material'},
             'selection': {'version_case_design': True}}
    with db() as con:
        jobs._schema(con)
        con.execute("CREATE TABLE designs (id TEXT, source TEXT, owner TEXT, status TEXT, result TEXT)")
        con.execute("INSERT INTO designs VALUES (?, ?, ?, ?, ?)", ('active-run','material','qa','completed',json.dumps(initial)))
        con.execute("INSERT INTO requirement_commands VALUES (?, ?, ?, ?, ?, ?, ?)",
                    ('job','qa','[]','17','design_cases',json.dumps(state),400))
    arguments = ('job', 'active-run', finding['id'], 'P1', '仅企业账号可导出。', '预期与规则一致')
    with pytest.raises(jobs.designs.Missing):
        jobs.save_coverage_review('someone-else', *arguments)
    with pytest.raises(ValueError, match='草稿或流程已变化'):
        jobs.save_coverage_review('qa', 'job', 'stale', *arguments[2:])
    with pytest.raises(ValueError, match='未在所选材料'):
        jobs.save_coverage_review('qa', *arguments[:4], '伪造证据', arguments[-1])
    result = jobs.save_coverage_review('qa', *arguments)
    assert result['status'] == 'prd_design_rechecking'
    assert result['coverage_review']['findings'][finding['id']]['reviewer'] == 'qa'
    with db() as con:
        assert con.execute("SELECT due FROM requirement_commands").fetchone()[0] == 0


@pytest.mark.parametrize('mode', ['recover', 'isolate', 'duplicate', 'regression', 'unchanged', 'timeout', 'conflict'])
def test_revision_rechecks_each_rule_and_only_promotes_strict_gains(monkeypatch, mode):
    from copy import deepcopy
    from task_server.services import requirement_design_revision as revision

    source = dict(title='分组', app='test', version='1', prototypes=[],
                  clauses=[dict(id='P1', text='点击蓝色分组后只显示蓝色。点击绿色分组后只显示绿色。')])
    manifest = {'P1': dict(kind='clause', sha256='a'*64)}
    case = dict(id='C1', title='蓝色分组', point_ids=['T1'], precondition='已有两种颜色',
                steps=['点击蓝色分组'], expected='只显示蓝色', self_score='自评满分')
    rules = [dict(id=f'P1-{i}', source='P1', text=f'选择{color}后只显示{color}', self_score='自评满分')
             for i, color in enumerate(('蓝色', '绿色'), 1)]
    proposal = dict(parent='b'*32, parent_digest='c'*64, rules=rules, references=[],
                    source_review=dict(links={'P1.1':['P1-1'], 'P1.2':['P1-2']}, added=[]),
                    draft=dict(points=[dict(id='T1', title=case['title'], refs=['P1'], expected=case['expected'])],
                               cases=[case], questions=[]))
    original = deepcopy(proposal)
    calls = []

    def call(_, blocks, *, system_prompt):
        body = json.loads(blocks[-1]['text'])
        calls.append(body)
        if 'required_rules' in body:
            assert [r['id'] for r in body['required_rules']] == ['P1-2']
            fix = dict(rule_ids=['P1-2'], replaces=[], title='绿色分组', precondition='已有两种颜色',
                       steps=['点击绿色分组'], expected='只显示绿色', evidence='筛选后截图')
            if mode == 'duplicate':
                fix.update(steps=case['steps'], expected=case['expected'])
            bad = dict(fix, rule_ids=['P99-1'], title='无效关联')
            return dict(checks=[bad, fix] if mode == 'isolate' else [fix], questions=[]), {}, 'fix'
        assert '独立审核' in system_prompt and '自评满分' not in blocks[-1]['text']
        if mode == 'recover' and len(calls) == 1:
            links = {'P1-1':['C1'], 'P1-2':['C999']}
        elif mode == 'recover' and len(calls) == 2:
            assert list(body['review_template']['coverage']) == ['P1-2']
            links = {'P1-2':[]}
        elif len(calls) == 1:
            links = {'P1-1':['C1'], 'P1-2':[]}
        else:
            assert set(body['review_template']['coverage']) == {'P1-1', 'P1-2'}
            if mode == 'timeout':
                raise TimeoutError()
            links = {'P1-1':[] if mode == 'regression' else ['C1'],
                     'P1-2':[] if mode == 'unchanged' else ['RepairC1']}
        issues = {'C1':['新增无依据主张']} if mode == 'conflict' and len(calls)>1 else {}
        return dict(coverage=links, unsupported=issues), {}, 'audit'

    monkeypatch.setattr(revision.model, '_call', call)
    result = revision.compile_review(source, proposal, [dict(type='text', text=json.dumps(source))],
                                     manifest, 'd'*64)
    assert original == proposal
    evidence = result['evidence']
    assert evidence['audit_sha256'] == revision.coverage.audit_fingerprint(result)
    if mode == 'isolate':
        assert evidence['repairs'][0]['rejected_checks'] == 1
    accepted = mode in ('recover', 'isolate')
    assert evidence['repairs'][-1]['accepted'] is accepted
    assert [c['title'] for c in result['cases']] == (['蓝色分组', '绿色分组'] if accepted else ['蓝色分组'])
    assert evidence['embedded_prd_audit']['uncovered_rule_ids'] == ([] if accepted else ['P1-2'])


def test_rule_evidence_is_source_bound_and_hides_private_fields():
    from test_design_sync_threshold import sample, seal
    draft = sample(3, 1)
    audit = draft['evidence']['embedded_prd_audit']
    audit.update(suspended_links={'P1-2':['C1']}, boundary_gaps={'P1-2':'内部异议'},
                 pending_api_rules=['P1-3'])
    audit['source_review'].update(checked=2, links={'P1.1':['P1-1'], 'P1.2':['P1-2', 'P1-3']})
    rows = review.rule_evidence(seal(draft))
    assert rows[0] == dict(rule='P1-1', source='P1', cases=['C1'], locations=['P1.1'], objections=[])
    assert rows[1]['locations'] == ['P1.2'] and set(rows[1]['objections']) == {'boundary', 'disputed'}
    assert rows[2]['objections'] == ['api']
    assert '内部异议' not in str(rows) and '筛选蓝色' not in str(rows)
    draft['cases'][0]['expected'] = '修改过的结果'
    assert all(not row['cases'] and row['objections'] == ['incomplete'] for row in review.rule_evidence(draft))
    assert review.rule_evidence(sample_design()) == []
