import json
import sqlite3

from task_server.services import mobile_release_replay as replay


def test_notice_resumes_frozen_scope_without_resolving_or_reinstalling():
    db = sqlite3.connect(':memory:')
    replay.schema(db)
    calls = []
    def resolve():
        calls.append(1)
        return {'source_id':'a','requirement_id':'42','proof':{'kind':'release_regression'}}
    assert replay.freeze(db,'om_one','owner',resolve) == replay.freeze(db,'om_one','owner',resolve)
    assert calls == [1]


def test_rolling_rule_picks_the_latest_unique_phone_build_in_scope(monkeypatch):
    db = sqlite3.connect(':memory:')
    replay.groups.schema(db)
    rule = dict(feature='全局加载优化', story_id='300', version='2.0.6', notice_note='loading优化',
                design_smoke_case='C1', planning_version_id='912', current_node_ids=['qa'],
                latest_notice=dict(platform='android', branch='mobile/release/2.0.6', min_build=528))

    def add(mid, build, **fields):
        row = dict(message_id=mid, build=str(build), created=build * 1000, platform='android',
                   edition='phone', version='2.0.6', code='60', url='https://www.pgyer.com/demo',
                   branch='mobile/release/2.0.6', release_note='loading优化')
        replay.groups.store(db, dict(row, **fields))

    add('om_old', 527)
    add('om_first', 528)
    add('om_other', 529, release_note='多色模型')
    add('om_pad', 530, edition='tablet')
    add('om_generic', 531, release_note='2.0.6')
    add('om_wrong_version', 532, version='2.0.5')
    add('om_wrong_branch', 533, branch='mobile/feature/2.0.6')
    add('om_new', 534)
    add('om_duplicate', 534, created=534001)
    calls = []
    def advance(db, cfg, rule, row):
        calls.append(row[0])
        return 'android', 'smoke', None, 'blocked'
    monkeypatch.setattr(replay, 'advance', advance)
    replay.tick(db, {'user_id': 'owner'}, [rule])
    assert calls == ['om_new']
    add('om_conflict', 534, url='https://www.pgyer.com/other')
    replay.tick(db, {'user_id': 'owner'}, [rule])
    assert calls == ['om_new']


def test_loading_release_runs_stable_smoke_before_the_existing_timing_probe():
    from task_server.services import page_loading_probe
    from task_server.services.mobile_build_retest import DEVICES
    _, device, runner, package = DEVICES['android']
    settings = dict(app_id=package, generated_targets={'android': {'device_id':device, 'runner_id':runner}})
    scope = dict(requirement_id=page_loading_probe.REQUIREMENT, source_id='a'*64, design_id='b'*32,
                 platform='android', device=device, runner=runner, revision='c'*64,
                 identity=dict(build_id='om_loaded', environment='qa', version_name='2.0.6',
                               version_code='60', package=package))
    design = {'cases': [dict(id='C1', title='500 毫秒展示加载动画', expected='加载动画存在',
                            scripts={'android':{'ready':True}})]}
    plan = replay.loading_acceptance_plan(settings, scope, design)
    assert plan['smoke']['runtime_environment'] == 'qa'
    smoke, = plan['smoke']['cases']
    assert plan['assets'][smoke['case_id']]['design_case'] == 'overlay-smoke'
    assert plan['assets'][smoke['case_id']]['task_name'] == '全局加载优化冒烟 · 掐丝珐琅首屏'
    assert '掐丝珐琅' in plan['assets'][smoke['case_id']]['yaml_content']
    measure, = plan['remaining']
    asset = plan['assets'][measure['case_id']]
    assert asset['generated_plan'] == scope['revision']
    args = ({'app_id': package, 'selection': {**plan['smoke'], 'expected_build':plan['build']}},
            {'case_id':measure['case_id'], 'device_id':device, 'runner_id':runner, 'platform':'android',
             'target_resolution': {'target_package':package}}, asset)
    delivered = page_loading_probe.delivery(*args)['page_loading_probe']
    assert len(delivered['pages']) == 16 and delivered['threshold_ms'] == 500
    assert plan['deferred'][0]['title'] == design['cases'][0]['title']


def test_only_frozen_smoke_can_receive_installer():
    scope = dict(message_id='om_abc', platform='android', package='com.a', device='device',
                 runner='runner', revision='rev', version='2.0.5',code='59', build='522',url='https://www.pgyer.com/a')
    batch = {'selection':{'expected_build':{'build_id':'om_abc','version_name':'2.0.5','version_code':'59','package':'com.a','environment':'qa'}}}
    at = {'platform':'android','device_id':'device','runner_id':'runner','target_resolution':{'target_package':'com.a'}}
    snap={'metadata':{'design_case':'overlay-smoke','generated_plan':'rev'}}
    assert replay.install_spec(scope,batch,at,snap)['build']=='522'
    for field in ['device','revision','code']:
        try:
            replay.install_spec({**scope,field:'wrong'},batch,at,snap)
        except ValueError:
            continue
        raise AssertionError(field)


def test_gate_counts_corrected_original_ios_smoke_only_after_preinstall_error():
    from task_server.services.feishu_build_plan import _smoke_gate
    c = {'case_id':'generated-overlay-smoke-ios','revision':'r'}
    build = dict(build_id='om_abc', package='com.kfb.model', version_name='2.0.5', version_code='79')
    proof = dict(verified=True,mode='upgrade',message_id='om_abc',package='com.kfb.model',version='2.0.5',code='79',job_id='uib_a_1_2')
    base = dict(case_id=c['case_id'],case_revision='r',platform='ios',device_id='iphone',runner_id='runner',snapshot_id='s')
    bad = dict(base,attempt_no=1,job_id='uib_a_1_1',status='failed',result={'stderr':'覆盖安装阻塞：未从 Safari 地址栏核实蒲公英官方域名'})
    good = dict(base,attempt_no=2,job_id='uib_a_1_2',status='passed',result={'stdout':'WORKBENCH_OVERLAY '+json.dumps(proof)})
    batch=dict(execution_settled=True,status='passed',case_attempts=[bad,good])
    req=dict(cases=[c],expected_build=build)
    assert _smoke_gate(batch,req)=='continue'
    bad['result']['stderr']='业务断言失败'
    assert _smoke_gate(batch,req)=='smoke_blocked'


def test_retry_only_for_one_evidenced_load_failure_in_same_frozen_release():
    a = dict(status='failed',job_id='uib_a_1_1',attempt_no=1,platform='ios',case_id='case',case_revision='v',
             runner_id='r',device_id='d',snapshot_id='s', result={'stdout':'WORKBENCH_OVERLAY '+json.dumps(
             dict(verified=True,mode='upgrade',job_id='uib_a_1_1'))+'\n数据加载失败，请刷新重试'})
    b=dict(a,attempt_no=2,job_id='uib_a_1_2')
    assert replay.can_resume_smoke([a])
    assert not replay.can_resume_smoke([a,b])
    assert replay.valid_smoke_history([a,b])
    assert not replay.valid_smoke_history([a,dict(b,device_id='other')])
    assert not replay.can_resume_smoke([dict(a,result={'stdout':'数据加载失败，请刷新重试'})])


def test_rolling_rule_retries_a_moved_distribution_link_once_before_install():
    missed = dict(status='failed', job_id='batch_1_1', attempt_no=1, platform='android',
                  runner_id='r', device_id='d', case_id='case', case_revision='v', snapshot_id='s',
                  result={'stderr':'覆盖安装阻塞：分发页的 Build 与所选构建不一致'})
    assert not replay.can_resume_smoke([missed])
    assert replay.can_resume_smoke([missed], resolve_history=True)
    again = dict(missed, attempt_no=2, job_id='batch_1_2')
    assert replay.valid_smoke_history([missed, again])
    assert not replay.can_resume_smoke([missed, again], resolve_history=True)
    blocked = dict(again, result={'stderr':'覆盖安装阻塞：同一通知已有安装操作，须核对原批次回执'})
    assert not replay.can_resume_smoke([missed, blocked], resolve_history=True)
    assert replay.can_resume_smoke([missed, blocked], resolve_history=True, recovered_intent=True)
    assert replay.valid_smoke_history([missed,blocked,dict(again,attempt_no=3,job_id='batch_1_3')])
    installed = dict(again,attempt_no=3,job_id='batch_1_3',result={
        'stderr':'环境预检阻塞：当前界面不属于目标应用。业务冒烟未执行。',
        'stdout':'WORKBENCH_OVERLAY '+json.dumps(dict(verified=True,mode='upgrade',job_id='batch_1_3')),
    })
    assert replay.can_resume_smoke([missed,blocked,installed], resolve_history=True, recovered_intent=True)
    final = dict(again,attempt_no=4,job_id='batch_1_4')
    assert replay.valid_smoke_history([missed,blocked,installed,final])
    assert not replay.can_resume_smoke([missed,blocked,installed,final], resolve_history=True, recovered_intent=True)


def test_upgrade_admission_requires_owned_release_and_frozen_single_smoke(tmp_path, monkeypatch):
    from task_server.services.requirement_scripts import active_assets
    dbpath = tmp_path / 'inbox.sqlite'
    monkeypatch.setattr(replay.groups, 'DATABASE', dbpath)
    target = dict(runner_id='run', device_id='dev', platform='android')
    resolution = dict(target_package='app', platform='android')
    smoke = dict(case_id='case', revision='hash')
    asset = dict(design_case='overlay-smoke', revision='hash', platform='android', app_package='app', generated_plan='plan')
    scope = dict(message_id='om_id', revision='plan', package='app', device='dev', runner='run',
                 platform='android', version='2.0.6', code='60', build='523', url='https://www.pgyer.com/demo')
    selection = dict(app_id='app', cases=[smoke], targets=[target], expected_build=dict(build_id='om_id',
                     package='app', environment='qa', version_code='60', version_name='2.0.6'))
    with sqlite3.connect(dbpath) as db:
        replay.schema(db)
        replay.freeze(db, 'om_id', 'owner', lambda: scope)
    assert not replay.admits_version_upgrade('owner', selection, target, resolution)
    ctx = active_assets.set({'case': asset})
    try:
        assert replay.admits_version_upgrade('owner', selection, target, resolution)
        assert not replay.admits_version_upgrade('other', selection, target, resolution)
        assert not replay.admits_version_upgrade('owner', selection, dict(target, device_id='other'), resolution)
        assert not replay.admits_version_upgrade('owner', dict(selection, cases=[smoke, smoke]), target, resolution)
        assert not replay.admits_version_upgrade('owner', dict(selection, cases=[dict(smoke, revision='other')]), target, resolution)
    finally:
        active_assets.reset(ctx)


def test_explicit_p40_rerun_keeps_original_dispatch_key():
    mid='om_524'
    assert replay.release_target({},'android',mid)[0]==mid
    serial='UQG0220513008845'
    key,target=replay.release_target({'device_id':serial},'android',mid)
    assert key==mid+'@'+serial and target[1]==serial
    import pytest
    with pytest.raises(ValueError):
        replay.release_target({'device_id':serial},'ios',mid)


def test_android_retry_after_qa_navigation_requires_same_jobs_overlay(monkeypatch):
    spec = dict(build='524',message_id='om_test',version='2.0.5',code='59')
    proof = dict(spec,mode='upgrade',verified=True,job_id='batch_1_1',device='p40',package='app')
    a = dict(status='failed',platform='android', runner_id='runner',device_id='p40',case_id='case',
             case_revision='rev',snapshot_id='s',attempt_no=1,job_id='batch_1_1',target_resolution={'target_package':'app'})
    a['result'] = dict(stderr='环境预检阻塞：无法在当前应用界面定位「我的 → 设置」，请检查登录状态。业务冒烟未执行。',
                       stdout='WORKBENCH_OVERLAY '+json.dumps(proof))
    assert replay.can_resume_smoke([a])
    retry = dict(a,attempt_no=2,job_id='batch_1_2',status='blocked')
    monkeypatch.setattr(replay,'install_delivery',lambda *args:{'release_install':spec})
    check=lambda version: replay.confirms_installed_retry({'case_attempts':[a,retry]},retry,
        {'metadata':{'design_case':'overlay-smoke'}},dict(version_name=version,version_code=59))
    assert check('2.0.5') and not check('2.0.4')
    a['result']['stdout']='WORKBENCH_OVERLAY '+json.dumps(dict(proof,device='oppo'))
    assert not check('2.0.5')
