"""A server-owned, read-only QA measurement for the transferred global loading requirement."""
import hashlib
import re

from . import requirement_design, requirement_scripts, ui_execution_service as execution
from .feishu_build_plan import freeze_script_plan
from .mobile_build_retest import APP, DEVICES
from .operation_attribution import current_actor
from .ui_execution_contract import require_ui_actor, resolve_ui_target
from .ui_execution_messages import blocker_message

REQUIREMENT = '7169491764'
FEISHU = 'feishu-project:67a45d4c1b9ba3fa23a3ca0a'
PAGES = ('首页','成长','创作','广场','我的','印章','掐丝珐琅','印章生成3D预览图','打印记录','我的设备',
         '设备列表','我的成长','成长报告','我的勋章','主题专区','Steam课程')
VERSIONS = {'android':'2.0.6','ios':'2.0.5'}
PREFIX = 'page-loading-probe.'
TITLE = '全局加载测量（16 页）'
SOURCE = f'android: {{}}\ntasks:\n  - name: {TITLE}\n    flow:\n      - launch: {APP}\n'


def check_source(source):
    ref = source.get('requirement_ref') or {}
    if (source.get('app'),ref.get('app_id'),ref.get('source'),ref.get('requirement_id')) != (APP,APP,FEISHU,REQUIREMENT):
        raise ValueError('请选择飞书需求 7169491764 的已完成设计')


def installed_build(platform, resolution):
    if not resolution.get('ok'):
        raise ValueError(blocker_message(resolution.get('block_code')))
    versions = resolution['device_snapshot'].get('app_versions') or []
    package = DEVICES[platform][3]
    if (resolution.get('target_package') != package or len(versions) != 1
            or versions[0].get('package') != package or versions[0].get('installed') is not True):
        raise ValueError('无法核对指定 QA 机上的应用安装记录')
    version, code = versions[0].get('version_name'), versions[0].get('version_code')
    if version != VERSIONS[platform] or not re.fullmatch(r'[0-9]+',str(code)):
        raise ValueError('请核对已转测版本。本次 Android 需 2.0.6，iOS 需 2.0.5 对照包')
    return dict(package=package, version_name=version, version_code=str(code),
                environment='qa', build_id='installed-'+str(code))


def make_plan(sid, rid, target, build):
    platform = target['platform']
    comparison = platform == 'ios' and build['version_name'] == '2.0.5'
    title = TITLE + (' · iOS 2.0.5 对照' if comparison else ' · 2.0.6 需求验收')
    revision = execution._request_hash([sid,rid,target,build,list(PAGES),500,SOURCE])
    case_id = 'loading-'+REQUIREMENT+'-'+platform
    source_hash = hashlib.sha256(SOURCE.encode()).hexdigest()
    asset = dict(case_id=case_id, app_package=APP, platform=platform, status='requirement_script',
                 module='需求加载测量', file='全局加载测量.yaml', task_name=title, goal=title,
                 expected='每页记录进入、内容就绪与加载画面；缺少时序证据时逐页标注',
                 yaml_content=SOURCE, revision=source_hash, generated_plan=revision,
                 source_id=sid, design_case=PREFIX+rid)
    request = dict(app_id=APP,cases=[dict(case_id=case_id,revision=source_hash)],targets=[target],
                   runtime_environment='qa',notifications={'enabled':False},release_report={'enabled':True})
    return dict(smoke=request,assets={case_id:asset},build=build)


def delivery(batch, attempt, metadata):
    case = metadata.get('design_case') or ''
    if not case.startswith(PREFIX):
        return {}
    platform = attempt['platform']
    _, device, runner, package = DEVICES[platform]
    selection = batch['selection']
    build = selection.get('expected_build') or {}
    if (attempt.get('case_id') != 'loading-'+REQUIREMENT+'-'+platform or not metadata.get('generated_plan')
            or not re.fullmatch('[0-9a-f]{32}',case[len(PREFIX):])
            or batch['app_id'] != APP or selection.get('runtime_environment') != 'qa' or build.get('environment') != 'qa'
            or (attempt['device_id'],attempt['runner_id'],attempt['target_resolution']['target_package']) != (device,runner,package)
            or build.get('package') != package
            or build.get('version_name') != VERSIONS[platform]):
        raise ValueError('loading_probe_scope_invalid')
    return {'page_loading_probe':dict(requirement_id=REQUIREMENT,pages=list(PAGES),threshold_ms=500,
                source_id=metadata['source_id'],design_id=case[len(PREFIX):],package=package,
                version_name=build['version_name'],version_code=build['version_code'],
                comparison_only=build['version_name']=='2.0.5')}


def submit(source_id, design_id, platform, operation_id):
    actor = current_actor()
    profile = require_ui_actor(actor,app_id=APP)
    execution._require_ui_admission()
    if (platform not in DEVICES or not re.fullmatch('[a-f0-9]{32}',operation_id)
            or not re.fullmatch('[a-f0-9]{64}',source_id) or not re.fullmatch('[a-f0-9]{32}',design_id)):
        raise ValueError('请选择需求设计和已登记的 QA 平台')
    source, _ = requirement_design.completed_design(profile['user_id'],source_id,design_id)
    check_source(source)
    key = 'loading16.'+execution._request_hash([source_id,design_id,platform,operation_id])
    prior = execution.UiExecutionStore().find_idempotent(profile['user_id'],key)
    if prior:
        batch = execution.get_ui_batch(actor,prior['ui_batch_id'])
    else:
        _, device, runner, _ = DEVICES[platform]
        target = dict(platform=platform,device_id=device,runner_id=runner)
        build = installed_build(platform,resolve_ui_target(APP,target,actor))
        plan = make_plan(source_id,design_id,target,build)
        revision = next(iter(plan['assets'].values()))['generated_plan']
        frozen = freeze_script_plan(profile['user_id'],APP,revision,lambda db:plan)
        token = requirement_scripts.active_assets.set(frozen['assets'])
        try:
            batch = execution.create_ui_batch(actor,{**frozen['smoke'],'expected_build':frozen['build']},key)
        finally:
            requirement_scripts.active_assets.reset(token)
    build = batch['selection']['expected_build']
    return dict(ui_batch_id=batch['ui_batch_id'],report_url='/task-manager.html?ui_batch='+batch['ui_batch_id'],
                version_name=build['version_name'],version_code=build['version_code'],
                comparison_only=platform=='ios' and build['version_name']=='2.0.5')
