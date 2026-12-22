"""Offline cross-checks for a third story, without a bespoke phone scenario."""
import hashlib
import json
import sqlite3

import pytest
from task_server.services import mobile_qa_special as qa, requirement_scripts as scripts
from task_server.services import requirement_command_jobs as jobs, requirement_intake as intake, feishu_build_plan as bp

STORY = '900019'
MID = 'om_1234567809'
OWNER = 'alice'
PROJECT = 'demo'


def case(p, cid, label):
    expected = label + '页面显示本月积分记录'
    row = dict(id=cid, title='查看'+label, precondition='已登录', steps=['点击「'+label+'」'], expected=expected,
               plan=dict(kind='ui', platforms=[p]), source_refs=['P1'], point_ids=['T1'])
    row['scripts'] = {p:scripts.prepare(dict(row, navigation={p:[dict(label=label, visible=expected)]}), qa.APP, p)}
    assert row['scripts'][p]['ready']
    return row


@pytest.fixture
def seed(tmp_path, monkeypatch):
    monkeypatch.setattr(qa.designs, '_root', lambda:tmp_path)
    monkeypatch.setattr(qa.groups, 'DATABASE', tmp_path/'builds.sqlite3')
    monkeypatch.setattr(qa, 'current_actor', lambda:dict(username=OWNER,user_id=OWNER))
    monkeypatch.setattr(qa.contract, 'require_ui_actor', lambda *a, **kw:dict(user_id=OWNER,permissions=['ui.view','ui.execute']))
    monkeypatch.setattr(qa.designs, 'authorized', lambda owner, username: owner == username == OWNER)
    monkeypatch.setattr(qa, '_ready', lambda *a:True)
    monkeypatch.setattr(qa, 'start_worker', lambda:None)
    policy_path = tmp_path/'policy.json'
    policy_path.write_text(json.dumps({PROJECT:{STORY:dict(planning_version_id='99',required_platforms=['ios','android'])}}))
    monkeypatch.setenv('MIDSCENE_REQUIREMENT_COMMAND_POLICY', str(policy_path))
    def build(platform='android'):
        _, phone, runner, pkg = qa._target({'platform':platform})
        config = dict(app_id=qa.APP, project_key=PROJECT, work_item_type_key='story', user_id=OWNER, username=OWNER,
                      mode='qa_build_smoke',build_source='packaging_hook',qa_packages={platform:pkg},
                      acceptance_field='body',search_group={'search_params':['qa']},
                      generated_targets={platform:dict(device_id=phone,runner_id=runner)})
        path = tmp_path/'config.json'
        path.write_text(json.dumps([config]))
        monkeypatch.setenv('MIDSCENE_FEISHU_REQUIREMENT_CONFIG', str(path))
        with sqlite3.connect(qa.groups.DATABASE) as db:
            qa.groups.schema(db)
            qa.groups.store(db,dict(message_id=MID,version='2.0.8',platform=platform,build='333',code='808',
                                    url='https://www.pgyer.com/test',created=1))
        ref = dict(source='feishu-project:'+PROJECT,requirement_id=STORY,app_id=qa.APP,revision='revA')
        meta = dict(requirement_ref=ref,app=qa.APP,title='个人积分明细展示',version='revA',
                    clauses=[dict(id='P1',text='从活动规则和积分明细分别核对本月积分记录')],prototypes=[])
        sid = qa.designs._store(OWNER,meta,{})
        items = [case(platform,'C1','活动规则'),case(platform,'C2','积分明细'),
                 dict(id='M1',plan=dict(kind='manual',platforms=[platform]),title='人工核实积分到账')]
        draft = dict(cases=items,checks=dict(draft_complete=True, partial=False,uncovered_point_ids=[],
                    unreferenced_source_ids=[],cases_without_plan=[]),questions=[],
                    coverage=dict(requirements=[dict(source='P1',case_ids=['C1','C2'])]))
        receipt = dict(status='completed',design_node='completed',review_node='completed',
                       material_revision=ref['revision'],planning_version_ids=['99'],
                       design=dict(status='design_completed',source_id=sid,design_id='d'*32),
                       agiletc_url='http://qa-agiletc.gongfudou.com/caseManager/1/44/undefined/0')
        with intake._db() as db:
            jobs._schema(db)
            db.execute("INSERT INTO requirement_stage_progress VALUES (?,?,?,?,?,?,?,?,?,?)",(
                OWNER,ref['source'],qa.APP,STORY,'development_design',meta['title'],'revA','design_completed',sid,2))
            db.execute("INSERT INTO designs VALUES (?,?,?,?,?,?,?,?,NULL)",(
                'd'*32,OWNER,sid,'request','completed',1,2,json.dumps(draft)))
            db.execute("INSERT INTO requirement_commands VALUES (?,?,?,?,?,?,?)",(
                'c'*64,OWNER,json.dumps([PROJECT,qa.APP]),STORY,'design_cases',json.dumps(receipt),jobs.TERMINAL_DUE))
        bp.record_build(config,dict(project_key=PROJECT,requirement_id=STORY,revision='revA',source_id=sid,
                                    platform=platform,environment='qa',build_id=MID,package=pkg,
                                    version_name='2.0.8',version_code='808',build_sequence=333))
        return dict(message_id=MID,story_id=STORY,device_id=phone,model='',mode='overlay',operation_id='a'*32)
    return build


def reviewed():
    return [s for s in qa.read(MID)['stories'] if s['story_id']==STORY]


@pytest.mark.parametrize('p',['android','ios'])
def test_third_story_review_to_smoke_remaining_restore_retry(seed,p):
    request=seed(p)
    item,=reviewed()
    assert item['case_titles']==['查看活动规则','查看积分明细'] and item['deferred_count']==1
    assert 'yaml_content' not in str(item)
    request['review_revision']=item['review_revision']
    response=qa.submit(request)
    assert response['runs'][0]['status']=='queued'
    assert qa.submit(request)['runs']==response['runs']
    with qa._db() as db:
        run=json.loads(db.execute('SELECT payload FROM runs').fetchone()[0])
    assert [c['id'] for c in run['cases']]==['C1','C2']
    assert run['source']['review_revision']==item['review_revision']
    for phase, expected in [('smoke','overlay-smoke'),('remaining','C2'),('restore','restore')]:
        run.update(phase=phase,restore='production')
        selection,assets=qa._plan(run)
        assert len(assets)==1 and next(iter(assets.values()))['design_case']==expected
        assert selection['runtime_environment']==('production' if phase=='restore' else 'qa')
        assert selection['notifications']=={'enabled':False}
        assert selection['targets'][0]['device_id']==request['device_id']
    assert response['runs'][0]['deferred_count']==1


@pytest.mark.parametrize('problem',[
    'approval','receipt','revision','source','environment','package','app','story','platform','build','owner',
    'sequence','version','stale','revoked','redesign','ambiguous','changed_policy','read_only','role','cross_project',
    'draft','no_checks','missing_ref','mixed_steps','unsafe','tampered','mismatch','branch','manual_only',
])
def test_never_fall_back_to_a_draft_or_another_story(seed,problem,monkeypatch,tmp_path):
    request=seed()
    with qa.designs._db() as db:
        raw=json.loads(db.execute('SELECT result FROM requirement_commands').fetchone()[0])
        draft=json.loads(db.execute('SELECT result FROM designs').fetchone()[0])
        material=json.loads(db.execute('SELECT material FROM feishu_qa_builds').fetchone()[0])
        if problem=='approval': raw['review_node']='waiting'
        if problem=='receipt': raw.pop('agiletc_url')
        if problem=='revision': raw['material_revision']='prior'
        if problem=='source': material['source_id']='b'*64
        if problem=='environment': material['environment']='production'
        if problem=='package': material['package']='another.app'
        if problem=='app': db.execute("UPDATE feishu_qa_builds SET app_id='other'")
        if problem=='story': material['requirement_id']='16'
        if problem=='platform': material['platform']='ios'
        if problem=='build': material['build_id']='om_other'
        if problem=='owner': db.execute("UPDATE designs SET owner='other'")
        if problem=='sequence': material['build_sequence']=332
        if problem=='version': raw['selection']=dict(planning_version_id='98')
        if problem=='stale': raw['material_refresh']=dict(status='draft_ready')
        if problem=='revoked': db.execute("UPDATE requirement_stage_progress SET status='source_unavailable'")
        if problem=='redesign': db.execute("INSERT INTO designs SELECT 'new',owner,source,'q2',status,4,5,result,error FROM designs")
        if problem=='ambiguous':
            db.execute("INSERT INTO requirement_commands SELECT 'other',owner,config_key,story,intent,result,due FROM requirement_commands")
        if problem=='changed_policy': (tmp_path/'policy.json').write_text('{}')
        if problem=='read_only':
            monkeypatch.setattr(qa.contract,'require_ui_actor',lambda *a,**kw:dict(user_id=OWNER,permissions=['ui.view']))
        if problem=='role': monkeypatch.setattr(qa.designs,'authorized',lambda *a:False)
        if problem=='cross_project': db.execute("UPDATE requirement_commands SET config_key='[\"other\", \"com.kfb.model\"]'")
        if problem=='draft': draft['checks']['partial']=True
        if problem=='no_checks': draft['checks']={}
        if problem=='missing_ref': draft['cases'][0]['source_refs']=['P999']
        if problem=='mixed_steps': draft['cases'][0]['steps']=['点击「我的」']
        if problem=='unsafe': draft['cases'][0]=case('android','C1','一键打印')
        if problem=='tampered': draft['cases'][0]['scripts']['android']['revision']='0'*64
        if problem=='mismatch':
            script=draft['cases'][0]['scripts']['android']
            text=script['yaml_content']+'\n# extra'
            script.update(yaml_content=text,revision=hashlib.sha256(text.encode()).hexdigest())
        if problem=='branch':
            with sqlite3.connect(qa.groups.DATABASE) as builds:
                builds.execute("UPDATE mobile_notice_details SET branch='mobile/release/2.1.0'")
        if problem=='manual_only':
            for c in draft['cases']: c['plan']['kind']='manual'
        db.execute('UPDATE requirement_commands SET result=?',(json.dumps(raw),))
        db.execute('UPDATE feishu_qa_builds SET material=?',(json.dumps(material),))
        db.execute('UPDATE designs SET result=?',(json.dumps(draft),))
    assert reviewed()==[]
    assert len(qa.read(MID)['stories'])==2
    with pytest.raises(ValueError):
        qa.submit(dict(request,review_revision='f'*64))


def test_recheck_before_first_dispatch_and_after_smoke(seed,monkeypatch):
    request=seed()
    item,=reviewed()
    request['review_revision']=item['review_revision']
    qa.submit(request)
    with qa._db() as db:
        run=json.loads(db.execute('SELECT payload FROM runs').fetchone()[0])
    with qa.designs._db() as db:
        db.execute('DELETE FROM requirement_commands')
    with pytest.raises(ValueError,match='评审'):
        qa.submit(dict(request,operation_id='b'*32))
    assert qa.submit(request)['runs'][0]['id']==run['id']
    monkeypatch.setattr(qa.execution,'UiExecutionStore',lambda:type('Store',(),{'find_idempotent':lambda *a:None})())
    monkeypatch.setattr(qa,'_ready',lambda *a:pytest.fail('should stop before device preflight'))
    for phase in ('smoke','remaining'):
        with pytest.raises(ValueError,match='评审'):
            qa._advance(dict(run,phase=phase),dict(username=OWNER))


def test_only_opaque_reviewed_revision_accepted(seed):
    request=seed()
    item,=reviewed()
    for extras in ({},{'review_revision':'c'*64},{'review_revision':item['review_revision'],'model':'EP7'},
                   {'review_revision':item['review_revision'],'yaml_content':'custom'}):
        with pytest.raises(ValueError):
            qa.submit(dict(request,**extras))
    with qa._db() as db:
        assert db.execute('SELECT COUNT(*) FROM runs').fetchone()[0]==0


@pytest.mark.parametrize('bad', ['malformed', 'write_button', 'pilot', 'address', 'platform'])
def test_bad_asset_cannot_break_existing_template_access(seed,bad,tmp_path):
    seed()
    with qa.designs._db() as db:
        draft=json.loads(db.execute('SELECT result FROM designs').fetchone()[0])
        if bad=='malformed':
            draft['cases'][0]['scripts']['android']['yaml_content']='[{'
        if bad=='write_button':
            draft['cases'][0]=case('android','C1','移除记录')
        if bad=='pilot':
            rule=dict(planning_version_id='99',required_platforms=['android'],joint_api={'pilot_design_id':'a'})
            (tmp_path/'policy.json').write_text(json.dumps({PROJECT:{STORY:rule}}))
        if bad=='address':
            policy=json.loads((tmp_path/'config.json').read_text())
            policy[0]['generated_targets']['android']['runner_id']='another'
            (tmp_path/'config.json').write_text(json.dumps(policy))
        if bad=='platform':
            rule=dict(planning_version_id='99',required_platforms=['ios'])
            (tmp_path/'policy.json').write_text(json.dumps({PROJECT:{STORY:rule}}))
        db.execute('UPDATE designs SET result=?',(json.dumps(draft),))
    assert qa.read(MID)['stories']==qa.scenarios.catalog()


@pytest.mark.parametrize('missing', ['none','job_id','attempt','revision','extra'])
def test_offline_advance_recovers_and_refuses_missing_follow_up_receipt(seed,monkeypatch,missing):
    req=seed()
    item,=reviewed()
    qa.submit(dict(req,review_revision=item['review_revision'],mode='installed'))
    with qa._db() as db:
        run=json.loads(db.execute('SELECT payload FROM runs').fetchone()[0])
    events=[]
    def preflight(actor,request):
        assert scripts.active_assets.get() and request['notifications']=={'enabled':False}
        events.append('preflight')
        return {'ready':True}
    def create(actor,request,key):
        phase=run['phase']
        target=request['targets'][0]
        cid=request['cases'][0]
        events.append((phase,request['runtime_environment']))
        log='环境预检：当前正式，目标测试\n切换后已关闭并重启 App，回读环境为测试'
        if phase=='restore':
            log='环境预检：当前测试，目标正式\n切换后已关闭并重启 App，回读环境为正式'
        a=dict(target,attempt_no=1,case_revision=cid['revision'],case_id=cid['case_id'],
               job_id='local',status='passed',result=dict(stdout=log))
        attempts=[a]
        if phase=='remaining':
            if missing=='job_id': a.pop('job_id')
            if missing=='attempt': attempts=[]
            if missing=='revision': a['case_revision']='f'*64
            if missing=='extra': attempts.append(a.copy())
        return dict(owner_user_id=OWNER,ui_batch_id='local-'+phase,selection=request,status='passed',
                    execution_settled=True,case_attempts=attempts)
    monkeypatch.setattr(qa.execution,'UiExecutionStore',lambda:type('Store',(),{'find_idempotent':lambda *a:None})())
    monkeypatch.setattr(qa.execution,'preflight_ui_batch',preflight)
    monkeypatch.setattr(qa.execution,'create_ui_batch',create)
    for phase in ('smoke','remaining','restore'):
        assert run['phase']==phase
        if phase=='restore':
            with qa.designs._db() as db:
                db.execute('DELETE FROM requirement_commands')
        qa._advance(run,dict(username=OWNER))
        assert not scripts.active_assets.get()
    assert events==['preflight',('smoke','qa'),'preflight',('remaining','qa'),'preflight',('restore','production')]
    assert run['status']==('passed' if missing=='none' else 'blocked')
    assert '已回读原环境' in run['detail']
    if missing!='none':
        assert qa._public(run)['batches'][1]['status']=='blocked'


def test_remaining_batches_are_distinct_and_stop_on_missing_evidence(seed,monkeypatch):
    req=seed()
    item,=reviewed()
    qa.submit(dict(req,review_revision=item['review_revision'],mode='installed'))
    with qa._db() as db:
        run=json.loads(db.execute('SELECT payload FROM runs').fetchone()[0])
    # Simulate the queue's capacity boundary with two one-case pages.
    monkeypatch.setattr(qa,'REMAINING_CAPACITY',1,raising=False)
    run['cases'].append(dict(run['cases'][-1],id='C3'))
    run.update(phase='remaining',restore='qa')
    page,_=qa._plan(run)
    assert len(page['cases'])==1 and 'C2' in page['cases'][0]['case_id']
    attempt=dict(page['targets'][0],case_id=page['cases'][0]['case_id'],case_revision=page['cases'][0]['revision'],
                 job_id='j',attempt_no=1,status='passed',result={})
    first=qa._phase_key(run)
    qa._settled(run,dict(selection=page,case_attempts=[attempt],status='passed'))
    assert run['phase']=='remaining' and qa._phase_key(run)!=first
    tail,_=qa._plan(run)
    assert len(tail['cases'])==1 and 'C3' in tail['cases'][0]['case_id']
    qa._settled(run,dict(selection=tail,case_attempts=[attempt],status='passed'))
    assert run['status']=='blocked'


def test_legacy_notice_identity_unchanged_on_branch_warning(seed):
    seed()
    frozen=qa._notice(MID)
    with sqlite3.connect(qa.groups.DATABASE) as db:
        db.execute("UPDATE mobile_notice_details SET branch='mobile/release/2.1.0'")
    assert qa._notice(MID)==frozen
    assert reviewed()==[]


def test_notice_details_must_belong_to_the_same_build(seed):
    seed()
    with sqlite3.connect(qa.groups.DATABASE) as db:
        db.execute("UPDATE mobile_notice_details SET code='999'")
    assert reviewed()==[]


def test_in_flight_design_not_a_reviewed_scope(seed):
    seed()
    with qa.designs._db() as db:
        db.execute('UPDATE requirement_commands SET due=0')
    assert reviewed()==[]


@pytest.mark.parametrize('damaged',['material','receipt'])
def test_corrupt_sibling_does_not_hide_a_verified_scope(seed,tmp_path,damaged):
    seed()
    config=json.loads((tmp_path/'policy.json').read_text())
    config[PROJECT]['100010']=config[PROJECT][STORY]
    (tmp_path/'policy.json').write_text(json.dumps(config))
    with qa.designs._db() as db:
        db.execute("""INSERT INTO requirement_stage_progress
            SELECT owner,source,app_id,'100010',stage,title,revision,status,design_source,changed
            FROM requirement_stage_progress""")
        db.execute("""INSERT INTO feishu_qa_builds
            SELECT owner,app_id,project,'100010',revision,platform,build_id,
            json_set(material,'$.requirement_id','100010') FROM feishu_qa_builds""")
        db.execute("""INSERT INTO requirement_commands
            SELECT 'sibling',owner,config_key,'100010',intent,result,due FROM requirement_commands""")
        if damaged=='material':
            db.execute("UPDATE feishu_qa_builds SET material='{' WHERE item='100010'")
        else:
            db.execute("UPDATE requirement_commands SET result='{' WHERE story='100010'")
    assert [item['story_id'] for item in qa.read(MID)['stories'] if item.get('review_revision')]==[STORY]


@pytest.mark.parametrize('fault', ['duplicate_job', 'empty_job', 'extra_selection', 'changed_selection', 'none'])
def test_distinct_jobs_and_original_plan_are_required_even_if_summary_is_green(seed, fault):
    req=seed()
    item,=reviewed()
    qa.submit(dict(req,review_revision=item['review_revision'],mode='installed'))
    with qa._db() as db:
        run=json.loads(db.execute('SELECT payload FROM runs').fetchone()[0])
    run['cases'].append(dict(run['cases'][-1],id='C3'))
    run.update(phase='remaining',restore='qa')
    page,_=qa._plan(run)
    if fault=='changed_selection':
        page['cases'][1]['revision']='0'*64
    attempts=[dict(page['targets'][0],case_id=c['case_id'],case_revision=c['revision'],
                   job_id='runner-'+str(i),attempt_no=1,status='passed',result={})
              for i,c in enumerate(page['cases'])]
    if fault=='duplicate_job':
        attempts[1]['job_id']=attempts[0]['job_id']
    if fault=='empty_job':
        attempts[1]['job_id']=' '
    if fault=='extra_selection':
        page['cases'].append(page['cases'][0])
    qa._settled(run,dict(selection=page,case_attempts=attempts,status='passed'))
    assert run['status']==('passed' if fault=='none' else 'blocked')
    if fault!='none':
        assert '凭证不完整' in run['detail']
