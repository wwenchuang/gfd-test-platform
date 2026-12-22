"""Malformed point expectations must not destroy an unrelated, reviewable draft."""
import pytest
from copy import deepcopy
from test_design_local_source_isolation import RULE, draft, execute
from task_server.services import requirement_design_model as m

FIX = {"expectations": {"T2": {"expected":"详情页显示二级入口", "rule_ids":["P6-1"]}}}


@pytest.mark.parametrize('broken',[None,'','   ',['some'], {'field':'x'}, 3, 'm'*2001])
def test_only_bad_expectation_rechecked_in_own_batch(monkeypatch,broken):
    src=draft(['P6'])
    src['points'][1]['expected']=broken
    gaps=[]
    corrected,calls,repairs=execute(monkeypatch,[src,FIX],gaps=gaps)
    assert not gaps and len(calls)==2 and repairs[-1]['corrected_points']==1
    assert list(calls[1][0]['points_to_verify'])==['T2']
    assert corrected['points'][0]==src['points'][0] and corrected['cases']==src['cases']
    assert corrected['points'][1]==dict(src['points'][1],expected='详情页显示二级入口')
    m._validated_draft(corrected,{'P6':{}})


@pytest.mark.parametrize('problem',['extra','wrong','other_rule','other_source','reference_only','empty','timeout',
                                    'invalid','duplicate','truncated','missing','not_object','wrong_type'])
def test_rejected_repair_preserves_valid_points_and_stops_partial_coverage(monkeypatch,problem):
    src=draft(['P6'])
    src['points'][1].pop('expected')
    src['cases'].append(dict(src['cases'][1],id='C3',point_ids=['T1','T2']))
    reply=deepcopy(FIX)
    part=reply['expectations']['T2']
    if problem=='extra':reply['cases']=[]
    if problem=='wrong':reply['expectations']['T1']=part
    if problem=='other_rule':part['rule_ids']=['P6-2']
    if problem=='other_source':part['rule_ids']=['P7-1']
    if problem=='reference_only':part['rule_ids']=['P6']
    if problem=='empty':part['expected']=' '
    if problem=='invalid':part['expected']=['bad']
    if problem=='duplicate':part['rule_ids']*=2
    if problem=='truncated':reply=m._ResponseTooLong('invalid_model_response')
    if problem=='timeout':reply=ValueError('model_timeout')
    if problem=='missing':reply['expectations']={}
    if problem=='not_object':reply=None
    if problem=='wrong_type':reply['expectations']['T2']='text'
    gaps=[]
    more=dict(RULE,id='P7-1',source='P7')
    out,calls,repairs=execute(monkeypatch,[src,reply],rules=[RULE,more],gaps=gaps)
    assert len(calls)==2 and not repairs[-1]['accepted']
    assert out==dict(points=src['points'][:1],cases=src['cases'][:1],questions=[])
    assert gaps[0][0]=='invalid_expected' and 'T2' in gaps[0][1] and '2 条' in gaps[0][1]
    assert 'P6' in gaps[0][1]
    m._validated_draft(out,{'P6':{}})


def test_recheck_cannot_invent_point_source_or_use_other_batch(monkeypatch):
    src=draft(['P7'])
    src['points'][1]['expected']=None
    gaps=[]
    out,calls,_=execute(monkeypatch,[src],gaps=gaps)
    assert len(calls)==1 and out['cases']==src['cases'][:1] and gaps


def test_unrecoverable_when_all_cases_invalid(monkeypatch):
    src=draft(['P6'])
    src['points'][0]['expected']=None
    src['points'][1]['expected']=None
    with pytest.raises(ValueError,match='invalid_expected'):
        execute(monkeypatch,[src,{}],gaps=[])


def test_strict_validation_remains_strict_for_normal_and_manual_drafts():
    src=draft(['P6'])
    src['points'][1]['expected']=None
    with pytest.raises(ValueError,match='invalid_expected'):
        m._validated_draft(src,{'P6':{}})


def test_valid_and_missing_from_different_batches_share_no_point_ids(monkeypatch):
    first=draft(['P6'])
    second=draft(['P7'])
    second['points'][0]['refs']=['P7']
    second['points'][1]['expected']=''
    second['cases'][0]['expected']='显示其他状态'
    second['cases'][1]['expected']='显示另一个状态'
    rules=[dict(RULE,id='P6-'+str(i)) for i in range(1,19)]+[dict(RULE,id='P7-1',source='P7')]
    response={'expectations':{'T2':{'expected':'另一个状态可见','rule_ids':['P7-1']}}}
    gaps=[]
    out,calls,_=execute(monkeypatch,[first,second,response],rules=rules,gaps=gaps)
    assert not gaps and len(calls)==3
    assert calls[-1][0]['points_to_verify']['T2']['allowed_rule_ids']==['P7-1']
    assert [p['id'] for p in out['points']]==['T1','T2','Batch2T1','Batch2T2']
    assert out['points'][1]==first['points'][1]
    assert out['points'][-1]['expected']=='另一个状态可见'
    m._validated_draft(out,{'P6':{},'P7':{}})


def test_field_retry_does_not_loop_or_override_already_retried_batch(monkeypatch):
    src=draft(['P6'])
    src['points'][1]['expected']=None
    gaps=[]
    out,calls,_=execute(monkeypatch,[{}, src],gaps=gaps)
    assert len(calls)==2 and gaps and out['points']==src['points'][:1]


def test_partial_repair_is_not_whole_batch_success(monkeypatch):
    src=draft(['P6'])
    for p in src['points']:p['expected']=''
    reply=deepcopy(FIX)
    reply['expectations']['T1']=None
    gaps=[]
    out,_,repairs=execute(monkeypatch,[src,reply],gaps=gaps)
    assert not repairs[-1]['accepted'] and repairs[-1]['pending_points']==1
    assert out['cases']==src['cases'][1:] and 'T1' in gaps[0][1]
