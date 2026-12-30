"""Recheck the currently installed release through the workbench execution queue."""
import hashlib
import re
import sqlite3
from contextlib import closing

from . import mobile_build_groups as groups, requirement_scripts as scripts
from . import ui_execution_service as execution
from .feishu_build_plan import freeze_script_plan
from .operation_attribution import current_actor
from .ui_execution_contract import require_ui_actor

APP = 'com.kfb.model'
P40 = ('HUAWEI P40 Pro', 'UQG0220513008845', 'mac-android-adouceshi', APP)
DEVICES = {
    'android': ('OPPO Reno9','ecbfd645','mac-android-adouceshi',APP),
    'ios': ('iPhone 13','00008110-000150CC21C2801E','mac-ios-adouceshi','com.kfb.3d'),
}


def device_preflight():
    """Inspect the two configured release targets without enqueueing or reserving a device."""
    import time
    from . import sonic_service, ui_execution_contract
    from .ui_execution_messages import blocker_message

    ui_execution_contract.require_ui_actor(permission='ui.view', app_id=APP)
    states = sonic_service.sonic_list_device_statuses(force=True)
    rows = []
    for platform, (name, device, runner, _) in [*DEVICES.items(), ('android', P40)]:
        target = dict(platform=platform, device_id=device, runner_id=runner)
        resolved = ui_execution_contract.resolve_ui_target(APP, target, permission='ui.view')
        target_code = resolved['block_code'] if not resolved['ok'] else ''
        sonic_code = sonic_service.device_occupancy_blocker(states, device)
        rows.append(dict(target, name=name, target_code=target_code, sonic_code=sonic_code,
                         target_label=blocker_message(target_code) if target_code else '执行器在线，真机控制就绪',
                         sonic_label=blocker_message(sonic_code) if sonic_code else 'Sonic 确认空闲'))
    return dict(checked_at=int(time.time()), devices=rows)


def key(mid,environment=None,operation_id=None):
    if operation_id is not None:
        if environment not in ('qa','production','h5_pre') or not isinstance(operation_id,str) or not re.fullmatch('[0-9a-f]{32}',operation_id):
            raise ValueError('环境切换编号无效')
        return 'env-switch.' + hashlib.sha256(f'{mid}/{environment}/{operation_id}'.encode()).hexdigest()
    if environment is None:
        return 'installed-smoke-v2.' + mid
    return 'installed-smoke-v1.' + mid + '.' + environment


def annotate(profile, builds):
    store = execution.UiExecutionStore()
    for build in builds:
        evidence = build.get('evidence') or {}
        if evidence.get('device') != DEVICES[build['platform']][0] or evidence.get('installation') != 'covered':
            continue
        previous = store.find_idempotent(profile['user_id'],key(build['message_id']))
        if previous:
            build['verification_batch'] = previous['ui_batch_id']
        legacy = store.find_idempotent(profile['user_id'], 'installed-smoke-v1.' + build['message_id'])
        if legacy:
            build['legacy_verification_batch'] = legacy['ui_batch_id']
        build['environment_batches']={}
        for env in ('qa','h5_pre','production'):
            previous=store.find_idempotent(profile['user_id'],key(build['message_id'],env))
            if previous:
                build['environment_batches'][env]=previous['ui_batch_id']
        build['can_verify'] = 'ui.execute' in profile['permissions']


def make_plan(platform, mid, version, code):
    _, device, runner, package = DEVICES[platform]
    case = dict(id='puzzle', title='拼图专区双入口冒烟', expected='当前专区同一屏可见两个不同的业务入口，分别为“浮雕拼图”和“华容道”。',
                plan=dict(kind='ui',platforms=[platform]),
                navigation={platform:[dict(label='拼图',visible='益智拼图造物坊页面，显示浮雕拼图和华容道入口')]})
    case['scripts'] = {platform:scripts.prepare(case,APP,platform)}
    # The reviewed script did not change. Only the default execution key
    # changed so an older run with no environment evidence cannot satisfy it.
    revision = hashlib.sha256(('installed-smoke-v1.' + mid).encode()).hexdigest()
    cfg = dict(app_id=APP, generated_targets={platform:dict(device_id=device,runner_id=runner)})
    plan = scripts.build_plan(cfg,{'cases':[case]},mid,platform,revision)
    if 'status' in plan:
        raise ValueError('冒烟脚本未通过可执行性校验')
    plan['build'] = dict(environment='installed',package=package,version_name=version,
                         version_code=code,build_id=mid)
    return revision, plan


def submit(mid,environment=None,operation_id=None):
    if environment is not None and environment not in ('qa','h5_pre','production'):
        raise ValueError('未知的运行环境')
    actor = current_actor()
    profile = require_ui_actor(actor,app_id=APP)
    if not isinstance(mid,str) or not re.fullmatch(r'om_[A-Za-z0-9]{1,96}',mid):
        raise ValueError('请选择已安装的手机版构建')
    batch_key = key(mid,environment,operation_id)
    with closing(sqlite3.connect(groups.DATABASE.as_uri()+'?mode=ro',uri=True,timeout=3)) as db:
        row = db.execute("""SELECT n.platform,n.version,n.code,e.device FROM mobile_build_notices n
            JOIN mobile_build_evidence e USING(message_id) WHERE n.message_id=? AND e.installation='covered'""",(mid,)).fetchone()
    if not row or row[3] != DEVICES[row[0]][0]:
        raise ValueError('缺少可复验的真机安装记录')
    revision, plan = make_plan(row[0],mid,row[1],row[2])
    frozen = freeze_script_plan(profile['user_id'],APP,revision,lambda db:plan)
    token = scripts.active_assets.set(frozen['assets'])
    try:
        request = {**frozen['smoke'],'expected_build':frozen['build']}
        request['runtime_environment'] = environment or 'qa'
        batch = execution.create_ui_batch(actor,request,batch_key)
    finally:
        scripts.active_assets.reset(token)
    return {'ui_batch_id':batch['ui_batch_id']}
