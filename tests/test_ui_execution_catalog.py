"""Simple entry catalog: current permissions, bounded summaries and cheap refresh."""
import copy
import hashlib
import json

import pytest

from task_server.services.operation_attribution import actor_context
from task_server.services import ui_execution_catalog as catalog

ACTOR = {'kind': 'user', 'username': 'reader', 'user_id': 'u-reader', 'display_name': '读者'}
APP = 'com.fixture.app'
SOURCE = 'android: {}\ntasks:\n- name: 导航\n  flow:\n  - launch: com.fixture.app\n  - aiTap: 打印记录\n'

@pytest.fixture
def data(monkeypatch):
    from task_server import identity
    from task_server.services import business_line_service, case_service, runner_service
    catalog.clear_catalog_cache()
    profile = {'username':'reader','user_id':'u-reader','status':'active','permissions':['ui.view','ui.execute'],
               'scope':{'ui_apps':[APP]},'must_change_password':False}
    apps = [{'package':APP,'name':'测试应用','enabled':True,'platform_mappings':{'android':APP,'ios':'com.fixture.ios'}},
            {'package':'com.secret.app','name':'不可见应用','enabled':True}]
    rows = [{'case_id':f'c{i}','app_package':APP,'task_name':f'导航{i}','module':'账户','file':f'{i}.yaml','status':'active','_root':'/private/root'} for i in range(7)]
    rows.append({'case_id':'hidden','app_package':'com.secret.app','task_name':'不许泄露','module':'秘密','file':'s.yaml'})
    calls = {'catalog':0,'source':0,'runner':0}
    def read_catalog(): calls['catalog']+=1;return rows
    def read_source(row): calls['source']+=1;return SOURCE
    runners={'mac':{'online':True,'workspace':'/private/workspace','token':'never-return','capabilities':{'ui_execution_contract':'ui-v1','ui_attempt_events':1,'ui_private_reports':1,'ui_process_stop_proof':1,'job_execution':True,'ui_platforms':['ios'],'ui_actions':['launch','aiTap','aiWaitFor','aiAssert']},
      'devices':[{'device_id':'phone','label':'iPhone 13','platform':'ios','status':'online','preflight_status':'ready','ios_version':'26.6',
                  'installed_apps':[{'package':'com.fixture.ios','version_name':'1.0','version_code':'7','error':'/private/error'}],
                  'snapshot_captured_at':'2026-10-13 17:00:00','snapshot_app_package':'com.fixture.ios','snapshot_url':'https://evil.example/secret','wdaPort':8100}]}}
    def read_runners(): calls['runner']+=1;return runners
    monkeypatch.setattr(identity,'get_access_profile',lambda name:profile)
    monkeypatch.setattr(business_line_service,'configured_test_applications',lambda **kw:apps)
    monkeypatch.setattr(case_service,'list_task_case_assets',read_catalog)
    monkeypatch.setattr(case_service,'task_case_yaml',read_source)
    monkeypatch.setattr(runner_service,'list_runners',read_runners)
    with actor_context(ACTOR):
        yield profile,rows,calls,runners
    catalog.clear_catalog_cache()

def test_all_groups_preview_three_without_private_fields(data):
    result=catalog.get_ui_catalog(None)
    assert [a['app_id'] for a in result['apps']]==[APP]
    assert result['groups'][0]['total']==7
    assert len(result['groups'][0]['items'])==3
    assert result['groups'][0]['has_more'] is True
    encoded=json.dumps(result)
    assert 'private' not in encoded and '不许泄露' not in encoded and 'yaml_content' not in encoded
    assert result['groups'][0]['items'][0]['revision']==hashlib.sha256(SOURCE.encode()).hexdigest()


def test_publication_modules_use_exclusive_configured_ownership_not_legacy_case_rows(data, monkeypatch):
    from task_server.services import sonic_service
    monkeypatch.setattr(sonic_service, 'sonic_notify_known_apps', lambda: [
        {'package': APP, 'modules': ['新模块', '共享模块']},
        {'package': 'com.secret.app', 'modules': ['共享模块', '秘密']},
    ])
    result = catalog.get_ui_catalog(None, app_id=APP, publication=True)
    assert result['modules'] == ['账户']  # Historical search remains compatible.
    assert result['publication_modules'] == ['新模块']
    assert catalog.get_ui_catalog(None)['publication_modules'] == []


def test_normal_search_does_not_load_publication_configuration(data, monkeypatch):
    from task_server.services import sonic_service
    monkeypatch.setattr(sonic_service, 'sonic_notify_known_apps', lambda: pytest.fail('search must not read publication configuration'))
    assert catalog.get_ui_catalog(None, app_id=APP)['publication_modules'] == []

def test_searches_steps_and_pages_without_rescanning_catalog(data):
    first=catalog.get_ui_catalog(None,app_id=APP,query='打印记录',limit=3)
    second=catalog.get_ui_catalog(None,app_id=APP,query='打印记录',cursor=first['next_cursor'],limit=3)
    assert len(first['items'])==len(second['items'])==3
    assert not set(x['case_id'] for x in first['items']) & set(x['case_id'] for x in second['items'])
    assert data[2]['catalog']==1
    assert data[2]['source']==8

def test_searches_baseline_filename_across_apps_with_scope_and_cached_paging(data):
    for row in data[1]:
        row['file'] = f"发布基线_20261014_{row['case_id']}.YAML"
    all_apps = catalog.get_ui_catalog(None, query='发布基线_20261014')
    assert all_apps['total'] == 7
    assert [g['app_id'] for g in all_apps['groups']] == [APP]
    assert len(all_apps['groups'][0]['items']) == 3
    first = catalog.get_ui_catalog(None, app_id=APP, module='账户', query='发布基线_20261014', limit=3)
    second = catalog.get_ui_catalog(None, app_id=APP, module='账户', query='发布基线_20261014', cursor=first['next_cursor'], limit=3)
    assert len(first['items']) == len(second['items']) == 3
    assert {r['case_id'] for r in first['items']}.isdisjoint(r['case_id'] for r in second['items'])
    exact = catalog.get_ui_catalog(None, app_id=APP, query='发布基线_20261014_c4.yaml')
    assert [r['case_id'] for r in exact['items']] == ['c4']
    assert data[2]['catalog'] == 1 and data[2]['source'] == 8
    assert '不许泄露' not in json.dumps(all_apps, ensure_ascii=False)
    assert '_search' not in json.dumps(exact) and '/private' not in json.dumps(exact)

@pytest.mark.parametrize('scope', ['all', 'published'])
def test_cached_catalog_still_applies_current_app_scope_and_rejects_forgery(data, scope):
    catalog.get_ui_catalog(None, scope=scope)
    data[0]['scope']['ui_apps']=[]
    assert catalog.get_ui_catalog(None, scope=scope)['groups']==[]
    with pytest.raises(PermissionError): catalog.get_ui_catalog(None,app_id=APP,scope=scope)
    with pytest.raises(PermissionError): catalog.get_ui_catalog({**ACTOR,'user_id':'other'},scope=scope)

def test_device_refresh_reads_one_registry_and_no_case_sources(data):
    result=catalog.get_ui_devices(None,APP)
    assert data[2]=={'catalog':0,'source':0,'runner':1}
    d=result['devices'][0]
    assert d['target']=={'runner_id':'mac','device_id':'phone','platform':'ios'}
    assert d['app_name']=='测试应用'
    assert d['app_version']=='1.0 (7)' and d['connection_status']=='ready'
    encoded=json.dumps(result)
    assert 'private' not in encoded and 'never-return' not in encoded and 'wdaPort' not in encoded and 'evil' not in encoded
    assert d['snapshot_url']==''
    assert '整机画面' in d['snapshot_hint']

@pytest.mark.parametrize('field,value',[
    ('ui_platforms',[]),
    ('ui_actions',['launch','aiTap']),
    ('ui_private_reports','missing'),
    ('ui_private_reports',None),
    ('ui_private_reports',False),
    ('ui_private_reports',2),
    ('ui_private_reports','1'),
    ('ui_process_stop_proof','missing'),
    ('ui_process_stop_proof',None),
    ('ui_process_stop_proof',False),
    ('ui_process_stop_proof',2),
    ('ui_process_stop_proof','1'),
])
def test_incomplete_runner_capabilities_block_readiness(data,field,value):
    if value == 'missing':
        data[3]['mac']['capabilities'].pop(field)
    else:
        data[3]['mac']['capabilities'][field]=value
    assert catalog.get_ui_devices(None,APP)['devices'][0]['connection_status']=='upgrade_required'

def test_full_scope_snapshot_link_does_not_depend_on_foreground_label(data):
    data[0]['scope']['ui_apps']='*'
    data[3]['mac']['devices'][0]['snapshot_app_package']='com.other.app'
    row=catalog.get_ui_devices(None,APP)['devices'][0]
    assert row['snapshot_url'].startswith('/api/runner/device-snapshot?')
    assert 'app_id='+APP in row['snapshot_url']
    assert row['snapshot_hint']==''

@pytest.mark.parametrize('full_scope',[False,True])
def test_legacy_windows_device_remains_visible_with_saved_preview(data,monkeypatch,full_scope):
    from task_server.services import runner_service
    from urllib.parse import parse_qs, urlsplit
    # d31cdf1 Windows detect_devices reports Android metadata without platform.
    device=runner_service.normalize_device_list([{
        'device_id':'legacy-phone','status':'online','brand':'OPPO','model':'PHM110',
        'adb_path':r'C:\platform-tools\adb.exe','android_version':'14','sdk':'34',
        'resolution':'1080x2412','preflight_status':'ready',
        'installed_apps':[{'package':APP,'installed':True,'version_name':'2.0.0','version_code':'51'}],
    }])[0]
    device.update(snapshot_captured_at='2026-10-13 17:00:00',
                  snapshot_url='/api/runner/device-snapshot?runner_id=win&device_id=legacy-phone')
    data[3]['win']={'online':True,'capabilities':{'yaml_dry_run':True,'apk_install':True},'devices':[device]}
    if full_scope:
        data[0]['scope']['ui_apps']='*'
    def unexpected_io(*args,**kwargs):
        pytest.fail('device catalog must only read the existing runner registry')
    monkeypatch.setattr(runner_service,'request_device_snapshots',unexpected_io)
    monkeypatch.setattr(runner_service,'_load_jobs',unexpected_io)
    result=catalog.get_ui_devices(None,APP)
    row=next(d for d in result['devices'] if d['target']['runner_id']=='win')
    assert row['target']=={'runner_id':'win','device_id':'legacy-phone','platform':'android'}
    assert row['connection_status']=='upgrade_required'
    assert row['name']=='OPPO Reno9' and row['app_version']=='2.0.0 (51)'
    assert row['os_version']=='14' and row['resolution']=='1080x2412'
    assert row['snapshot_captured_at']=='2026-10-13 17:00:00'
    if full_scope:
        assert parse_qs(urlsplit(row['snapshot_url']).query)=={
            'runner_id':['win'],'device_id':['legacy-phone'],'app_id':[APP]}
    else:
        assert row['snapshot_url']=='' and '整机画面' in row['snapshot_hint']
    assert data[2]=={'catalog':0,'source':0,'runner':1}
    assert 'adb_path' not in json.dumps(result)
    assert 'platform' not in device

@pytest.mark.parametrize('evidence',[
    {'android_version':'14'}, {'androidVersion':'14'},
    {'adb_path':'/platform-tools/adb'}, {'adbPath':'/platform-tools/adb'},
])
def test_inferred_legacy_android_never_becomes_ready(data,evidence):
    device=data[3]['mac']['devices'][0]
    device.pop('platform')
    device.pop('ios_version')
    device.update(evidence)
    data[3]['mac']['capabilities']['ui_platforms']=['android']
    row=catalog.get_ui_devices(None,APP)['devices'][0]
    assert row['target']['platform']=='android'
    assert row['connection_status']=='upgrade_required'
    assert 'platform' not in device

@pytest.mark.parametrize('metadata',[
    {}, {'sdk':'34'}, {'android_version':'  ','adb_path':''}, {'android_version':False},
    {'ios_version':'26.6','adb_path':'/platform-tools/adb'},
    {'platform':'web','android_version':'14'},
])
def test_unknown_platform_is_not_inferred_from_runner_or_ambiguous_metadata(data,metadata):
    data[3]['mac']['devices']=[{'device_id':'unknown-phone','status':'online',**metadata}]
    data[3]['mac']['capabilities'].update(ui_platforms=['android'],apk_install=True,yaml_dry_run=True)
    data[3]['mac']['hostname']='WINDOWS-HOST'
    assert catalog.get_ui_devices(None,APP)['devices']==[]

def test_missing_saved_snapshot_does_not_invent_preview(data):
    data[0]['scope']['ui_apps']='*'
    data[3]['mac']['devices'][0].pop('snapshot_captured_at')
    row=catalog.get_ui_devices(None,APP)['devices'][0]
    assert row['snapshot_url']=='' and row['snapshot_captured_at']==''

def test_offline_selection_remains_visible_and_no_replacement_selected(data):
    data[3]['mac']['online']=False
    result=catalog.get_ui_devices(None,APP)
    assert len(result['devices'])==1 and result['devices'][0]['connection_status']=='offline'
    assert 'selected' not in json.dumps(result)

@pytest.mark.parametrize('old_runner_online,old_device_status', [(False, 'online'), (True, 'offline')])
def test_current_connection_hides_same_physical_phone_offline_copy_without_reusing_snapshot(data, old_runner_online, old_device_status):
    data[0]['scope']['ui_apps'] = '*'
    old = copy.deepcopy(data[3]['mac'])
    old['online'] = old_runner_online
    old['devices'][0]['status'] = old_device_status
    data[3]['old-host'] = old
    data[3]['mac']['devices'][0].pop('snapshot_captured_at')
    before = copy.deepcopy(data[3])
    result = catalog.get_ui_devices(None, APP)
    assert [row['target']['runner_id'] for row in result['devices']] == ['mac']
    assert result['devices'][0]['snapshot_url'] == ''
    assert result['devices'][0]['snapshot_captured_at'] == ''
    assert data[3] == before
    assert data[2] == {'catalog':0, 'source':0, 'runner':1}


def test_current_legacy_android_connection_hides_old_offline_explicit_platform_copy(data):
    old = copy.deepcopy(data[3]['mac'])
    old['online'] = False
    old['capabilities']['ui_platforms'] = ['android']
    old['devices'][0].update(platform='android', android_version='15', device_id='ecbfd645')
    old['devices'][0].pop('ios_version')
    current = copy.deepcopy(old)
    current['online'] = True
    current['devices'][0].pop('platform')
    data[3].clear()
    data[3].update({'windows':old, 'mac-android':current})
    rows = catalog.get_ui_devices(None, APP)['devices']
    assert len(rows) == 1 and rows[0]['target'] == {'runner_id':'mac-android', 'device_id':'ecbfd645', 'platform':'android'}
    assert rows[0]['connection_status'] == 'upgrade_required'


def test_same_model_different_serials_or_platforms_are_not_collapsed(data):
    other = copy.deepcopy(data[3]['mac'])
    other['online'] = False
    other['devices'][0]['device_id'] = 'another-phone'
    android = copy.deepcopy(other)
    android['devices'][0].update(device_id='phone', platform='android')
    data[3].update(other=other, android=android)
    rows = catalog.get_ui_devices(None, APP)['devices']
    assert len(rows) == 3
    assert {row['target']['runner_id'] for row in rows} == {'mac', 'other', 'android'}


def test_no_online_replacement_keeps_offline_connections_available_for_diagnostics(data):
    data[3]['mac']['online'] = False
    data[3]['old-host'] = copy.deepcopy(data[3]['mac'])
    rows = catalog.get_ui_devices(None, APP)['devices']
    assert len(rows) == 2
    assert {row['target']['runner_id'] for row in rows} == {'mac', 'old-host'}
    assert all(row['connection_status'] == 'offline' for row in rows)


def test_both_online_connections_remain_explicit_exact_targets(data):
    data[0]['scope']['ui_apps'] = '*'
    other = copy.deepcopy(data[3]['mac'])
    other['devices'][0]['snapshot_captured_at'] = '2026-10-14 17:00:00'
    data[3]['other-host'] = other
    rows = catalog.get_ui_devices(None, APP)['devices']
    assert len(rows) == 2
    for row in rows:
        assert row['connection_status'] == 'ready'
        assert 'runner_id=' + row['target']['runner_id'] in row['snapshot_url']
    assert {row['snapshot_captured_at'] for row in rows} == {'2026-10-13 17:00:00', '2026-10-14 17:00:00'}


@pytest.mark.parametrize('kwargs',[{'limit':101},{'limit':0},{'query':'x'*201},{'cursor':'bogus'},{'module':'x'*129}])
def test_invalid_filters_rejected(data,kwargs):
    with pytest.raises(ValueError):catalog.get_ui_catalog(None,app_id=APP,**kwargs)

def test_drafts_visible_but_not_labelled_runnable(data):
    data[1][0]['status']='draft'
    result=catalog.get_ui_catalog(None,app_id=APP)
    row=next(x for x in result['items'] if x['case_id']=='c0')
    assert row['execution_eligible'] is False and row['block_code']=='generated_case_gate_required'

@pytest.fixture
def lifecycle_data(data, monkeypatch):
    from task_server.services import business_line_service, case_service
    statuses = ['draft', 'review', 'active', 'baseline', 'archived', 'active', 'disabled']
    for row, status in zip(data[1], statuses):
        row.update(status=status, module='已发布' if status in ('active', 'baseline') else '草稿专用')
    data[1].extend([
        {'case_id':'c7', 'app_package':APP, 'task_name':'更多基线', 'module':'发现', 'status':'active'},
        {'case_id':'other-published', 'app_package':'com.other.app', 'task_name':'其他基线', 'module':'其他模块', 'status':'baseline'},
        {'case_id':'other-draft', 'app_package':'com.other.app', 'task_name':'其他草稿', 'module':'草稿专用', 'status':'draft'},
    ])
    for row in data[1]:
        row['file'] = '范围基线_' + row['case_id'] + '.yaml'
    data[1][5]['module'] = '不可用'
    data[1][7]['status'] = 'active'  # Published assets still require current app permission.
    data[0]['scope']['ui_apps'].append('com.other.app')
    apps = business_line_service.configured_test_applications()
    apps.append({'package':'com.other.app', 'name':'其他应用', 'enabled':True})
    monkeypatch.setattr(business_line_service, 'configured_test_applications', lambda **kw: apps)
    read_source = case_service.task_case_yaml
    def source_with_unavailable_case(row):
        source = read_source(row)
        if row['case_id'] == 'c5':
            raise OSError('source is unavailable')
        return source
    monkeypatch.setattr(case_service, 'task_case_yaml', source_with_unavailable_case)
    return data

def test_published_scope_filters_groups_totals_and_modules_before_preview(lifecycle_data):
    result = catalog.get_ui_catalog(None, query='范围基线', scope='published')
    assert result['total'] == 5
    assert [(g['app_id'], g['total'], g['has_more']) for g in result['groups']] == [
        (APP, 4, True), ('com.other.app', 1, False)]
    assert [r['case_id'] for r in result['groups'][0]['items']] == ['c2', 'c3', 'c5']
    assert result['modules'] == ['不可用', '其他模块', '发现', '已发布']
    assert '不许泄露' not in json.dumps(result, ensure_ascii=False)
    assert all(r['status'] in ('active', 'baseline') for g in result['groups'] for r in g['items'])

def test_published_scope_paging_search_and_blocked_rows_share_cache(lifecycle_data):
    first = catalog.get_ui_catalog(None, app_id=APP, query='范围基线', scope='published', limit=3)
    second = catalog.get_ui_catalog(None, app_id=APP, query='范围基线', scope='published',
                                    cursor=first['next_cursor'], limit=3)
    assert first['total'] == second['total'] == 4
    assert [r['case_id'] for r in first['items'] + second['items']] == ['c2', 'c3', 'c5', 'c7']
    assert second['next_cursor'] is None
    blocked = next(r for r in first['items'] if r['case_id'] == 'c5')
    assert blocked['status'] == 'active'
    assert blocked['execution_eligible'] is False and blocked['block_code'] == 'case_unavailable'
    no_match = catalog.get_ui_catalog(None, app_id=APP, query='范围基线_c0', scope='published')
    assert no_match['total'] == 0 and no_match['items'] == []
    assert no_match['modules'] == ['不可用', '发现', '已发布']
    draft_module = catalog.get_ui_catalog(None, app_id=APP, module='草稿专用', scope='published')
    assert draft_module['total'] == 0
    assert lifecycle_data[2]['catalog'] == 1 and lifecycle_data[2]['source'] == 11

def test_all_scope_and_default_retain_unpublished_rows_without_mutating_cache(lifecycle_data):
    catalog.get_ui_catalog(None, scope='published')
    default = catalog.get_ui_catalog(None, app_id=APP)
    explicit_all = catalog.get_ui_catalog(None, app_id=APP, scope='all')
    assert default == explicit_all
    assert default['total'] == 8 and '草稿专用' in default['modules']
    assert {r['status'] for r in default['items']} == {'draft', 'review', 'active', 'baseline', 'archived', 'disabled'}
    assert all(not r['execution_eligible'] and r['block_code'] == 'generated_case_gate_required'
               for r in default['items'] if r['status'] not in ('active', 'baseline'))
    assert lifecycle_data[2]['catalog'] == 1 and lifecycle_data[2]['source'] == 11

@pytest.mark.parametrize('source_scope,target_scope', [('all', 'published'), ('published', 'all')])
def test_cursor_cannot_cross_publication_scope(lifecycle_data, source_scope, target_scope):
    first = catalog.get_ui_catalog(None, app_id=APP, scope=source_scope, limit=1)
    assert first['next_cursor']
    with pytest.raises(ValueError, match='cursor_invalid'):
        catalog.get_ui_catalog(None, app_id=APP, scope=target_scope, cursor=first['next_cursor'], limit=1)

@pytest.mark.parametrize('scope', ['', 'draft', 'PUBLISHED', None, [], True])
def test_invalid_publication_scope_is_rejected_before_catalog_read(data, scope):
    with pytest.raises(ValueError, match='filters_invalid'):
        catalog.get_ui_catalog(None, app_id=APP, scope=scope)
    assert data[2]['catalog'] == data[2]['source'] == 0

def test_catalog_route_forwards_scope_and_rejects_invalid_values(lifecycle_data, monkeypatch):
    from task_server import router
    class Handler:
        def _json(self, body, status=200): self.body, self.status = body, status
    h = Handler()
    monkeypatch.setenv('UI_SIMPLE_FLOW_ENABLED', '1')
    router._get_ui_execution_catalog(h, {'app_id':APP, 'scope':'published'})
    assert h.status == 200 and h.body['total'] == 4
    router._get_ui_execution_catalog(h, {'app_id':APP})
    assert h.status == 200 and h.body['total'] == 8
    router._get_ui_execution_catalog(h, {'app_id':APP, 'scope':'draft'})
    assert h.status == 400 and h.body['code'] == 'invalid_request'

def test_catalog_routes_default_off_and_availability_is_readable(data,monkeypatch):
    from task_server import router
    class Handler:
        def _json(self,body,status=200): self.body,self.status=body,status
    h=Handler();monkeypatch.delenv('UI_SIMPLE_FLOW_ENABLED',raising=False)
    router._get_ui_execution_availability(h,{})
    assert h.status==200 and h.body=={'ok':True,'enabled':False,
                                    'evidence_available':True,'recovery_available':True}
    router._get_ui_execution_catalog(h,{})
    assert h.status==404
    monkeypatch.setenv('UI_SIMPLE_FLOW_ENABLED','1')
    router._get_ui_execution_catalog(h,{'app_id':APP})
    assert h.status==200 and len(h.body['items'])==7
    router._get_ui_execution_devices(h,{'app_id':APP})
    assert h.status==200 and len(h.body['devices'])==1


def test_release_core_uses_exact_android_ids_in_manifest_order_across_filters(data, tmp_path, monkeypatch):
    app = 'com.kfb.model'
    profile, rows, _, _ = data
    profile['scope']['ui_apps'].append(app)
    monkeypatch.setattr(catalog.business_line_service, 'configured_test_applications', lambda: [
        {'package': app, 'enabled': True}, {'package': APP, 'enabled': True}])
    manifest = tmp_path / 'baselines.json'
    manifest.write_text(json.dumps([
        {'case_id': 'second', 'core': True}, {'case_id': 'first', 'core': True},
        {'case_id': 'ordinary', 'core': 'true'}]))
    monkeypatch.setattr(catalog, '_CORE_MANIFEST', manifest, raising=False)
    for case_id, package, platform in [
        ('first', app, 'android'), ('second', app, 'android'), ('ordinary', app, 'android'),
        ('first-copy', app, 'android'), ('first', app, 'ios'), ('second', APP, 'android')]:
        rows.append({**rows[0], 'case_id': case_id, 'app_package': package, 'platform': platform,
                     'task_name': '相同标题', 'module': '3D打印基线', 'file': '相同文件.yaml'})
    result = catalog.get_ui_catalog(None, app_id=app, scope='published', query='无匹配', limit=1)
    assert result['items'] == []
    assert [r['case_id'] for r in result['release_core']['cases']] == ['second', 'first']
    assert result['release_core']['total'] == 2
    assert all(r['revision'] == hashlib.sha256(SOURCE.encode()).hexdigest()
               for r in result['release_core']['cases'])
    result = catalog.get_ui_catalog(None, app_id=app, scope='published')
    assert {(r['case_id'], r['platform']) for r in result['items'] if r['release_core']} == {
        ('first', 'android'), ('second', 'android')}
    other = catalog.get_ui_catalog(None, app_id=APP)
    assert other.get('release_core') is None
    assert not any(r['release_core'] for r in other['items'])
    assert catalog.get_ui_catalog(None).get('release_core') is None

    next(r for r in rows if r['case_id'] == 'second' and r['app_package'] == app)['status'] = 'draft'
    catalog.clear_catalog_cache()
    assert catalog.get_ui_catalog(None, app_id=app)['release_core'] == {'total': 2, 'cases': []}

    manifest.unlink()
    catalog.clear_catalog_cache()
    assert catalog.get_ui_catalog(None, app_id=app)['release_core'] == {'total': 0, 'cases': []}


def test_selected_phone_filters_before_paging_and_core_selection(data, monkeypatch):
    profile, rows, _, _ = data
    app = 'com.kfb.model'
    profile['scope']['ui_apps'].append(app)
    ref = json.loads(catalog._CORE_MANIFEST.read_text())
    from task_server.services.ui_case_platforms import _COUNTERPARTS
    original = next(e['case_id'] for e in ref if e['core'] and
                    _COUNTERPARTS[e['case_id']] not in (None, e['case_id']))
    variant = _COUNTERPARTS[original]
    shared = next(k for k,v in _COUNTERPARTS.items() if k == v)
    app_config = {'package':app,'enabled':True,'platform_mappings':{'ios':'test.ios'}}
    monkeypatch.setattr(catalog.business_line_service, 'configured_test_applications', lambda: [app_config])
    monkeypatch.setattr(catalog.business_line_service, 'configured_test_application', lambda _: app_config)
    for cid in (original, variant, shared, 'unrelated'):
        rows.append({**rows[0], 'app_package':app, 'case_id':cid, 'platform':'android'})
    monkeypatch.setattr(catalog.case_service, 'task_case_yaml', lambda _: SOURCE.replace(APP,app))
    target = {'runner_id':'mac','device_id':'phone','platform':'ios'}
    page = catalog.get_ui_catalog(app_id=app,target=target,limit=1)
    all_cases = catalog.get_ui_catalog(app_id=app, limit=50)['items']
    variant_row = next(item for item in all_cases if item['case_id'] == variant)
    assert variant_row['platform'] == 'ios' and variant_row['platforms'] == ['ios']
    assert set(page['compatible_cases']) == {variant, shared}
    assert page['total'] == 2 and page['items'][0]['release_core']
    assert variant in {r['case_id'] for r in page['release_core']['cases']}
    next_page = catalog.get_ui_catalog(app_id=app,target=target,cursor=page['next_cursor'])
    assert page['items'][0]['case_id'] != next_page['items'][0]['case_id']
    with pytest.raises(ValueError,match='cursor_invalid'):
        catalog.get_ui_catalog(app_id=app,cursor=page['next_cursor'])


def test_device_card_for_an_uninstalled_selected_application(data):
    data[3]['mac']['devices'][0]['installed_apps'][0]['installed'] = False
    device = catalog.get_ui_devices(None, APP)['devices'][0]
    assert (device['app_name'], device['app_version'], device['connection_status']) == (
        '测试应用', '未安装', 'app_not_installed')


def test_feature_bulk_selection_uses_all_pages_and_excludes_drafts(data):
    _, rows, _, _ = data
    rows[0]['status'] = 'draft'
    rows[1]['module'] = '模型导入'
    result = catalog.get_ui_catalog(app_id=APP, scope='all', selection=True, limit=1)
    assert result['features'] == {'账户': 6, '模型导入': 1}
    assert len(result['items']) == 1 and result['next_cursor']
    assert result['selectable_count'] == len(result['matching_cases']) == 6
    assert 'c0' not in {item['case_id'] for item in result['matching_cases']}
    filtered = catalog.get_ui_catalog(app_id=APP, feature='模型导入', selection=True)
    assert [row['case_id'] for row in filtered['matching_cases']] == ['c1']
    assert catalog.get_ui_catalog(app_id=APP, feature='模型导入', query='无此名称',
                                  selection=True)['matching_cases'] == []
    with pytest.raises(ValueError, match='cursor_invalid'):
        catalog.get_ui_catalog(app_id=APP, feature='模型导入', cursor=result['next_cursor'])


def test_published_3d_baselines_have_feature_groups_for_both_editions():
    manifest = json.loads(catalog._CORE_MANIFEST.read_text())
    groups = catalog._FEATURES['com.kfb.model']
    assert all(groups.get(row['case_id']) for row in manifest)
    from task_server.services.ui_case_platforms import _IOS_ORIGINS
    assert all(groups.get(parent) for parent in _IOS_ORIGINS.values())


def test_shared_revision_survives_a_dedicated_ios_release():
    from task_server.services.ui_case_platforms import _bindings, platform_binding
    parent = 'COM_KFB_MODEL_a341e0b47085'
    variant = 'COM_KFB_MODEL_2519fdc699d3'
    assert platform_binding(dict(case_id=parent, app_package='com.kfb.model')) == (('android','ios'), parent)
    assert platform_binding(dict(case_id=variant, app_package='com.kfb.model')) == (('ios',), parent)
    with pytest.raises(ValueError):
        _bindings({'a': ['a','v'], 'b':'v'})
