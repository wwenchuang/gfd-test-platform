"""Design delivery has its own denominator and never approves a review or execution."""
from copy import deepcopy
import pytest
from task_server.services import requirement_coverage as cv, requirement_command_jobs as jobs, requirement_design as designs

PRIOR = {"design_sync_policy": "audited_rules_95_v1"}


def sample(total=20, covered=19):
    base = dict(source='P1', subject='分组', case_ids=['C1'])
    items = [dict(base, audit_rule='P1-'+str(i+1), subject='分组条件'+str(i+1),
                  case_ids=['C1'] if i < covered else []) for i in range(total)]
    audit = dict(completed=True, skill_revision=cv.AUDIT_REVISION, rule_count=total,
                 source_review=dict(completed=True, checked=1, pending=[], added=[], links={'P1.1':['P1-1']}),
                 missing_rule_count=0, unsupported_cases={},
                 uncovered_rule_ids=[r['audit_rule'] for r in items[covered:]])
    draft = dict(cases=[dict(id='C1', title='筛选分组', source_refs=['P1'], steps=['筛选蓝色'],
                             expected='仅显示蓝色组', plan=dict(kind='manual'))],
                 checks=dict(draft_complete=True,partial=covered<total),
                 coverage=dict(requirements=[base]+items), questions=[],
                 evidence=dict(embedded_prd_audit=audit))
    return seal(draft)


def seal(draft):
    draft['evidence']['audit_sha256'] = cv.audit_fingerprint(draft)
    return draft


def summary(draft, prior=PRIOR, extra=()):
    return cv.design_sync_coverage(draft, prior, cv.review_gaps(draft)+list(extra))


@pytest.mark.parametrize('n,k,ok',[(20,19,True),(100,95,True),(524,520,True),(19,18,False),
                                   (2001,1900,False),(100,94,False),(20,20,True),(1,0,False)])
def test_exact_rule_ratio_excludes_sources_and_never_modifies_execution_gaps(n,k,ok):
    draft=sample(n,k)
    before=deepcopy(draft)
    decision=summary(draft)
    assert decision == dict(total=n,covered=k,threshold=95,met=ok,eligible=ok,
                            missing=['P1-'+str(x) for x in range(k+1,n+1)],origin='platform')
    assert len([g for g in cv.review_gaps(draft) if g['code']=='scope_uncovered'])==n-k
    assert before==draft


def test_old_rows_are_not_opted_in_by_poll_or_an_untrusted_request(tmp_path,monkeypatch):
    monkeypatch.setattr(designs,'_root',lambda: tmp_path)
    cmd=dict(project='p',app_id='app',requirement_id=42,intent='design_cases',title='筛选',status='prepare_cases',
             design_sync_policy='caller_override')
    new=jobs.enqueue('u',cmd)
    assert new['design_sync_policy']==PRIOR['design_sync_policy']
    with designs._db() as db:
        db.execute("""UPDATE requirement_commands SET result='{"status":"prd_design_coverage_pending"}' """)
    old=jobs.enqueue('u',cmd)
    assert 'design_sync_policy' not in old and not summary(sample(),old).get('eligible')
    assert 'design_sync_policy' not in jobs.enqueue('u',dict(cmd,intent='run_tests',status='prepare_and_run'))


@pytest.mark.parametrize('change',['fingerprint','duplicate','rogue_id','another_source','placeholder','lost_batch',
                                   'unverified','nonrule','question','unknown_api','unsupported','boundary',
                                   'unknown_link','no_rules','source_gap','format','unexpected','missing_receipt',
                                   'point','extra_mandatory','preaudit','duplicate_link','lost_ref','empty_expected'])
def test_other_blockers_never_waived(change):
    d=sample()
    a=d['evidence']['embedded_prd_audit']
    rows=d['coverage']['requirements']
    extra=[]
    if change=='fingerprint': d['cases'][0]['title']='改稿'
    if change=='duplicate': rows[-1]['audit_rule']='P1-1'
    if change=='rogue_id': a['uncovered_rule_ids']=['P1-999']
    if change=='another_source': rows[2]['source']='P2'
    if change=='placeholder': d['cases'][0]['expected']='符合预期'
    if change=='lost_batch': a['missing_rule_count']=1
    if change=='unverified': a['completed']=False
    if change=='nonrule': rows[0]['case_ids']=[]
    if change=='question': d['questions']=['有歧义']
    if change=='unknown_api': a['pending_api_rules']=['P1-2']
    if change=='unsupported': a['unsupported_cases']={'C1':['需修订']}
    if change=='boundary': a['boundary_gaps']={'P1-20':'缺边界'}
    if change=='unknown_link': rows[2]['case_ids']=['C1','C999']
    if change=='no_rules': rows.clear()
    if change=='source_gap': a['source_review']['pending']=['P1.2']
    if change=='format': a['format_issues']=['模型格式错误']
    if change=='unexpected': d['cases'][0]['unexpected_navigation']=True
    if change=='missing_receipt': a.pop('uncovered_rule_ids')
    if change=='point': d['checks']['uncovered_point_ids']=['T1']
    if change=='extra_mandatory': extra=[dict(code='scope_uncovered',subject='缺业务断言')]
    if change=='preaudit': d['evidence']={}
    if change=='duplicate_link': rows[2]['case_ids']=['C1','C1']
    if change=='lost_ref': d['cases'][0].pop('source_refs')
    if change=='empty_expected': d['cases'][0]['expected']=''
    if change not in ('fingerprint','preaudit'): seal(d)
    assert not (summary(d,extra=extra) or {}).get('eligible')


def test_revisions_never_claim_platform_only():
    d=sample()
    d['evidence']['revision']={'parent':'a'}
    assert summary(d)['origin']=='revision'
    d['evidence']['embedded_prd_audit']['method']='documented_steps'
    assert not summary(seal(d))['eligible']
    assert summary(d)['origin']=='documented'


from test_requirement_command_jobs import workflow
import json


@pytest.mark.parametrize('run,expected',[(False,'case_review_blocked'), (True,'prd_design_coverage_pending')])
def test_sync_never_releases_a_build_or_signs_review(workflow,run,expected):
    workflow.row['result']=json.dumps(PRIOR)
    workflow.draft.clear()
    workflow.draft.update(sample())
    if not run:
        workflow.story['current_nodes']=[{'id':'design'}]
        workflow.story['workflow_infos']={'workflow_nodes':[{'id':'review','name':'测试用例评审','owners':['qa-feishu']}]}
        workflow.cfg['mode']='development_design'
        workflow.row['intent']='design_cases'
    outcome=workflow.run()
    assert outcome['status']==expected, outcome
    if not run:
        assert outcome['design_sync_coverage']['eligible']
        assert workflow.calls==['case_link_verified']
    else:
        assert not workflow.calls


@pytest.mark.parametrize('covered,new,allow',[(19,True,True),(18,True,False),(19,False,False)])
def test_description_design_applies_same_threshold_before_write(monkeypatch,covered,new,allow):
    from task_server.services import feishu_prd_first as pilot
    title='筛选分组'
    fields={'description':'处理方案：筛选蓝色分组，核对列表提示。','wiki':'','cases':''}
    row=dict(owner='owner', story='42', result=json.dumps(dict(PRIOR if new else {},status='queued')))
    cfg=dict(project_key='project',app_id='app',acceptance_field='wiki')
    policy=dict(description_design=True,aliases=[title],design_node_id='node',design_node_name='测试用例设计',
                case_link_fields=['cases'],agiletc={'case_id':51},requirement_url='https://example.test/story')
    def fetch(*args):
        return dict(id=42,name=title,current_nodes=[dict(id='node')],
                    fields=[dict(field_key=k,field_value=v) for k,v in fields.items()])
    def sync(*args):
        writes.append('sync')
        raise ValueError('agiletc_persisted_readback_mismatch')
    writes=[]
    monkeypatch.setattr(pilot.project,'project_headers',lambda:{})
    monkeypatch.setattr(pilot.generation,'create_design',lambda *a:dict(status='design_completed',source_id='s',design_id='d'))
    monkeypatch.setattr(pilot.requirement_design,'completed_design',lambda *a:({},dict(result=sample(20,covered))))
    monkeypatch.setattr(pilot,'sync_bound_case',sync)
    result=pilot.advance_description(row,cfg,policy,story_reader=fetch)
    assert writes==(['sync'] if allow else []),result
    assert result['status']==('agiletc_design_persist_pending' if allow else 'prd_design_coverage_pending')
    if new: assert result['design_sync_coverage']['eligible'] is allow
