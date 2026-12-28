from pathlib import Path
import json
import runpy
import plistlib

import pytest

ROOT = Path(__file__).parents[1] / 'deploy/3d-daily/runner'
runtime = runpy.run_path(str(ROOT/'release_runtime.py'))
HOME = '首页设备栏完整显示 EP3-9888E0094F2A、顶部放大镜及扫一扫图标，「发现新模型」与「立即查看」提示已收起'
VERSION = '智小白3D设置页同时有个人资料、账户安全和「版本」，版本一行右侧的完整版本号是 2.0.6，不得把清理缓存空间的数值当版本号'


def test_scope(tmp_path):
    tasks = [{'flow':[{'launch':'com.kfb.3d'}, {'aiWaitFor': HOME}]}]
    env = dict(IOS_DEVICE_ID='phone', MIDSCENE_ZXB_NAV_PLATFORM='ios', MIDSCENE_ZXB_NAV_MODULE='base')
    (tmp_path/'approved.json').write_text(json.dumps({'ios':{runtime['task_key'](tasks):'D04'}}))
    (tmp_path/'entry_policy.json').write_text(json.dumps({'ios':dict(device='phone',cases=[],daily_guard=True)}))
    for change in [dict(IOS_DEVICE_ID='other'), {}]:
        actual = {**env,**change}
        runtime['configure'](actual,tasks,tmp_path)
        assert ('ZXB_DAILY_GUARD' in actual) == (not change)
        assert actual.get('ZXB_ALLOW_CAMERA') != '1'
    tasks[0]['flow'].append({'aiTap':'修改后的用例'})
    runtime['configure'](env,tasks,tmp_path)
    assert 'ZXB_DAILY_GUARD' not in env


def test_read_version(monkeypatch):
    import subprocess
    def probe(cmd,**kwargs):
        assert 'phone' in cmd
        if 'dumpsys' in cmd:
            return b'  versionName=2.0.10\n  versionCode=62 minSdk=22'
        return plistlib.dumps([dict(CFBundleIdentifier='com.kfb.3d',CFBundleVersion='84',CFBundleShortVersionString='2.1.0')])
    monkeypatch.setattr(subprocess,'check_output',probe)
    for platform, expected in [('android',('2.0.10','62')),('ios',('2.1.0','84'))]:
        assert runtime['installed_build'](platform,'phone',{}) == expected
    monkeypatch.setattr(subprocess,'check_output',lambda *a,**kw:b'versionName=2.1.0')
    for platform in ['android','ios']:
        with pytest.raises(ValueError,match='ZXB_ENTRY_BLOCKED version'):
            runtime['installed_build'](platform,'phone',{})


def test_dynamic_version_only_for_approved_case(tmp_path,monkeypatch):
    tasks=[{'flow':[{'launch':'com.kfb.3d'}, {'aiWaitFor':VERSION}, {'aiAssert':VERSION}]}]
    env=dict(IOS_DEVICE_ID='phone',MIDSCENE_ZXB_NAV_PLATFORM='ios',MIDSCENE_ZXB_NAV_MODULE='base')
    (tmp_path/'approved.json').write_text(json.dumps({'ios':{runtime['task_key'](tasks):'D53'}}))
    (tmp_path/'entry_policy.json').write_text(json.dumps({'ios':dict(device='phone',cases=[],daily_guard=True)}))
    monkeypatch.setitem(runtime['configure'].__globals__, 'installed_build', lambda *a: ('2.1.0','84'))
    assert runtime['configure'](env,tasks,tmp_path)=='D53'
    assert env['ZXB_INSTALLED_VERSION']=='2.1.0' and env['ZXB_INSTALLED_BUILD']=='84'
    assert tasks[0]['flow'][2]['aiAssert']==VERSION

@pytest.mark.parametrize('level,expected', [('0',0), ('20',20), ('21',21), ('100',100), ('101',None), ('?',None)])
@pytest.mark.parametrize('platform',['android','ios'])
def test_power_from_exact_phone(monkeypatch,platform,level,expected):
    import subprocess
    def read(cmd,**kwargs):
        assert cmd[2]=='phone'
        return '  level: '+level if platform=='android' else level
    monkeypatch.setattr(subprocess,'check_output',read)
    assert runtime['battery_percent'](platform,'phone',{}) == expected


@pytest.mark.parametrize('platform,device_key,bundle', [
    ('ios', 'IOS_DEVICE_ID', 'com.kfb.3d'), ('android', 'ANDROID_SERIAL', 'com.kfb.model')])
def test_rollout_is_pinned_to_exact_tasks_and_verified_module(tmp_path, monkeypatch, platform, device_key, bundle):
    import hashlib
    monkeypatch.setitem(runtime['configure'].__globals__, 'battery_percent', lambda *_: 80)
    tasks = [{'flow':[{'launch':bundle},{'aiAssert':'我的收藏'}]}]
    other = [{'flow':[{'launch':bundle},{'aiAssert':'其他版本'}]}]
    encoded = runtime['task_key'](tasks)
    script = hashlib.sha256(b'approved').hexdigest()
    (tmp_path/'approved.json').write_text(json.dumps({platform:{encoded:'D41',runtime['task_key'](other):'D41'}}))
    (tmp_path/'entry_policy.json').write_text(json.dumps({platform:dict(
        device='test',cases=['D41'],verified_guards={encoded:script})}))
    module = tmp_path / f'entry_guard_{script}.cjs'
    module.write_bytes(b'approved')
    def select(task, phone='test'):
        env = {device_key:phone,'MIDSCENE_ZXB_NAV_PLATFORM':platform,'MIDSCENE_ZXB_NAV_MODULE':'base'}
        runtime['configure'](env,task,tmp_path)
        return env
    result=select(tasks)
    assert result.get('ZXB_DAILY_GUARD') == '1'
    assert result['MIDSCENE_ZXB_NAV_MODULE'] == str(module)
    assert result['ZXB_ALLOW_CAMERA']=='0'
    assert 'ZXB_DAILY_GUARD' not in select(other)
    assert select(other)['MIDSCENE_ZXB_NAV_MODULE'] == ('base' if platform=='ios' else str(tmp_path/'entry_guard.cjs'))
    assert 'ZXB_DAILY_GUARD' not in select(tasks,'other')
    module.write_bytes(b'changed')
    with pytest.raises(ValueError, match='guard digest'):
        select(tasks)
