"""Relations must stay local to the batch even when the model confuses ID types."""
from copy import deepcopy
import pytest
from test_requirement_scoped_recheck import batches, generate, draft
from task_server.services import requirement_design_model as m


def test_repeated_case_point_does_not_pay_for_a_full_rewrite(monkeypatch):
    incoming = draft(['P1'])
    incoming['cases'][0]['point_ids']=['T1','T1']
    calls=batches(monkeypatch, incoming)
    result=generate([])
    assert result['cases'][0]['point_ids']==['T1']
    assert len(calls)==1
    with pytest.raises(ValueError,match='invalid_point_ids'):
        m._validated_draft(dict(result, cases=[dict(result['cases'][0], point_ids=['T1','T1'])]),{'P1':{}})


def broken():
    first = draft(['P1'])
    first['points'].append(dict(first['points'][0], id='T2', title='查看余额', refs=['V1']))
    first['cases'].append(dict(first['cases'][0], id='C2', title='查看余额', expected='余额显示', point_ids=['V1']))
    return first


def test_repair_case_points_only_not_a_complete_rewrite(monkeypatch):
    incoming=broken()
    expected=deepcopy(incoming)
    expected['cases'][1]['point_ids']=['T2']
    calls=batches(monkeypatch,incoming,dict(case_points={'C2':['T2']}))
    log=[]
    assert generate(log)==expected
    assert len(calls)==2 and list(calls[1]['case_points'])==['C2']
    assert 'draft' not in calls[1] and 'C1' not in calls[1]['cases_to_verify']
    assert log[-1]['corrected_cases']==1 and log[-1]['request_id']=='req2'


@pytest.mark.parametrize('answer',[{}, {'C2':[]},{'C2':['P1']},{'C2':['T3']},{'C2':['Batch1T2']},
                                    {'C1':['T1'],'C2':['T2']},{'C2':'T2'},{'C2':['T2','T2']}])
def test_missing_or_foreign_case_binding_never_passes(monkeypatch,answer):
    incoming=broken()
    original=deepcopy(incoming)
    calls=batches(monkeypatch,incoming,dict(case_points=answer))
    with pytest.raises(ValueError,match='invalid_point_ids'):
        generate([])
    assert incoming==original and len(calls)==2


def test_single_targeted_read_for_both_errors_with_atomic_validation(monkeypatch):
    incoming=broken()
    incoming['points'][0]['refs']=['P999']
    original=deepcopy(incoming)
    calls=batches(monkeypatch,incoming,dict(point_sources={'T1':['P1']},case_points={'C2':['T999']}))
    with pytest.raises(ValueError,match='invalid_point_ids'):
        generate([])
    assert incoming==original and len(calls)==2
    assert set(calls[-1]['point_sources'])=={'T1'} and set(calls[-1]['case_points'])=={'C2'}


def test_repair_refuses_to_mutate_a_business_assertion(monkeypatch):
    calls=batches(monkeypatch,broken(),dict(case_points={'C2':['T2']},expected='任意'))
    with pytest.raises(ValueError,match='invalid_point_ids'):
        generate([])
    assert len(calls)==2


@pytest.mark.parametrize('failure',[False,True])
def test_distinguish_source_and_coverage_review_failures(monkeypatch,tmp_path,failure):
    import test_requirement_skill_source_reconcile as f
    record = dict(sources=[dict(id='P1',kind='text',rules=[f.FIRST])])
    last = ValueError('model_timeout') if failure else f.last_audit('P1-1')
    f.sample.reply(monkeypatch,record,{},f.sample.draft(),last)
    result=m.generate(f.reviewed(tmp_path),tmp_path)
    audit=result['evidence']['embedded_prd_audit']
    assert not audit['completed'] and not audit['source_review']['completed']
    assert audit['reason']=='incomplete_source_review'
    assert audit['rule_review_completed'] is (not failure)
    assert audit.get('rule_review_reason')==('model_timeout' if failure else None)
    assert not f.coverage.audit_complete(result)
    assert f.coverage.audit_fingerprint(result)==result['evidence']['audit_sha256']
