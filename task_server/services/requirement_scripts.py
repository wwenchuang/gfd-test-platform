"""Compile requirement-specific QA scripts without publishing them as shared baselines."""
import hashlib
import json
import re
from contextvars import ContextVar

import yaml

from .ui_case_draft_contract import SHORT_TIMEOUT_MS, click_target_condition
from .yaml_static_validator import validate_yaml_static_executable
from .yaml_executable_scorer import score_midscene_yaml_executable
from .yaml_service import dry_run_midscene_yaml

# Only the integration's validated, frozen build plan supplies assets to batch preparation.
active_assets = ContextVar('requirement_script_assets', default=None)

INSTRUCTIONS = """
当前执行器能启动 App、按可见文字或有明显特征的图案点击、等待页面和截图核验。plan.kind 按可用取证能力分类。
截图核对页面、视觉断言、预设图选中态、按钮状态、选择后的界面变化属于 ui。
manual 只用于真实人工前置、无法通过界面取得的证据或有副作用的操作。
从输入提供的入口开始，为至少一个有依据的正向流程产出完整导航。每条用例从独立启动开始，
每一步核对该时刻的状态；expected 只写最后可观察的状态。进入前的状态放在前置或对应步骤，避免在动作完成后同时断言互斥状态。避免依赖其他用例。navigation 必须覆盖准备导航和用例 steps 中每一次业务点击，包括进入页面后再选择预设图等动作；点击目标采用实际控件原文，最后一次点击后的 visible 写目标页状态。输入有 App 竖屏且使用通用业务控件时，给出 Android、iOS 候选，实测分别取证。
为每条移动 UI 用例额外提供 navigation 对象，键为有资料支持的 android 或 ios。
每端值是从应用启动开始、只通过可见文字入口到达目标的有序数组，每项为
{"label":"单个控件的原文","visible":"点击后可见的具体业务状态"}。
只查看已存在的页面或数据，最后将核对用例 expected。需要输入、提交、外跳、改数据、
真实打印或人工准备而无法由当前步骤证明的场景，省略对应端并写明依赖。
以 PRD 和提供的设计图片为依据。同应用同功能的成功脚本可证明入口。时间阈值、瞬态出现或全程未闪烁要用同步逐帧或事件时间戳证据；当前普通截图执行器不能判定这些项。稳定的最终状态另列可运行的冒烟。
"""
# A tap target must be one visible label, never a model-supplied action or compound instruction.
LABEL = re.compile(r'[\w\u4e00-\u9fff ·（）()《》-]{1,48}')
MUTATION = re.compile(r'删除|清空|支付|购买|下单|提交|发送|确认|确定|取消|开印|开始打印|立即打印|去打印|重打|恢复出厂|解绑|退出登录|保存|授权|安装|升级|充值|同意|分享至|delete|submit|confirm|purchase|send|print now',re.I)


TRANSIENT = re.compile(
        r'\d+(?:\.\d+)?\s*(?:毫秒|ms(?![a-z]))|(?:全程|从未|未出现|不出现|无).{0,12}(?:闪烁|白屏|加载动画)'
        r'|(?:加载中|加载时|慢加载|加载期间|加载过程|渲染完成前|数据返回前).{0,32}(?:动画|烧瓶|加载提示)'
        r'|(?:显示|出现|可见|展示|播放|呈现).{0,20}(?:加载动画|烧瓶图标|正在加载)'
        r'|(?:加载动画|烧瓶).{0,18}(?:出现|消失|展示|持续|可见|显示)'
    , re.I)


def _needs_timing_evidence(case, visible=()):
    plan = case.get('plan', {})
    observations = [case.get('title',''), case.get('precondition',''), case.get('expected',''),
                    *case.get('steps', []), *plan.get('prerequisites', []), *visible]
    return any(TRANSIENT.search(text) or re.search(r'网络限速|控制响应耗时|设置弱网|模拟慢网|同步逐帧|毫秒级计时', text)
               for text in observations if isinstance(text,str))


def prepare(case, app_id, platform, *, observe_home=False):
    plan = case.get('plan') or {}
    paths = case.get('navigation')
    path = paths.get(platform) if isinstance(paths,dict) else None
    if plan.get('kind') != 'ui' or platform not in plan.get('platforms',[]) or not isinstance(path,list) or not (1 <= len(path) <= 12 or (observe_home and not path)):
        return {'ready':False,'reason':'缺少该端可执行的导航路径'}
    expected = case['expected']
    if _needs_timing_evidence(case, [item.get('visible', '') for item in path if isinstance(item, dict)]):
        return {'ready':False,'reason':'该断言需要同步的逐帧画面或时间戳；普通截图无法证明持续时间及瞬态'}
    if re.search(r'初始(?:时|状态|情况下).*?(?:点击|选择|切换).*?后',expected):
        return {'ready':False,'reason':'需要把操作前后的状态分别断言'}
    flow = [{'launch':app_id}]
    roles = ['launch']
    if observe_home:
        if path or not case.get('observation'):
            return {'ready':False,'reason':'只读首页检查不得包含导航'}
        flow.append({'aiWaitFor':case['observation'], 'timeout':SHORT_TIMEOUT_MS})
        roles.append('guard')
    for entry in path:
        if not isinstance(entry,dict) or set(entry) != {'label','visible'}:
            return {'ready':False,'reason':'导航步骤结构不完整'}
        label, visible = entry['label'], entry['visible']
        if not isinstance(label,str) or not LABEL.fullmatch(label) or MUTATION.search(label):
            return {'ready':False,'reason':'该操作超出查看页面的执行范围'}
        if not isinstance(visible,str) or not 3 <= len(visible.strip()) <= 300:
            return {'ready':False,'reason':'缺少点击后的可见预期'}
        flow.extend([{'aiWaitFor':click_target_condition(label),'timeout':SHORT_TIMEOUT_MS},
                     {'aiTap':label},{'aiWaitFor':visible,'timeout':SHORT_TIMEOUT_MS}])
        roles.extend(['guard','business','guard'])
    labels = [item['label'] for item in path]
    for instruction in case.get('steps',[]):
        # A quoted control immediately following a tap/select verb must actually be operated on.
        for match in re.finditer(r'(?:点击|轻点|轻触|选择|点选|切换至|勾选)[^。；，、“「《”」》]{0,16}[“「《]([^”」》]{1,48})[”」》]',instruction):
            label = match.group(1)
            if not any(label in target for target in labels):
                return {'ready':False,'reason':'脚本遗漏业务操作：'+label}
    if flow[-1].get('aiWaitFor') != expected:
        flow.append({'aiWaitFor':expected, 'timeout':SHORT_TIMEOUT_MS})
        roles.append('guard')
    flow.append({'aiAssert':case['expected']})
    roles.append('business')
    source = yaml.safe_dump({'android':{},'tasks':[{'name':case['title'],'flow':flow}]},
                            allow_unicode=True, sort_keys=False, width=65535)
    static = validate_yaml_static_executable(source,strict=True)
    score = score_midscene_yaml_executable(source,generated=True,compiler_roles=[roles])
    dry = dry_run_midscene_yaml(source,app_package=app_id)
    errors = (static['errors'] + static['warnings'] + score['errors'] + dry['errors'])
    if not (static['ok'] and not static['warnings'] and score['ok'] and dry['ok']):
        return {'ready':False,'reason':'；'.join(errors or score['warnings'] or ['脚本未达到执行条件'])[:500]}
    return {'ready':True,'yaml_content':source,'revision':hashlib.sha256(source.encode()).hexdigest(),
            'score':score['score'],'dry_run':dry['mode']}


def build_plan(cfg, design, sid, platform, revision):
    target = cfg.get('generated_targets',{}).get(platform)
    if not target:
        return {'status':'awaiting_qa_target'}
    assets = {}
    deferred = []
    for case in design['cases']:
        script = case.get('scripts',{}).get(platform,{})
        if script.get('ready') and _needs_timing_evidence(case):
            script = {'ready':False,'reason':'该历史脚本缺少时序取证能力'}
        if not script.get('ready'):
            deferred.append({'title':case.get('title',case['id']),
                             'reason':script.get('reason') or '本端没有可执行 UI 步骤'})
            continue
        case_id = 'req-'+sid[:24]+'-'+case['id']+'-'+platform
        assets[case_id] = dict(case_id=case_id,app_package=cfg['app_id'],platform=platform,
            task_name=case['title'],goal=case['title'],expected=case['expected'],status='requirement_script',
            generated_plan=revision,source_id=sid,design_case=case['id'],yaml_content=script['yaml_content'],
            revision=script['revision'])
    if not assets:
        return {'status':'no_admitted_scripts'}
    cases = [{'case_id':a['case_id'],'revision':a['revision']} for a in assets.values()]
    # Start with one case so even a two-case feature has a distinct gated regression phase.
    request = dict(app_id=cfg['app_id'],cases=cases[:1],targets=[dict(target,platform=platform)],
                   notifications={'enabled':False},release_report={'enabled':True})
    return {'smoke':request,'remaining':cases[1:],'assets':assets,'deferred':deferred}


def validate_snapshot(batch, attempt, snapshot):
    from . import requirement_design
    from .ui_case_compiler import compile_ui_case
    from .ui_attempt_progress import stable_step_ids
    meta = snapshot['metadata']
    with requirement_design._db() as db:
        row = db.execute('SELECT plan FROM feishu_qa_plans WHERE owner=? AND app=? AND revision=?',
                         (batch['owner_user_id'],batch['app_id'],meta['generated_plan'])).fetchone()
    if not row:
        return False
    plan = json.loads(row['plan'])
    asset = plan.get('assets',{}).get(attempt['case_id'])
    build = batch['selection'].get('expected_build')
    if not asset or plan['smoke']['targets'] != batch['selection']['targets']:
        return False
    if plan.get('qa_observe') or meta.get('qa_observe'):
        if (not plan.get('qa_observe') or not meta.get('qa_observe') or not asset.get('qa_observe')
                or meta.get('qa_account_mask') != asset.get('qa_account_mask')
                or meta.get('qa_account_mask') != (plan.get('test_plan') or {}).get('account_mask')
                or batch['selection'].get('runtime_environment') != 'qa'
                or batch['selection'].get('cases') != plan['smoke']['cases']):
            return False
    h5 = meta.get('h5_retest')
    if h5:
        if batch['app_id'] != 'com.kfb.model.hd' or build or h5 != plan.get('h5_retest') or h5 != asset.get('h5_retest'):
            return False
    elif not build or plan.get('build') != build or meta.get('release_scope') != asset.get('release_scope'):
        return False
    source = asset['yaml_content']
    revision = hashlib.sha256(source.encode()).hexdigest()
    if (revision != attempt['case_revision'] or source != snapshot['source_yaml'] or
            asset['platform'] != attempt['platform']):
        return False
    compiled = compile_ui_case({'yaml_content':source,'step_ids':stable_step_ids(asset['case_id'],revision,source)},
                               attempt['target_resolution'])
    return compiled['ok'] and compiled == attempt['compiled_case']


def installed_qa(owner, username, sid, design_id, platform, expected_version):
    """Exercise an owned workbench design against a server-registered QA device."""
    from . import requirement_design, requirement_intake as intake, feishu_build_plan
    from .ui_execution_contract import require_ui_actor, resolve_ui_target
    from .operation_attribution import current_actor
    source, report = requirement_design.completed_design(owner,sid,design_id)
    ref = source.get('requirement_ref') or {}
    if ref.get('source') != 'workbench' or report['status'] != 'completed':
        raise ValueError('请选择本账号已完成设计的工作台需求')
    app = ref['app_id']
    actor = current_actor()
    require_ui_actor(actor, app_id=app)
    config = requirement_design._root() / 'requirement-qa-targets.json'
    targets = json.loads(config.read_text()) if config.is_file() else {}
    target = targets.get(app,{}).get(platform)
    if not target:
        raise ValueError('该应用尚未登记此平台的 QA 测试机')
    selection = dict(target,platform=platform)
    resolved = resolve_ui_target(app,selection,actor)
    versions = (resolved.get('device_snapshot') or {}).get('app_versions',[])
    if not resolved.get('ok') or len(versions)!=1 or versions[0].get('installed') is not True:
        raise ValueError('无法核对指定 QA 机上的应用版本')
    v = versions[0]
    build = dict(package=resolved['target_package'],version_name=str(v['version_name']),
                 version_code=str(v['version_code']),build_id='installed-'+str(v['version_code']),environment='qa')
    if expected_version != build['version_name']+' ('+build['version_code']+')':
        raise ValueError('机上 QA 版本已经变化，请核对后重新发起')
    event = dict(ref,title=source['title'],acceptance_criteria=[c['text'] for c in source['clauses']])
    cfg = dict(user_id=owner,username=username,app_id=app,generated_targets={platform:target})
    identity = dict(build,source_id=sid,design_id=design_id,target=selection)
    return feishu_build_plan.submit_design(cfg,event,sid,platform,identity,report['result'],origin='workbench')


def recover_passed_smoke(owner, source, result):
    """Reuse a tested navigation only for its original owner, immutable material and verified platform."""
    from . import requirement_design, requirement_coverage, ui_execution_store
    from contextlib import closing
    import sqlite3
    if source.get('design_target') == 'desktop_client' or not result.get('coverage') or not source.get('requirement_ref'):
        return
    cases = result['cases']
    if any('冒烟' in c['title'] and any(s.get('ready') for s in c.get('scripts', {}).values()) for c in cases):
        return
    slot = next((i for i,c in enumerate(cases) if '冒烟' in c['title'] and not c.get('rule_instance')), None)
    if slot is None:
        return
    history = ui_execution_store.default_db_path()
    if not history.is_file():
        return
    sid = source['id']
    with closing(sqlite3.connect(history.as_uri() + '?mode=ro', uri=True)) as db, requirement_design._db() as designs:
        observed = db.execute("""SELECT a.case_id,a.platform,a.case_revision,b.ui_batch_id
            FROM case_attempts a JOIN batches b ON b.ui_batch_id=a.ui_batch_id
            WHERE b.owner_user_id=? AND b.app_id=? AND a.status='passed' AND a.attempt_no=1
            AND b.status='passed' AND a.case_id LIKE ? ORDER BY b.created_ns DESC LIMIT 32""",
            (owner, source['app'], 'req-'+sid[:24]+'-%')).fetchall()
        if not observed:
            return
        for row in designs.execute("""SELECT result FROM designs WHERE owner=? AND source=? AND status='completed'
                ORDER BY finished DESC LIMIT 12""", (owner, sid)):
            design = json.loads(row['result'])
            for case in design.get('cases', []):
                if '冒烟' not in case['title'] or _needs_timing_evidence(case):
                    continue
                verified = {}
                receipts = {}
                for case_id, platform, revision, batch in observed:
                    script = case.get('scripts',{}).get(platform,{})
                    if (case_id != 'req-'+sid[:24]+'-'+case['id']+'-'+platform or not script.get('ready')
                            or hashlib.sha256(script['yaml_content'].encode()).hexdigest()!=revision
                            or script.get('revision')!=revision or TRANSIENT.search(script['yaml_content'])):
                        continue
                    verified[platform] = script
                    receipts.setdefault(platform, batch)
                if not verified:
                    continue
                current = cases[slot]
                audited = bool({'embedded_prd_audit', 'audit_sha256'}.intersection(result.get('evidence', {})))
                if audited or any(item.get('api_scenarios') or item.get('api_outcome_gaps')
                                  for item in [case, *cases]):
                    # Never replace the audited case, its point or its rule matrix.
                    # Only borrow scripts whose business inputs still match exactly.
                    keys = ('title', 'precondition', 'steps', 'expected', 'source_refs', 'plan', 'api_scenarios', 'api_outcome_gaps')
                    plan = current.get('plan') or {}
                    if (plan.get('kind') != 'ui' or (audited and not requirement_coverage.audit_complete(result))
                            or any(current.get(k) != case.get(k) for k in keys)):
                        continue
                    platforms = [p for p in ('android', 'ios') if p in verified and p in plan.get('platforms', ())]
                    if not platforms:
                        continue
                    current.setdefault('scripts', {}).update({p: verified[p] for p in platforms})
                    current['prior_navigation_batches'] = {p: receipts[p] for p in platforms}
                    return
                point_id = 'VerifiedEntry'
                used = {p['id'] for p in result['points']}
                while point_id in used:
                    point_id += '_'
                refs = case.get('source_refs',[])
                if not refs:
                    continue
                result['points'].append(dict(id=point_id,title=case['title'],expected=case['expected'],refs=refs))
                cases[slot] = dict(case,id=current['id'],point_ids=[point_id],scripts=verified,
                                   prior_navigation_batches=receipts)
                covered = {p for c in cases for p in c['point_ids']}
                result['checks']['uncovered_point_ids'] = [p['id'] for p in result['points'] if p['id'] not in covered]
                previous = result['coverage']
                requirement_coverage.attach(result,source,requirement_coverage.inventory(source))
                for key in ('page_case_ids','page_batches'):
                    if key in previous:
                        result['coverage'][key] = previous[key]
                return
