"""Bind a reviewed external suite to a read-only plan without altering shared baselines."""
from contextlib import closing
from hashlib import sha256
import json
import re
import sqlite3

from . import feishu_build_plan, feishu_wiki_acceptance as docs, mobile_build_groups
from . import requirement_design, requirement_scripts, reviewed_case_scripts, workbench_design_materials as materials
from .mobile_ui_edition import APP_EDITIONS


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def approval_key(cfg, story, version, document):
    return digest([cfg['user_id'], cfg['project_key'], cfg['app_id'], story, version, document])


def material_scope(cfg, story, version, item, db):
    """Reuse only the original single-document grant on the same owned project/story/version."""
    if (str(item.get('id')) != story or item.get('project_key') != cfg['project_key']
            or item.get('work_item_type_key') != 'story' or cfg.get('acceptance_field') == 'description'):
        return None
    field = materials.document_field(cfg)
    if field != cfg.get('acceptance_field') or sum(f.get('field_key') == field for f in item['fields']) != 1:
        return None
    try:
        url = materials._document_link(cfg, item, None)
        docs.wiki_reference(url)
    except ValueError as exc:
        if str(exc) != 'prd_document_out_of_scope':
            return None
    else:
        return None
    doc = docs.document_digest(url)
    key = approval_key(cfg, story, version, doc)
    # Older reviews may predate design receipts. An explicit grant for that exact link
    # is a server-side marker, never a URL, token or client-provided permission.
    marker = requirement_design._root() / 'reviewed-prd' / key
    if marker.is_file() and not marker.is_symlink() and marker.read_bytes() == key.encode():
        return doc
    nodes = [n for n in item['workflow_infos']['workflow_nodes']
             if n.get('name') == '测试用例设计' and n.get('actual_finish_time')]
    if len(nodes) != 1 or not nodes[0].get('id'):
        return None
    config = json.dumps([cfg['project_key'], cfg['app_id']])
    rows = db.execute("""SELECT result FROM requirement_commands
           WHERE owner=? AND config_key=? AND story=? AND intent='design_cases'""",
           (cfg['user_id'], config, story))
    for row in rows:
        data = json.loads(row[0])
        if (data.get('status') != 'completed' or (data.get('selection') or {}).get('planning_version_id') != version
                or data.get('title') != item['name']):
            continue
        pin = data.get('manual_prd_scope') or {}
        if ((str(pin.get('node')) == str(nodes[0]['id']) and pin.get('digest') == doc)
                or (str(data.get('daily_design_node')) == str(nodes[0]['id']) and data.get('daily_prd') == doc)):
            return doc
    return None


def notices(version):
    """Read only authenticated mobile notice details. Never pick the most recent duplicate."""
    path = mobile_build_groups.DATABASE
    if not path.is_file():
        return None
    try:
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=1)) as db:
            db.row_factory = sqlite3.Row
            return [dict(r) for r in db.execute("""SELECT platform,edition,code,build,message_id,created,url,release_note FROM mobile_notice_details
                               WHERE version=? ORDER BY created DESC,message_id""", (version,))]
    except sqlite3.Error:
        return None


def match_build(event, platform, package, version, code, records, messages):
    from .requirement_auto_smoke import PACKAGES, HD
    edition = 'tablet' if package == PACKAGES[HD,platform] else 'phone'
    matching = [r for r in records if r.get('platform') == platform and r.get('package') == package]
    if matching:
        if (len(matching) != 1 or matching[0].get('environment') != 'qa'
                or matching[0].get('version_name') != version or str(matching[0].get('version_code')) != code
                or not matching[0].get('build_id')):
            return None, '已登记的 QA 发包和设备不一致，请核对安装版本'
        return {k:str(matching[0][k]) for k in ('package','version_name','version_code','environment','build_id')}, '需求 QA 回执已匹配'
    group = [(str(r['build']), str(r['release_note'] or '')) for r in messages or []
             if (r['platform'],r['edition'],str(r['code'])) == (platform,edition,code)]
    candidates = sorted({n for n,_ in group if re.fullmatch(r'\d{1,12}', n)})
    related = {n for n,note in group if n in candidates and (
        re.search(r'(?<!\d)'+re.escape(event['requirement_id'])+r'(?!\d)',note)
        or (len(event['title']) >= 5 and event['title'] in note))}
    label = '发包记录暂不可读' if messages is None else '未找到同端发包'
    if candidates:
        label = '同版本发包 '+ '、'.join(candidates)
        if len(related) == 1:
            label += '，需求匹配 '+next(iter(related))
    # Even one matching notice doesn't prove what was installed. Only a QA check
    # on the actual app is permitted. Never attribute its result to a release build.
    return dict(package=package, version_name=version, version_code=code,
                environment='installed', build_id='installed-'+code), label+' · 已装包验证，发包待核'


def choices(messages, platform, edition, version):
    options = []
    for row in messages or ():
        if (row['platform'] != platform or row['edition'] != edition
                or not re.fullmatch(r'om_[A-Za-z0-9]{1,96}', row['message_id'])
                or not mobile_build_groups.PAGE.fullmatch(row['url'])
                or not re.fullmatch(r'[0-9]{1,12}', str(row['code']))
                or not re.fullmatch(r'[0-9]{1,12}', str(row['build']))):
            continue
        # Never serialize notification bodies, which can contain install credentials.
        options.append(dict(mid=row['message_id'], number=str(row['build']), code=str(row['code']),
                           version=version, created=row['created'], url=row['url']))
    return options


def overlay_supported(target, platform, caps):
    from .mobile_build_retest import DEVICES, P40
    rules = [DEVICES[platform]] + ([P40] if platform == 'android' else [])
    return caps.get('mobile_release_overlay') == 1 and any(
        (device, runner) == (target['device_id'], target['runner_id']) for _,device,runner,_ in rules)


def prepare(nodes, event, app, platform):
    cases = []
    evidence = []
    for code, raw in nodes.items():
        case = reviewed_case_scripts.compile_case(raw, event['acceptance_criteria'], app, platform)
        script = case['scripts'][platform]
        info = dict(id=code, ready=False, edition=case['edition'])
        if not script['ready']:
            info['reason'] = script['reason']
        elif len(cases) == 3:
            info['reason'] = '超过首批三条，保留待测'
        else:
            cases.append(case)
            scope = ('仅核验问卷弹窗的标题、评分区、默认态及关闭入口，未核验后台计数和冷却周期'
                     if case.get('observation') else '只读核验页面展示')
            info.update(ready=True, reason=case['edition']+' · '+scope)
        evidence.append(info)
    return cases, evidence


def submit(actor, event, version_id, suite, target, app, platform, build, cases, replay, install=None, *, preflight_only=False, test_plan=None):
    from . import ui_execution_service as execution
    edition = APP_EDITIONS.get(app)
    if (not edition or not 1 <= len(cases) <= 3 or
            any(c.get('edition') != edition or not c['scripts'].get(platform, {}).get('ready') for c in cases)):
        raise ValueError('invalid_smoke_plan')
    sid = digest([actor['user_id'], event['source'], event['requirement_id'], version_id,
                  event['revision'], suite['id'], suite['revision']])
    if install and preflight_only:
        raise ValueError('install_requires_confirmation')
    if install:
        # Existing Runner overlay jobs admit exactly one first case on a registered phone.
        if app != 'com.kfb.model' or install['version'] != build['version_name']:
            raise ValueError('install_scope_changed')
        build = dict(build, environment='qa', build_id=install['mid'], version_code=install['code'])
        cases = [dict(cases[0], id='overlay-smoke')]
    revisions = [(c['id'],c['scripts'][platform]['revision']) for c in cases]
    identity = [sid, app, platform, target, build, revisions, replay, 'qa_observe_v1']
    if test_plan:
        if test_plan['story'] != event['requirement_id'] or test_plan['version'] != str(version_id):
            raise ValueError('test_plan_changed')
        identity.append(digest(test_plan))
    revision = digest(identity)
    cfg = dict(app_id=app, generated_targets={platform:target})
    plan = requirement_scripts.build_plan(cfg, dict(cases=cases), sid, platform, revision)
    if len(plan.get('assets', {})) != len(cases):
        raise ValueError('script_count_changed')
    plan['smoke']['cases'].extend(plan.pop('remaining'))
    plan.update(build=build, remaining=[], qa_observe=True, suite=suite['id'], story=event['requirement_id'])
    if test_plan:
        # Keep the operator's scope and AI checklist with the immutable execution plan.
        # Only the account guard is executable. Never append free text to Runner actions.
        plan['test_plan'] = test_plan
    for asset in plan['assets'].values():
        asset['qa_observe'] = True
        if test_plan and test_plan.get('account_mask'):
            asset['qa_account_mask'] = test_plan['account_mask']
    if install:
        from . import mobile_release_replay as release
        scope = dict(message_id=install['mid'], version=install['version'], code=install['code'],
                     url=install['url'], build=install['number'], platform=platform, revision=revision,
                     runner=target['runner_id'], device=target['device_id'], package=build['package'],
                     purpose='workbench-special', requirement_id='', requirement_ids=[event['requirement_id']])
        with closing(sqlite3.connect(mobile_build_groups.DATABASE.as_uri()+'?mode=rw', uri=True, timeout=3)) as db:
            release.schema(db)
            if release.freeze(db,'workbench-special:'+revision,actor['user_id'],lambda:scope) != scope:
                raise ValueError('overlay_scope_changed')
    frozen = feishu_build_plan.freeze_script_plan(actor['user_id'], app, revision, lambda _:plan)
    if frozen != plan:
        raise ValueError('script_snapshot_changed')
    token = requirement_scripts.active_assets.set(frozen['assets'])
    try:
        request = dict(frozen['smoke'], expected_build=build, runtime_environment='qa')
        if preflight_only:
            return execution.preflight_ui_batch(actor, request)
        return execution.create_ui_batch(actor, request, 'reviewed-'+revision)['ui_batch_id']
    finally:
        requirement_scripts.active_assets.reset(token)


def reviewed_targets(cfg, item, actor, prior, result, event, nodes, targets, runners,
                     records, messages, ticket, *, preview):
    """Resolve all candidates before allowing any batch creation. Never auto-install a build."""
    from . import requirement_auto_smoke as auto
    from .ui_execution_contract import AccessDenied

    version = result['auto_version']
    selection = prior['selection']
    test_plan = prior.get('test_plan')
    if selection.get('test_plan_revision') != (digest(test_plan) if test_plan else None):
        return dict(status='stage_changed')
    account = (test_plan or {}).get('account_mask')
    suite = result['auto_cases']
    queued = []
    install_only = []
    fingerprint = []
    for app, platform in targets:
        try:
            auto.require_ui_actor(actor, permission='ui.view' if preview else 'ui.execute', app_id=app)
        except AccessDenied:
            result['auto_targets'].append(dict(label=platform+(' HD' if app == auto.HD else ''), state='缺应用权限'))
            continue
        entry, found = auto._target(actor, runners, cfg, app, platform, version)
        result['auto_targets'].append(entry)
        edition = 'tablet' if app == auto.HD else 'phone'
        options = choices(messages, platform, edition, version)
        different = False
        if not found and options and entry['state'] == '没有匹配版本的在线设备':
            older, candidate = auto._target(actor, runners, cfg, app, platform, None)
            if candidate:
                entry.update(older)
                entry['state'] = '当前安装与需求版本不符，请选择安装版本'
                found, different = candidate, True
        cases, entry['scripts'] = prepare(nodes, event, app, platform)
        entry.update(app_id=app, platform=platform, choices=options)
        fingerprint.append([app, platform, found, options, [c['scripts'][platform]['revision'] for c in cases]])
        if not found:
            continue
        target, code = found
        caps = runners[target['runner_id']].get('capabilities') or {}
        build, entry['match'] = match_build(event, platform, auto.PACKAGES[app,platform],
                                            version, code, records, messages)
        fingerprint[-1].append(build)
        if app == auto.HD:
            fingerprint[-1].append(caps.get('qa_hd_environment_v1'))
            if not different and caps.get('qa_hd_environment_v1') != 1:
                entry['state'] = '平板执行器需更新后才能识别 HD 版环境和登录状态'
                continue
        if account and caps.get('qa_account_check_v1') != 1:
            entry['state'] = '执行器需要更新后才能核验指定账号'
            continue
        if different:
            entry['match'] = '目标 V'+version+' · 需要安装后复查'
            fingerprint[-1].append(entry['build'])
            if (cases and app == auto.PHONE and not any(r.get('platform') == platform for r in records)
                    and caps.get('qa_observe_v1') == 1 and caps.get('mobile_environment_check') == 1
                    and overlay_supported(target, platform, caps)):
                entry['can_install'] = True
                install_only.append((entry, target, build, cases))
            continue
        if not build:
            entry['state'] = entry['match']
        elif not cases:
            entry['state'] = '暂无可执行的只读步骤，请查看逐条原因'
        elif caps.get('qa_observe_v1') != 1 or caps.get('mobile_environment_check') != 1:
            entry['state'] = '请更新执行器以支持只读环境检查'
        else:
            entry['can_install'] = app == auto.PHONE and overlay_supported(target, platform, caps)
            entry['state'] = '可运行 '+str(len(cases))+' 条，先核对 QA、网页环境和登录状态'
            queued.append((entry, target, build, cases))
    confirmation = digest([ticket, event['revision'], suite['revision'], fingerprint])
    result['ready_targets'] = len(queued)
    if preview:
        result['status'] = 'auto_smoke_preview'
        if selection['completed_smoke']:
            result.update(status='confirm_smoke_replay', smoke_confirmation=confirmation)
        return result
    if selection['completed_smoke'] and prior.get('smoke_confirmation') != confirmation:
        return dict(status='stage_changed')
    install_id = selection.get('install_notice')
    install = None
    if install_id is not None:
        selected = [(row, option) for row in queued + install_only if row[0]['can_install']
                    for option in row[0]['choices'] if option['mid'] == install_id]
        if not selection['completed_smoke'] or len(selected) != 1:
            return dict(status='stage_changed')
        row, install = selected[0]
        for other in queued:
            if other is not row:
                other[0]['state'] = '本次仅执行所选安装端'
        queued = [row]
    for entry, target, build, cases in queued:
        try:
            batch_id = submit(actor, event, selection['planning_version_id'], suite, target, entry['app_id'],
                              entry['platform'], build, cases, result.get('replay_after'), install, test_plan=test_plan)
        except (ValueError, OSError, RuntimeError, sqlite3.Error, AccessDenied) as exc:
            entry['state'] = '批次未确认，请刷新核对设备或构建（'+str(getattr(exc,'code',type(exc).__name__))+'）'
            continue
        if install:
            entry.update(install_number=install['number'], match='已选 Build '+install['number'])
            entry['scripts'] = [dict(e,ready=False,reason='安装验证仅执行第一条') if e['ready']
                                and e['id'] != cases[0]['id'] else e for e in entry['scripts']]
        entry.update(batches=[batch_id], state='已下发，待环境核验')
        result['status'] = 'auto_smoke_submitted'
    return result


def environment_hint(text):
    for word, hint in (
            ('系统锁屏', '设备处于系统锁屏，请解锁并保持亮屏后重试'),
            ('仅显示前 3 后 2 位', '此版本仅显示手机号前 3 后 2 位，需核对本次登录确认和指定账号'),
            ('平板设置页', '未能安全定位平板设置页的空白区域，请检查遮挡及 HD 版布局'),
            ('平板应用或网页未处于 QA', '请核对 HD 版测试选项、接口和网页地址，未变更环境'),
            ('评分弹窗遮挡', '评分弹窗挡住设置页。未关闭或提交，也未将弹窗计为测试通过'),
            ('账户与安全页未显示', '请检查设置中账户与安全页的手机号显示，未切换账号'),
            ('活动画面', '活动图与已核对的样式不符，未点击，请先检查首页遮挡'),
            ('活动弹窗', '活动弹窗未能安全关闭，请检查首页遮挡'),
            ('未确认开发者授权', '请核对本机对应应用的开发者授权配置，未重复提交'),
            ('授权配置', '请核对本机对应应用的开发者授权配置，未重复提交'),
            ('开发者授权页已变化', '授权页面发生变化，已停止输入，请检查设备前台及键盘'),
            ('开发者授权', '无法查看环境，请先在应用内完成开发者授权'),
            ('未显示「我的」或「设置」', '未找到「我的」或「设置」，请检查登录状态、首页遮挡及平板入口'),
            ('定位「我的 → 设置」', '未找到「我的 → 设置」，请检查登录状态及首页遮挡'),
            ('家长手机号与指定账号不一致', '请核对平板设置里的家长手机号与本次测试说明，未切换账号'),
            ('与指定账号不一致', '当前登录账号与测试说明不一致，请核对后重试，未切换账号'),
            ('读取到多个账号', '页面出现多个账号或不同的号码格式，请核对账号行后重试'),
            ('未读取到指定账号', '请检查设置页的手机号是否显示完整，未切换账号'),
            ('指定账号', '未能核实资料页上的指定账号，请核对本机登录账号'),
            ('未处于 QA','请核实测试接口和网页环境，未切换环境'),
            ('授权','需在本机核实该应用的环境查看权限'),
            ('登录','请在 QA 使用可触发此场景的测试账号登录'),
            ('应用设置','请检查应用是否在前台、设备是否已解锁'),
            ('环境设置','请核对当前版本的环境设置入口'),
            ('环境开关','请核对当前版本的环境开关'),
            ('安装','请核对安装页、构建及设备签名')):
        if word in text:
            return hint
    return '请打开批次核对设备与环境预检记录'


def install_verified(batch, entry):
    from .mobile_release_replay import _receipt
    try:
        receipt = _receipt(batch)
    except (TypeError, ValueError, AttributeError):
        return False
    if not isinstance(receipt, dict):
        return False
    build = batch['selection'].get('expected_build') or {}
    return (receipt.get('verified') is True and receipt.get('mode') == 'upgrade'
            and receipt.get('build') == entry['install_number'] and receipt.get('package') == build.get('package')
            and receipt.get('message_id') == build.get('build_id') and receipt.get('version') == build.get('version_name')
            and str(receipt.get('code')) == build.get('version_code') and receipt.get('job_id')
            and any(a.get('job_id') == receipt['job_id'] and a.get('device_id') == receipt.get('device')
                    for a in batch['case_attempts']))
