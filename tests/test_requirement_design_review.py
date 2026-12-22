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
