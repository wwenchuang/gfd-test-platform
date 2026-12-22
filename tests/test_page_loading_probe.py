import pytest

from task_server.services import page_loading_probe as probe


def test_registered_devices_and_versions():
    def resolution(platform, version):
        package = probe.DEVICES[platform][3]
        return dict(ok=True, target_package=package, device_snapshot={'app_versions': [
            dict(installed=True, package=package, version_name=version, version_code='60')]})
    assert probe.installed_build('android', resolution('android','2.0.6'))['version_name'] == '2.0.6'
    assert probe.installed_build('ios', resolution('ios','2.0.5'))['version_name'] == '2.0.5'
    with pytest.raises(ValueError):
        probe.installed_build('android', resolution('android','2.0.5'))
    with pytest.raises(ValueError):
        probe.installed_build('ios', resolution('android','2.0.6'))


def test_job_probe_contract_is_bound_to_qa_device_and_version():
    os = 'ios'
    _, device, runner, package = probe.DEVICES[os]
    build = dict(environment='qa',package=package,version_name='2.0.5',version_code='58',build_id='installed-58')
    target = dict(platform=os, device_id=device, runner_id=runner)
    plan = probe.make_plan('a'*64, 'b'*32, target, build)
    asset = next(iter(plan['assets'].values()))
    batch = dict(app_id=probe.APP, selection=dict(expected_build=build,runtime_environment='qa'))
    attempt = dict(target, case_id=asset['case_id'], target_resolution=dict(target_package=package))
    data = probe.delivery(batch, attempt, asset)
    assert data['page_loading_probe']['pages'] == list(probe.PAGES)
    assert len(probe.PAGES) == len(set(probe.PAGES)) == 16
    assert data['page_loading_probe']['threshold_ms'] == 500
    assert data['page_loading_probe']['comparison_only'] is True
    for change in [dict(platform='android'), dict(device_id='other'),dict(runner_id='other')]:
        with pytest.raises(ValueError):
            probe.delivery(batch,dict(attempt,**change),asset)
    batch['selection']['runtime_environment']='production'
    with pytest.raises(ValueError):
        probe.delivery(batch,attempt,asset)
    assert probe.delivery(batch,attempt,{}) == {}


def test_only_actual_feishu_requirement_is_admitted():
    source = dict(app=probe.APP,requirement_ref=dict(source=probe.FEISHU,app_id=probe.APP,requirement_id=probe.REQUIREMENT))
    probe.check_source(source)
    for key,value in [('source','workbench'),('requirement_id','other'),('app_id','other')]:
        with pytest.raises(ValueError):
            probe.check_source(dict(source,requirement_ref={**source['requirement_ref'],key:value}))


from test_ui_batch_dispatch import dispatch_env
from test_ui_execution_service import environment, ACTORS
from task_server.services.operation_attribution import actor_context


def test_submission_claim_capability_permissions_and_retry(dispatch_env, tmp_path, monkeypatch):
    from task_server import identity
    from task_server.services import job_service, ui_batch_dispatch as dispatch
    from task_server.services.ui_execution_store import UiExecutionStore
    runners, sonic = dispatch_env
    _, device, runner, _ = probe.DEVICES['ios']
    runners[runner] = runners.pop('mac')
    phone = runners[runner]['devices'][0]
    phone.update(device_id=device)
    phone['installed_apps'][0].update(version_name='2.0.5', version_code='58')
    sonic[device] = sonic.pop('iphone')
    monkeypatch.setattr(probe.requirement_design,'_root', lambda:tmp_path)
    source = dict(app=probe.APP,requirement_ref=dict(source=probe.FEISHU, app_id=probe.APP,requirement_id=probe.REQUIREMENT))
    monkeypatch.setattr(probe.requirement_design,'completed_design',lambda *args:(source,{}))
    args = ('a'*64,'b'*32,'ios','c'*32)
    with actor_context(ACTORS['a']):
        receipt = probe.submit(*args)
        assert receipt['comparison_only']
        assert receipt['report_url'].endswith(receipt['ui_batch_id'])
        assert probe.submit(*args) == receipt
    with actor_context(ACTORS['b']):
        assert probe.execution.get_ui_batch(ACTORS['b'], receipt['ui_batch_id']) is None
    batch = dispatch.dispatch_ui_batch(receipt['ui_batch_id'])
    attempt = batch['case_attempts'][0]
    assert attempt['block_code'] == 'loading_probe_runner_required'
    assert job_service.get_job(attempt['dispatch_key']) is None
    runners[runner]['capabilities']['page_loading_probe'] = 1
    batch = dispatch.dispatch_ui_batch(receipt['ui_batch_id'])
    job = job_service.get_job(attempt['dispatch_key'])
    phone['installed_apps'][0]['version_name']='2.0.6'
    assert dispatch.claim_ui_job(job) is None
    assert UiExecutionStore().attempt_for_job(job['job_id'])['block_code'] == 'app_version_changed'
    with actor_context(ACTORS['a']):
        assert probe.submit(*args) == receipt  # receipt survives version drift
    phone['installed_apps'][0]['version_name']='2.0.5'
    claim = dispatch.claim_ui_job(job)
    assert claim['runtime_environment']=='qa' and claim['ui_claim_token']
    assert claim['page_loading_probe']['pages']==list(probe.PAGES)
    assert claim['page_loading_probe']['comparison_only'] is True
    assert dispatch.claim_ui_job(job) is None
    get_profile=identity.get_access_profile
    monkeypatch.setattr(identity,'get_access_profile',lambda name:{**get_profile(name),'permissions':['ui.view']})
    with actor_context(ACTORS['a']),pytest.raises(PermissionError):
        probe.submit(*args)


def test_http_requires_design_access_and_excludes_client_targets(monkeypatch):
    from task_server import requirement_design_http as http
    routes = {}
    def register(key):
        def route(fn):
            routes[key] = fn
            return fn
        return route
    http.register_routes(register,register)
    endpoint = routes[http.BASE+'/page-loading-probe']
    class Handler:
        def _body(self):
            return self.body
        def _json(self, data, code=200):
            self.reply = (code,data)
    handler = Handler()
    valid = dict(source_id='a'*64,design_id='b'*32,platform='ios',operation_id='c'*32)
    handler.body=valid
    with actor_context(ACTORS['a']):
        monkeypatch.setattr(http.design,'authorized',lambda *_:False)
        endpoint(handler,{})
        assert handler.reply[0] == 403
        monkeypatch.setattr(http.design,'authorized',lambda *_:True)
        monkeypatch.setattr(probe,'submit',lambda **kw: {'submitted':kw==valid})
        for key in ('pages','threshold_ms','device_id','command','environment'):
            handler.body=dict(valid,**{key:'bad'})
            endpoint(handler,{})
            assert handler.reply[0]==400
        handler.body=valid
        endpoint(handler,{})
        assert handler.reply==(200,{'ok':True,'batch':{'submitted':True}})
