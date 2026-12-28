import pytest

from task_server.services.ui_business_outcome import entry_blocker
from task_server.services import ui_schedule_results as schedule
from task_server.services.ui_report_presentation import build_presentation


def sample(error, platform='android', step=4):
    return dict(case_id='a',attempt_no=1,platform=platform,status='failed',started_ns=1,
                result=dict(stdout=f'  ✘ D44 指定设备打印记录 (task {step}/26)\n  error:\n    {error}\n'),
                steps=[dict(status='passed')]*2)


@pytest.mark.parametrize('platform,reason',[
    ('android','恭喜完成新成就弹窗'), ('ios','智小白 3D 访问相机权限弹窗'),
    ('android','发布新版本啦弹窗'), ('ios','发布新版本啦弹窗')])
def test_blocked_entry_remains_traceable_in_schedule_and_report(monkeypatch,platform,reason):
    a=sample('waitFor timeout: '+reason,platform)
    report=build_presentation({'attempts':[a]})
    assert report['failed_count']==report['executed_cases']==0
    assert report['blocked_count']==1
    batch=dict(case_attempts=[a],ui_batch_id='b',snapshots=[])
    monkeypatch.setattr(schedule,'_matching_batch',lambda *args:batch if args[0] else None)
    smoke='冒烟' if platform=='ios' else 'smoke'
    record=dict(date='2026-12-27',final=True,status='冒烟未达继续条件',batches={smoke:'b'},outcomes={smoke:{'a':'failed'}})
    data=schedule._result(platform,record,'app')
    assert data['counts']=={'blocked':1} and data['failures'][0]['raw_status']=='failed'
    assert entry_blocker(a) in data['reason']


def test_never_override_business_or_late_failures():
    for a in [sample('aiAssert: 恭喜完成新成就弹窗'),sample('waitFor timeout: 发布新版本啦弹窗',step=6),
              sample('ZXB_ENTRY_BLOCKED history'),sample('waitFor timeout: 恭喜完成新成就弹窗','ios')]:
        assert entry_blocker(a)==''
    a=sample('ZXB_ENTRY_BLOCKED history',step=6)
    assert entry_blocker(a)
    a['result']['business_executed']=True
    assert not entry_blocker(a)


@pytest.mark.parametrize('platform,case,app,device_key', [
    ('ios', 'D44', 'com.kfb.3d', 'IOS_DEVICE_ID'),
    ('android', 'D41', 'com.kfb.model', 'ANDROID_SERIAL'),
])
def test_runtime_requires_approved_task_device_and_opt_in(tmp_path,platform,case,app,device_key):
    import json
    from pathlib import Path
    import runpy
    runtime = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                                 'deploy/3d-daily/runner/release_runtime.py'))
    tasks = [{'flow':[{'launch':app}, {'aiTap':'底部导航「我的」'}]}]
    digest = runtime['task_key'](tasks)
    (tmp_path/'approved.json').write_text(json.dumps({platform:{digest:case}}))
    policy = tmp_path/'entry_policy.json'
    env = {'MIDSCENE_ZXB_NAV_PLATFORM':platform, 'MIDSCENE_ZXB_NAV_MODULE':'base',
           device_key:'phone'}
    def adapter(**changes):
        current = dict(env, **changes)
        runtime['configure'](current, tasks, tmp_path)
        return current
    assert adapter()['MIDSCENE_ZXB_NAV_MODULE'] == 'base'
    rule = dict(device='phone',cases=[case])
    policy.write_text(json.dumps({platform:rule}))
    if platform == 'ios':
        assert 'ZXB_ENTRY_BASE' not in adapter()
        rule['camera'] = 'allow'
        policy.write_text(json.dumps({platform:rule}))
    assert 'ZXB_ENTRY_BASE' not in adapter(**{device_key:'other'})
    assert adapter()['ZXB_ENTRY_BASE'] == 'base'
    assert adapter()['ZXB_ENTRY_HISTORY'] == ('1' if case == 'D44' else '0')
    tasks[0]['flow'].append({'aiTap':'unexpected'})
    assert 'ZXB_ENTRY_BASE' not in adapter()


@pytest.mark.parametrize('marker,hint', [
    ('ZXB_ENTRY_BLOCKED capture', '截图识别中断'),
    ('ZXB_DATA_UNREADABLE D44', '识别'),
    ('ZXB_DATA_SAMPLE D44', '对照记录'),
    ('Command failed: /private/test/zxb_daily_1216/ocr /tmp/zxb-frame-abcd/frame.png', '执行器负载'),
])
def test_history_unavailable_never_counts_as_product_failure(marker, hint):
    attempt = sample(marker, 'ios', step=6)
    assert hint in entry_blocker(attempt)
    view = build_presentation({'attempts': [attempt]})
    assert view['blocked_count'] == 1 and view['failed_count'] == view['executed_cases'] == 0
    assert '/private/' not in str(view)
    assert not entry_blocker(sample(marker, 'ios', step=7))
    assert not entry_blocker(dict(attempt, result=dict(attempt['result'], business_executed=True)))
