"""Acceptance invariants for workbench-owned mobile runs."""
import pytest
from task_server.services import mobile_qa_special as qa


def selection(**updates):
    return dict(dict(message_id='om_test',operation_id='ab'*16,device_id='phone',story_id='story',model='',mode='installed'),**updates)


def test_request_fingerprint_and_limits():
    first=selection()
    assert qa.validate(first)==first
    for bad in [dict(first,argv='other'),selection(mode='production'),selection(operation_id='x'),selection(story_id=None)]:
        with pytest.raises(ValueError):qa.validate(bad)


def test_only_this_users_immutable_submission(tmp_path,monkeypatch):
    monkeypatch.setattr(qa,'_path',lambda:tmp_path/'runs.sqlite3')
    r=selection()
    with qa._db() as db:
        qa._insert(db,'owner',r,{'device_name':'P40','batches':[]})
    with qa._db() as db:
        assert qa._prior(db,'owner',r)
        assert not qa._prior(db,'another',r)
        with pytest.raises(ValueError):qa._prior(db,'owner',dict(r,model='EP7'))
        with pytest.raises(ValueError):qa._insert(db,'another',selection(operation_id='cd'*16),{})


def test_qualification_requires_exact_target_and_code():
    row={'platform':'android','version':'2.0.8','code':'61'}
    target={'ok':True,'target_package':'com.kfb.model','device_snapshot':{'app_versions':[dict(installed=True,package='com.kfb.model',version_name='2.0.8',version_code=61)]}}
    assert qa._installed(target,row,'com.kfb.model')
    assert not qa._installed(target,row,'com.kfb.3d')
    assert not qa._installed(target,dict(row,code='62'),'com.kfb.model')
    assert not qa._installed({'ok':False},row,'com.kfb.model')


def test_holds_followup_and_returns_to_original():
    run=dict(restore='production',phase='smoke',cases=['a','b'])
    assert qa._next(run,False)=='restore'
    assert qa._next(run,True)=='remaining'
    assert qa._next(dict(run,phase='remaining'),True)=='restore'
    assert qa._next(dict(run,phase='restore'),False)=='done'
    assert qa._next(dict(run,restore='qa'),False)=='done'
    assert qa._next(dict(run,restore='qa',cases=['a']),True)=='done'


def stage(mode='installed', model='EPONE', number=1):
    req = selection(mode=mode,story_id='7170255146' if model else '7170091271',model=model,device_id=qa.ret.P40[1])
    row = dict(message_id=req['message_id'],version='2.0.8',code='61',build='543',
               platform='android',url='https://www.pgyer.com/test')
    return dict(request=req,owner='user',notice=row,runner=qa.ret.P40[2],package=qa.APP,
                id=str(number),source={'source_id':'src','design_id':'d'},phase='smoke',batches=[],
                cases=qa.scenarios.cases_for(req['story_id'],'android',model))


def evidence(run, result='passed', stdout='环境预检：当前正式，目标测试', err=''):
    case=dict(case_id='frozen',revision='abc')
    attempt=dict(case_id='frozen',case_revision='abc',status=result,attempt_no=1,device_id=qa.ret.P40[1],
                 runner_id=run['runner'],job_id='test',result=dict(stdout=stdout,stderr=err))
    return dict(case_attempts=[attempt],status=result,execution_settled=True,selection=dict(cases=[case]))


def test_runs_remain_owned_and_use_separate_environment_proofs(tmp_path, monkeypatch):
    monkeypatch.setattr(qa.designs, '_root',lambda:tmp_path)
    first,second=stage(),stage(number=2)
    a,assets=qa._plan(first)
    assert qa._plan(first)==(a,assets)
    assert a['notifications']=={'enabled':False} and a['runtime_environment']=='qa'
    assert a['targets']==[dict(platform='android',device_id=qa.ret.P40[1],runner_id=qa.ret.P40[2])]
    assert next(iter(qa._plan(second)[1].values()))['source_id']!=next(iter(assets.values()))['source_id']


def test_full_flow_keeps_failures_after_recovery(tmp_path,monkeypatch):
    monkeypatch.setattr(qa.designs,'_root',lambda:tmp_path)
    run=stage(model='')
    qa._settled(run,evidence(run))
    assert run['phase']=='remaining'
    request,_=qa._plan(run)
    assert len(request['cases'])==3 and request['runtime_environment']=='qa'
    qa._settled(run,evidence(run,'failed'))
    assert run['status']=='restoring' and qa._plan(run)[0]['runtime_environment']=='production'
    qa._settled(run,evidence(run,stdout='切换后已关闭并重启 App，回读环境为正式'))
    assert run['status']=='failed'


def test_no_guessing_or_restoring_to_an_unconfirmed_environment():
    run=stage()
    qa._settled(run,evidence(run,stdout='no receipt'))
    assert run['status']=='restore_failed'
    run=stage()
    qa._settled(run,evidence(run,stdout='环境预检：当前网页预发布，目标测试'))
    assert run['restore']=='h5_pre'
    qa._settled(run,evidence(run,stdout='错误：回读环境为网页预发布'))
    assert run['status']=='restore_failed'


def test_no_false_pass_when_model_unavailable_or_no_overlay_receipt():
    for run in [stage(),stage(mode='overlay')]:
        status='failed' if run['request']['mode']=='installed' else 'passed'
        qa._settled(run,evidence(run,status,stdout='环境预检：当前测试，目标测试',err='测试前提必须满足'))
        assert run['status']=='blocked'


def test_current_feishu_source_and_matching_owner_only(tmp_path,monkeypatch):
    monkeypatch.setattr(qa.designs,'_root',lambda:tmp_path)
    with qa.designs._db() as db:
        meta=qa._json(dict(requirement_ref=dict(app_id=qa.APP,source='feishu-project:key',requirement_id='1')))
        db.execute("INSERT INTO sources VALUES('owner','s',?,0)",(meta,))
        db.execute("INSERT INTO designs VALUES('d','owner','s','q','completed',0,1,'{}',NULL)")
    assert qa._source('owner','1')==dict(source_id='s',design_id='d')
    with pytest.raises(ValueError):qa._source('other','1')
    with pytest.raises(ValueError):qa._source('owner','2')


def test_special_install_cannot_hide_formal_smoke_or_defect_build(tmp_path, monkeypatch):
    import sqlite3
    import json
    from task_server.services import mobile_defect_retest, mobile_release_replay
    monkeypatch.setattr(qa.designs, '_root', lambda: tmp_path)
    monkeypatch.setattr(qa.groups, 'DATABASE', tmp_path / 'mobile.db')
    run = stage(mode='overlay')
    story = run['request']['story_id']
    formal = dict(run['notice'], requirement_id=story, device=run['request']['device_id'])
    with sqlite3.connect(qa.groups.DATABASE) as db:
        mobile_release_replay.schema(db)
        db.execute("INSERT INTO mobile_release_runs(message_id,owner,scope,smoke) VALUES(?,?,?,?)",
                   ('formal', run['owner'], json.dumps(formal), 'formal_smoke'))
    qa._plan(run)
    with sqlite3.connect(qa.groups.DATABASE) as db:
        rows = db.execute("""SELECT smoke FROM mobile_release_runs WHERE owner=?
          AND json_extract(scope,'$.requirement_id')=? AND json_extract(scope,'$.platform')=?
          AND json_extract(scope,'$.version')=? AND json_extract(scope,'$.build')=?
          AND json_extract(scope,'$.device')=? ORDER BY rowid DESC""",
          (run['owner'],story,'android','2.0.8','543',formal['device'])).fetchall()
        assert rows == [('formal_smoke',)]
        assert mobile_defect_retest._fix(db,run['owner'],story,'android',542,None)[1] == 'formal_smoke'
        saved = db.execute("SELECT scope FROM mobile_release_runs WHERE message_id LIKE 'workbench-special:%'").fetchone()
        assert json.loads(saved[0])['requirement_ids'] == [story]


@pytest.mark.parametrize('tail', ['已核验当前环境为测试', '切换后已关闭并重启 App，回读环境为网页预发布',
                                   '已核验当前环境为未知', '环境预检：当前正式，目标测试'])
def test_restore_cannot_pass_with_conflicting_readback(tail):
    run = stage()
    qa._settled(run, evidence(run))
    qa._settled(run, evidence(run, stdout='切换后已关闭并重启 App，回读环境为正式\n'+tail))
    assert run['status'] == 'restore_failed'


def test_public_restore_link_never_labels_unverified_receipt_as_passed():
    run = dict(stage(), status='restore_failed', detail='环境未核实', device_name='test',
               batches=[dict(label='冒烟',status='passed',id='a'),dict(label='恢复环境',status='passed',id='r')])
    shown = qa._public(run)['batches']
    assert shown[0]['status']=='passed'
    assert shown[1]['status']=='restore_failed' and shown[1]['id']=='r'
    assert run['batches'][1]['status']=='passed'


def test_reused_batch_key_does_not_authorize_another_build(tmp_path,monkeypatch):
    monkeypatch.setattr(qa.designs, '_root', lambda: tmp_path)
    run=stage()
    class Store:
        def find_idempotent(self,*args):
            return dict(ui_batch_id='different', request_hash='0'*64)
    monkeypatch.setattr(qa.execution,'UiExecutionStore',Store)
    monkeypatch.setattr(qa.contract,'require_ui_actor',lambda *a,**kw:dict(user_id=run['owner']))
    monkeypatch.setattr(qa.execution,'get_ui_batch',lambda *a:pytest.fail('wrong request accepted'))
    with pytest.raises(ValueError, match='批次'):
        qa._advance(run,{})


def test_recover_original_batch_after_worker_stop_before_saving_receipt(tmp_path,monkeypatch):
    monkeypatch.setattr(qa.designs,'_root',lambda:tmp_path)
    run = stage()
    frozen,_ = qa._plan(run)
    digest = qa.execution._request_hash(qa.execution._normalize_request(frozen))
    batch = dict(evidence(run), ui_batch_id='same', owner_user_id=run['owner'], execution_settled=False)
    class Store:
        def find_idempotent(self,*args):
            return dict(ui_batch_id='same',request_hash=digest)
    monkeypatch.setattr(qa.execution,'UiExecutionStore',Store)
    monkeypatch.setattr(qa.contract,'require_ui_actor',lambda *a,**kw:dict(user_id=run['owner']))
    monkeypatch.setattr(qa.execution,'get_ui_batch',lambda *a:batch)
    monkeypatch.setattr(qa.execution,'create_ui_batch',lambda *a:pytest.fail('duplicate submit'))
    qa._advance(run,{})
    assert run['request_hashes']=={'smoke':digest}
    monkeypatch.setattr(qa,'_plan',lambda *a:pytest.fail('unnecessary rebuild'))
    batch['execution_settled']=True
    qa._advance(run,{})
    assert len(run['batches'])==1 and run['status']=='restoring'
    receipt = evidence(run,stdout='环境预检：当前测试，目标正式\n切换后已关闭并重启 App，回读环境为正式')
    qa._settled(run,receipt)
    assert run['status']=='passed'


@pytest.mark.parametrize('error, verdict',[
    ('Assertion failed: 测试前提必须满足。当前设备型号错误','blocked'),
    ('Error: Assertion failed: 测试前提必须满足。设备未绑定','blocked'),
    ('验证通过 测试前提必须满足。\nAssertion failed: 双列卡片无作者','failed')])
def test_only_failed_prerequisite_from_real_midscene_output_blocks_business_test(error, verdict):
    run = stage()
    qa._settled(run,evidence(run,'failed',stdout='环境预检：当前测试，目标测试\n'+error))
    assert run['status']==verdict
