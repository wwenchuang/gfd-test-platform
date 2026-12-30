"""Match an owned, handed-off story to reviewed mobile smoke evidence. No node writes."""
import json
import re
import sqlite3
from zipfile import BadZipFile
from . import agiletc_requirement_sync as tc, feishu_build_plan as builds
from . import feishu_project_client as project, requirement_qa_report, runner_service
from . import requirement_version_scope as scope, reviewed_smoke_plan as reviewed_plan
from . import mobile_ui_edition as ui_edition
from .feishu_requirement_sync import _item
from .my_test_versions import AGILETC, _link, _relations
from .ui_execution_contract import require_ui_actor, resolve_ui_target

PHONE = 'com.kfb.model'
HD = 'com.kfb.model.hd'
PACKAGES = {(PHONE, 'ios'): 'com.kfb.3d', (HD, 'ios'): 'com.kfb.3dhd',
            (PHONE, 'android'): PHONE, (HD, 'android'): HD}


def editions(title, fields):
    labels = [f for f in fields if f.get('field_name') in ('平台', '测试平台')]
    if len(labels) != 1:
        return []
    platforms = scope._platforms(labels[0].get('field_value'))
    if not platforms or not platforms.issubset(scope.MOBILE):
        return []
    editions_requested = ui_edition.editions_in_text(title) or {ui_edition.PHONE}
    apps = [app for app in (PHONE, HD) if ui_edition.APP_EDITIONS[app] in editions_requested]
    return [(app, platform) for app in apps for platform in scope.MOBILE if platform in platforms]


def case_set(item):
    links = set()
    for field in item['fields']:
        name = str(field.get('field_name', '')).lower().replace(' ', '')
        if name not in ('全量用例', 'ios冒烟链接', 'android冒烟链接'):
            continue
        url = field.get('field_value')
        if isinstance(url, dict):
            url = url.get('link') or url.get('url')
        if url:
            if not isinstance(url, str) or not AGILETC.fullmatch(url):
                raise ValueError('invalid_case_link')
            links.add(url)
    if len(links) != 1:
        raise ValueError('case_link_missing_or_conflicting')
    url, = links
    line, case = url.split('/')[-4:-2]
    detail = tc._case_detail(tc.DEFAULT_CASE_PLATFORM_BASE_URL, case, timeout=8)
    target = _link(item, 'story', str(item['id']))
    if (not target or detail.get('requirementId') != target or detail.get('id') != int(case)
            or detail.get('productLineId') != int(line)):
        raise ValueError('case_story_mismatch')
    # External mind maps are evidence only. Never turn raw labels into Runner actions.
    outline = tc.persisted_outline(int(case))
    # Keep only the normalized edition, never copy directory text into actions.
    stack = [(outline, frozenset())]
    nodes = {}
    cases, smoke = set(), set()
    while stack:
        (title, children), inherited = stack.pop()
        branch = ui_edition.edition_from_text(title)
        current = inherited | {branch} if branch else inherited
        # "APP" alone is ambiguous. A sibling Pad folder makes the split explicit.
        paired = any(ui_edition.edition_from_text(name) == ui_edition.TABLET
                     and not re.match(r'^\s*TC-\d+', name, re.I) for name, _ in children)
        for child in children:
            phone = paired and child[0].strip().upper() in ('APP', 'APP端', 'APP版', '【APP】', '[APP]')
            stack.append((child, current | {ui_edition.PHONE} if phone else current))
        code = re.match(r'^\s*(TC-\d+)\b', title, re.I)
        if code:
            key = code[1].upper()
            if key in cases:
                raise ValueError('duplicate_case_number')
            cases.add(key)
            if re.search(r'flag\s*=\s*冒烟(?:\s|$)', title):
                smoke.add(key)
                nodes[key] = (title, children, tuple(sorted(inherited)))
    return dict(url=url, id=case, total=len(cases), smoke=sorted(smoke),
                revision=reviewed_plan.digest(outline), _nodes={k:nodes[k] for k in sorted(nodes)})


def device_options(runners, app, platform, version, pinned=None):
    result = []
    package = PACKAGES[app, platform]
    for rid, runner in runners.items():
        if not runner.get('online'):
            continue
        for d in runner.get('devices') or []:
            if d.get('platform') != platform or d.get('status') not in ('online','device'):
                continue
            target = dict(runner_id=rid, device_id=d.get('device_id'))
            if pinned and target != pinned:
                continue
            model = str(d.get('model', ''))
            if platform == 'ios' and not model.startswith('iPad' if app == HD else 'iPhone'):
                continue
            if platform == 'android':
                hardware = ui_edition.device_edition(model)
                if hardware and hardware != ui_edition.APP_EDITIONS[app]:
                    continue
                screen = re.fullmatch(r'(\d+)x(\d+)', str(d.get('resolution','')))
                density = str(d.get('density',''))
                if screen and density.isdigit() and int(density):
                    tablet = min(map(int,screen.groups())) * 160 >= 600 * int(density)
                    if tablet != (app == HD):
                        continue
                elif any(a.get('installed') and a.get('package') == (PHONE if app == HD else HD)
                         for a in d.get('installed_apps',[])):
                    continue
            installed = [a for a in d.get('installed_apps', []) if a.get('package') == package
                         and a.get('installed') is True and a.get('version_name') and (version is None or a.get('version_name') == version)]
            if len(installed) == 1 and installed[0].get('version_code'):
                result.append((target, d, str(installed[0]['version_code'])))
    return result


def _version(item, cfg, headers, expected):
    if requirement_qa_report.planning_version(item) != expected:
        return None
    relations = set(_relations(item, cfg['project_key']))
    if len(relations) != 1:
        return None
    kind, version = relations.pop()
    rows = project.project_post(f"/open_api/{cfg['project_key']}/work_item/{kind}/query",
        dict(work_item_ids=[int(version)], fields=['name']), headers=headers)['data']
    if len(rows) != 1 or str(rows[0].get('id')) != expected or rows[0].get('project_key') != cfg['project_key']:
        return None
    labels = re.findall(r'(?<![\d.])\d+\.\d+\.\d+(?![\d.])', rows[0].get('name') or '')
    return labels[0] if len(labels) == 1 else None


def _target(actor, runners, cfg, app, platform, version):
    entry = dict(label={('ios', PHONE):'iPhone', ('ios', HD):'iPad',
                        ('android', PHONE):'Android 手机', ('android', HD):'Android 平板'}[platform,app])
    pinned = cfg.get('generated_targets', {}).get(platform) if app == cfg['app_id'] else None
    candidates = device_options(runners, app, platform, version, pinned)
    if len(candidates) != 1:
        entry['state'] = '多台匹配，等待确认' if candidates else '没有匹配版本的在线设备'
        return entry, None
    target, device, code = candidates[0]
    actual = next(a['version_name'] for a in device['installed_apps'] if
                  a.get('package') == PACKAGES[app, platform] and a.get('installed') is True)
    entry.update(model=device.get('label') or device.get('model'), build=str(actual)+' ('+code+')')
    resolved = resolve_ui_target(app, dict(target, platform=platform), actor)
    if not resolved['ok'] or resolved['target_package'] != PACKAGES[app, platform]:
        entry['state'] = '执行条件未满足 · '+((device.get('preflight') or {}).get('reason') or
                resolved.get('block_code') or '应用映射冲突')
        return entry, None
    if device.get('usage_status') not in ('idle', None):
        entry['state'] = '设备尚未空闲'
        return entry, None
    entry['state'] = '设备已匹配，待核对 QA 构建与脚本'
    return entry, (target, code)


def check(cfg, story, prior, actor, read_story, *, preview=False):
    from . import requirement_environment
    require_ui_actor(actor, permission='ui.view' if preview else 'ui.execute', app_id=cfg['app_id'])
    if problem := requirement_environment.qa_blocker(prior):
        return problem
    selection = prior['selection']
    headers = project.project_headers()
    item = read_story(cfg, story, [], headers)
    from .requirement_version_case_design import _node_snapshot
    from . import requirement_intake, requirement_command_jobs
    node_id = selection['auto_smoke_node']
    done = selection['completed_smoke']
    node = _node_snapshot(item, '测试冒烟', headers['X-USER-KEY'], node_id)
    if (node['status'] != ('completed' if done else 'active') or node_id not in cfg['current_node_ids']
            or item['name'] != prior['title'] or cfg['app_id'] != PHONE or cfg['work_item_type_key'] != 'story'
            or cfg['mode'] != 'qa_build_smoke' or actor['user_id'] != cfg['user_id']):
        return dict(status='stage_changed')
    if node.get('owner') != 'assigned':
        return dict(status='auto_smoke_blocked', reason='测试冒烟节点负责人不匹配或尚未核实')
    if requirement_qa_report.planning_version(item) != selection['planning_version_id']:
        return dict(status='qa_version_unverified')
    version = _version(item, cfg, headers, selection['planning_version_id'])
    try:
        with requirement_intake._db() as db:
            requirement_command_jobs._schema(db)
            pin = reviewed_plan.material_scope(cfg, story, selection['planning_version_id'], item, db)
            history = previous_batches(db, cfg['user_id'], cfg, story, selection['planning_version_id'], version)
    except (sqlite3.Error, ValueError, TypeError, AttributeError):
        return dict(status='auto_smoke_unverified')
    if history:
        from .ui_execution_service import get_ui_batch
        existing = dict(status='auto_smoke_exists', smoke_history=history)
        if not done or not version:
            return existing
        for batch_id in history:
            if not re.fullmatch(r'uib_[a-f0-9]{32}', batch_id):
                return existing
            batch = get_ui_batch(actor, batch_id)
            if (not batch or batch.get('owner_user_id') != cfg['user_id']
                    or batch.get('app_id') not in {PHONE,HD} or not batch.get('execution_settled')
                    or batch.get('stop_pending')):
                return existing
        # The same confirmation can create only one new generation of smoke batches.
        # A changed or still running history invalidates stale presses from other tabs.
        import hashlib
        marker = hashlib.sha256(json.dumps(history).encode()).hexdigest()
        if not preview and selection.get('replay_after') != marker:
            return existing
        prior = dict(prior, selection=dict(selection, replay_after=marker))
    elif selection.get('replay_after'):
        return dict(status='auto_smoke_unverified')
    confirmation = ticket(cfg,story,prior,item)
    if not version:
        return dict(status='qa_version_unverified')
    targets = editions(item['name'], item['fields'])
    if not targets:
        return dict(status='auto_smoke_blocked', reason='飞书平台字段缺失、冲突或包含未支持的端')
    result = dict(status='auto_smoke_blocked', auto_version=version, auto_targets=[])
    if history:
        result.update(smoke_history=history, replay_after=marker)
    nodes = {}
    try:
        result['auto_cases'] = case_set(item)
        nodes = result['auto_cases'].pop('_nodes', {})
    except (ValueError, KeyError, RuntimeError, OSError, BadZipFile):
        result['reason'] = '需核对飞书用例链接及 AgileTC 需求归属'
    runners = runner_service.list_runners()
    event = None
    if result.get('auto_cases') and not result['auto_cases']['smoke']:
        result['reason'] = '关联用例中未找到明确的冒烟标记'
    if result.get('auto_cases') and result['auto_cases']['smoke']:
        try:
            from .feishu_wiki_acceptance import assigned_document
            with assigned_document(pin):
                event, _ = _item(cfg, item, story)
        except (ValueError, OSError, RuntimeError):
            result['reason'] = '当前需求材料不可读，无法核对脚本版本'
    records = builds.current_builds(cfg, event) if event else []
    workflow = (item.get('workflow_infos') or {}).get('workflow_nodes') or []
    reviewed = {n.get('name') for n in workflow if n.get('actual_finish_time')}
    if nodes and event and {'测试用例设计','测试用例评审'}.issubset(reviewed):
        messages = reviewed_plan.notices(version)
        # Keep the authored, verified path for existing bound designs.
        if prior.get('test_plan') or not records or not cfg.get('qa_packages') or any(a == HD for a,p in targets):
            return reviewed_plan.reviewed_targets(cfg, item, actor, prior, result, event, nodes,
                targets, runners, records, messages, confirmation, preview=preview)
    if (prior.get('test_plan') or {}).get('account_mask'):
        return dict(result, reason='当前任务无法核验指定测试账号，未下发')
    if selection.get('install_notice') or (done and not preview and prior.get('smoke_confirmation') != confirmation):
        return dict(status='stage_changed')
    for app, platform in targets:
        from .ui_execution_contract import AccessDenied
        try:
            require_ui_actor(actor, permission='ui.view' if preview else 'ui.execute', app_id=app)
        except AccessDenied:
            result['auto_targets'].append(dict(label=platform+' HD', state='平板应用权限待核实'))
            continue
        entry, found = _target(actor, runners, cfg, app, platform, version)
        result['auto_targets'].append(entry)
        if not event and found:
            entry['state'] = result['reason']
        if not found or not event:
            continue
        target, code = found
        matches = [b for b in records if b.get('platform') == platform and b.get('version_name') == version
                   and str(b.get('version_code')) == code and b.get('environment') == 'qa'
                   and b.get('package') == PACKAGES[app,platform]]
        if len(matches) != 1:
            entry['state'] = '缺本需求对应的 QA 发包回执，未执行'
            continue
        if app != cfg['app_id'] or cfg.get('qa_packages', {}).get(platform) != PACKAGES[app,platform]:
            entry['state'] = '缺本端独立的 QA 环境校验，未执行'
            continue
        if not {'测试用例设计','测试用例评审'}.issubset(reviewed):
            entry['state'] = '用例设计或评审未完成'
            continue
        if preview:
            entry['state'] = '已匹配，提交后核对脚本并执行冒烟'
            continue
        # Delegate exact source revision, script admission, installation/environment
        # verification and idempotency to the same guarded path as QA build receipts.
        local = dict(cfg, generated_targets={platform:target})
        source_id = matches[0]['source_id']
        from . import requirement_design
        with requirement_design._db() as db:
            design = builds.development.last_design(db, cfg['user_id'], source_id, allow_legacy=False)
            if not design or design['status'] != 'completed':
                entry['state'] = '缺当前需求可执行设计，未执行'
                continue
            _, source = requirement_design._source(db, cfg['user_id'], source_id)
            ref = source.get('requirement_ref') or {}
            if any(ref.get(k) != event[k] for k in requirement_intake.IDS):
                entry['state'] = '需求材料已变更，未执行'
                continue
            cases = json.loads(design['result']).get('cases') or []
        if not cases or not tc._matches_export({}, dict(case_id=int(result['auto_cases']['id'])), story, cases):
            entry['state'] = '当前脚本和评审用例未匹配，未执行'
            continue
        run = builds.submit_build(local, event, None, matches[0], current_source=source_id, hold_remaining=True,
                                  **({'replay_after': marker} if history else {}))
        entry['state'] = run['status']
        entry['batches'] = [b['ui_batch_id'] for b in run.get('batches',[]) if b.get('ui_batch_id')]
        if entry['batches']:
            result['status'] = 'auto_smoke_submitted'
    if preview:
        result['status'] = 'auto_smoke_preview'
        if done:
            result.update(status='confirm_smoke_replay', smoke_confirmation=confirmation)
    return result


def current_results(actor, receipt):
    """Project live states for this submission only. Never fill missing results from history."""
    from .ui_execution_service import get_ui_batch
    from .ui_execution_contract import AccessDenied
    from .ui_business_outcome import is_preflight_blocked
    from .requirement_environment import missing_readback
    states, notes = {}, {}
    for entry in receipt.get('auto_targets') or []:
        for key in entry.get('batches') or []:
            if not isinstance(key, str) or not re.fullmatch(r'uib_[a-f0-9]{32}', key):
                continue
            try:
                batch = get_ui_batch(actor, key)
            except (OSError, sqlite3.Error, AccessDenied, ValueError):
                batch = None
            if not batch or batch.get('owner_user_id') != actor.get('user_id') or batch.get('app_id') != entry.get('app_id', PHONE) or batch.get('app_id') not in {PHONE, HD}:
                states[key] = 'unknown'
            elif not batch.get('execution_settled'):
                # A live Runner claim also has stop_pending until the process exits.
                # Only the batch lifecycle can say that a stop was requested.
                states[key] = batch['status'] if batch.get('status') in ('queued','running','cancelling','blocked') else 'settling'
            elif batch.get('stop_pending'):
                states[key] = 'settling'
            else:
                states[key] = batch['status'] if batch.get('status') in ('passed','failed','cancelled','interrupted','timeout','skipped') else 'unknown'
                attempts = batch.get('case_attempts') or []
                if attempts and all(is_preflight_blocked(attempt) for attempt in attempts):
                    states[key] = 'preflight_blocked'
                    text = str((attempts[-1].get('result') or {}).get('stderr') or '')
                    notes[key] = reviewed_plan.environment_hint(text)
                elif states[key] == 'passed' and missing_readback(batch):
                    states[key] = 'unknown'
                    notes[key] = '缺少本次测试环境核验回执，无法确认冒烟通过'
                if entry.get('install_number'):
                    installed = reviewed_plan.install_verified(batch, entry)
                    notes[key] = ('所选构建安装已核实' if installed else '缺少对应的安装回执') + ' · ' + notes.get(key,'')
                    if not installed and states[key] == 'passed':
                        states[key] = 'unknown'
    return dict(receipt, smoke_results=states, smoke_notes=notes)


def previous_batches(db, owner, cfg, story, version, version_name=None):
    """Count submitted smoke, not a workflow timestamp, button, design or regression."""
    ids = set()
    key = json.dumps([cfg['project_key'],cfg['app_id']])
    for row in db.execute("""SELECT result FROM requirement_commands
            WHERE owner=? AND config_key=? AND story=?""", (owner,key,story)):
        data = json.loads(row[0])
        selection = data.get('selection') or {}
        if selection.get('planning_version_id') and str(selection['planning_version_id']) != version:
            continue
        for receipt in (data, data.get('lifecycle_execution') or {}):
            selected = (receipt.get('selection') or {}).get('planning_version_id')
            versions = receipt.get('planning_version_ids') or ([selected] if selected else [])
            if versions and version not in map(str, versions):
                continue
            for target in receipt.get('auto_targets', []):
                ids.update(target.get('batches') or [])
            runs = receipt.get('smoke') or []
            for run in ([runs] if isinstance(runs, dict) else runs):
                context = run.get('build_context') or {}
                if version_name and context.get('version_name', version_name) != version_name:
                    continue
                if context.get('phase','smoke') == 'smoke' and context.get('environment','qa') == 'qa':
                    ids.update(b.get('ui_batch_id') for b in run.get('batches') or [])
    rows = db.execute("""SELECT h.batch_id, c.context FROM requirement_intakes i
        JOIN requirement_handoffs h ON h.intake_id=i.id
        JOIN requirement_build_context c ON c.owner=i.owner AND c.app_id=i.app_id
            AND c.execution_revision=json_extract(i.material,'$.revision')
        WHERE i.owner=? AND i.app_id=? AND json_extract(i.material,'$.source')=?
          AND CAST(json_extract(i.material,'$.requirement_id') AS TEXT)=? AND h.batch_id IS NOT NULL""",
        (owner,cfg['app_id'],'feishu-project:'+cfg['project_key'],story))
    for batch, raw in rows:
        context = json.loads(raw)
        if version_name and context.get('version_name', version_name) != version_name:
            continue
        if context.get('phase') == 'smoke' and context.get('environment') == 'qa' and str(
                context.get('planning_version_id',version)) == version:
            ids.add(batch)
    return sorted(i for i in ids if isinstance(i,str) and i)


def known_design_ids(rules, requirement, linked_id):
    """Find prior, owned design receipts when a completed node leaves the active Feishu filter."""
    from . import requirement_design
    from .requirement_agent_command import _title_key
    groups = {(r.get('user_id'), r.get('project_key')) for r in rules
              if r.get('mode') == 'qa_build_smoke' and r.get('app_id') == PHONE}
    if len(groups) != 1:
        return set()
    owner, project_key = groups.pop()
    with requirement_design._db() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='requirement_commands'").fetchone():
            return set()
        result = set()
        for story, raw in db.execute("""SELECT story,result FROM requirement_commands
                WHERE owner=? AND config_key=? AND intent='design_cases'""",
                (owner, json.dumps([project_key, PHONE]))):
            data = json.loads(raw)
            if (data.get('status') == 'completed' and re.fullmatch(r'[1-9][0-9]{0,18}', story)
                    and (story == linked_id if linked_id else
                         _title_key(data.get('title') or '') == _title_key(requirement))):
                result.add(int(story))
        return result


def matched_rule(rules, owner, project_key, app):
    matched = [r for r in rules if r.get('user_id') == owner and r.get('mode') == 'qa_build_smoke'
               and r['app_id'] == app and r['project_key'] == project_key and r['work_item_type_key'] == 'story']
    if len(matched) != 1:
        raise ValueError('ambiguous_execution_scope')
    return matched[0]


def ticket(cfg, story, prior, item):
    import hashlib
    link_fields = [(f.get('field_key'), f.get('field_value')) for f in item['fields']
                   if f.get('field_name') in ('全量用例','平台','测试平台','ios冒烟链接','android冒烟链接')]
    # Feishu reorders fields between consecutive reads, even for an identical revision.
    link_fields.sort(key=lambda pair: json.dumps(pair, sort_keys=True))
    selection = {k:v for k,v in prior['selection'].items() if k != 'install_notice'}
    data = [cfg['user_id'],cfg['project_key'],cfg['app_id'],story,prior['title'],selection,
            item.get('updated_at'),link_fields]
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
