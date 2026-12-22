"""Read a Feishu release and its planned stories, defects and matching QA evidence."""

from collections import Counter
import hashlib
from html import unescape
import json
import re
import sqlite3
import time
import unicodedata
from zipfile import BadZipFile
from xml.etree.ElementTree import ParseError

from . import feishu_project_client as project, my_test_versions as versions, requirement_version_scope as scope
from .feishu_requirement_sync import KEY, _scoped_id, _value
from .ui_execution_contract import require_ui_actor


FEISHU_LINK = re.compile(r'https://project\.feishu\.cn/([A-Za-z0-9_-]+)/([A-Za-z0-9_-]+)/detail/([1-9][0-9]{0,19})(?![\w/])')
VERSION_NUMBER = re.compile(r'(?<![0-9.])([0-9]+\.[0-9]+(?:\.[0-9]+){0,2})(?![0-9.])')
CASE_LINK = re.compile(r'https?://qa-agiletc\.gongfudou\.com/caseManager/[0-9]+/([1-9][0-9]{0,19})/undefined/0')
VERDICT_CLAUSE = re.compile(r'(?:^|[，,；;。\s])测试结论\s*[:：]\s*[✅✓]?\s*(通过|不通过|待确认)\s*[。！!]?\s*$')
EXCLUSION_CLAUSE = re.compile(r'(?:^|[，,；;。\s])(?:剔除|排除|不含|不纳入(?:本轮测试)?)(?:需求)?\s*[:：]?\s*')
REPORT_ACTION = re.compile(r'(?:生成|输出|汇总|出)[^。！？\n]{0,100}报告', re.I)


def command_reference(command, *, requirement_types=('story',)):
    if not isinstance(command, str) or not 1 <= len(command.strip()) <= 1000 or not REPORT_ACTION.search(command):
        return None
    options = {}
    verdict = VERDICT_CLAUSE.search(command)
    if verdict:
        options['verdict'] = verdict[1]
        command = command[:verdict.start()]
    exclude = EXCLUSION_CLAUSE.search(command)
    if exclude:
        scope = command[exclude.end():].rstrip('。！？. ')
        targets = [value.strip(' 　「」“”"《》') for value in re.split(r'[、,，；;\n]+', scope)]
        if not all(targets):
            raise ValueError('请填写要排除的需求名称或编号')
        options['exclude'] = list(dict.fromkeys(targets))
        command = command[:exclude.start()]
    links = set(FEISHU_LINK.findall(command))
    releases = {(slug, kind, identifier) for slug, kind, identifier in links if kind not in {'story', *requirement_types}}
    if releases and len(links) != 1:
        raise ValueError('请一次指定一个版本的飞书链接')
    if releases:
        slug, kind, identifier = releases.pop()
        return dict(id=identifier, kind=kind, slug=slug, **options)
    if links:
        return None
    identifiers = set(re.findall(r'版本(?:编号|\s*ID)?\s*[:：#]?\s*([1-9][0-9]{6,19})(?![\d.])', command, re.I))
    numbers = set(VERSION_NUMBER.findall(command))
    if len(identifiers) + len(numbers) > 1:
        raise ValueError('请一次指定一个版本')
    if identifiers:
        return dict(id=identifiers.pop(), **options)
    if numbers and re.search(r'版本|全量|所有需求|智小白', command):
        return dict(number=numbers.pop(), text=command.strip(), **options)
    return None


def _version_rows(post, cfg, identifier, field, fields, *, workflow=False):
    path = f"/open_api/{cfg['project_key']}/work_item/{cfg['work_item_type_key']}/search/params"
    seen = set()
    total = None
    for page in range(1, 101):
        payload = dict(search_group={'conjunction': 'AND', 'search_params': [
            dict(param_key=field, operator='HAS ANY OF', value=[int(identifier)])]},
            fields=fields, page_num=page, page_size=50)
        if workflow:
            payload['expand'] = {'need_workflow': True}
        reply = post(path, payload)
        rows = reply.get('data')
        reported = (reply.get('pagination') or {}).get('total')
        if (not isinstance(rows, list) or type(reported) is not int or not 0 <= reported <= 5000
                or (total is not None and total != reported) or len(rows) != min(50, reported - len(seen))):
            raise project.ProjectUnavailable('version_report_page_incomplete')
        total = reported
        for row in rows:
            key = _scoped_id(cfg, row)
            values = _value(row.get('fields') or [], field)
            if key in seen or not isinstance(values, list) or identifier not in {versions._id(value) for value in values}:
                raise project.ProjectUnavailable('version_report_page_scope_mismatch')
            seen.add(key)
            yield row
        if len(seen) == total:
            return
    raise project.ProjectUnavailable('version_report_page_limit')


def _field_metadata(post, project_key, kind):
    rows = post(f'/open_api/{project_key}/field/all', {'work_item_type_key': kind}).get('data')
    if not isinstance(rows, list):
        raise project.ProjectUnavailable('version_report_fields_unavailable')
    return {row['field_key']: row for row in rows if isinstance(row, dict) and not row.get('is_obsoleted')
            and isinstance(row.get('field_key'), str) and KEY.fullmatch(row['field_key'])}


def _version_name(text):
    value = unicodedata.normalize('NFKC', text).casefold()
    return re.sub(r'[\W_]+', '', re.sub(r'v(?=\d)', '', value))


def _business_line(text):
    return next((line for line, words in (('shared', ('共享',)), ('overseas', ('海外',)),
                                          ('home', ('家用', '家庭'))) if any(word in text for word in words)), None)


def _version_candidates(reference, rows):
    if 'number' not in reference:
        return rows
    text = reference.get('text', '')
    line = _business_line(text)
    name = _version_name(text)
    home_title = '智小白3d' + _version_name(reference['number'])
    if line:
        def belongs(row):
            title = row['title']
            return (_business_line(title) or ('home' if _version_name(title) == home_title else None)) == line
        rows = [row for row in rows if belongs(row)]
    if '智小白' in text:
        rows = [row for row in rows if '智小白' in row['title']]
    exact = [row for row in rows if _version_name(row['title']) in name]
    return exact or rows


def _candidate_command(reference, url):
    command = f'生成版本测试报告 {url}'
    if reference.get('exclude'):
        command += '，剔除需求 ' + '、'.join(reference['exclude'])
    if reference.get('verdict'):
        command += '，测试结论：' + reference['verdict']
    return command


def _release(reference, configs, post, headers, policies):
    if 'kind' not in reference:
        selected = {}
        for cfg in configs:
            result = versions.collect(cfg, headers['X-USER-KEY'], time.time_ns() // 1_000_000, post,
                                      policies.get(cfg['project_key']))
            for row in result['versions']:
                matched = row['id'] == reference['id'] if 'id' in reference else (
                    reference['number'] in VERSION_NUMBER.findall(row['title']))
                if matched and row['link']:
                    match = FEISHU_LINK.fullmatch(row['link'])
                    if match:
                        slug, kind, identifier = match.groups()
                        selected[(cfg['project_key'], identifier)] = dict(id=identifier, slug=slug, kind=kind,
                                                                         title=row['title'], url=row['link'])
        candidates = _version_candidates(reference, list(selected.values()))
        if not candidates:
            return None, 'version_report_not_found'
        if len(candidates) > 1:
            return [dict(id=row['id'], title=row['title'], command=_candidate_command(reference, row['url']))
                    for row in candidates], 'version_report_ambiguous'
        reference = candidates[0]
    groups = {}
    for cfg in configs:
        if cfg['work_item_type_key'] != reference['kind']:
            groups.setdefault(cfg['project_key'], {})[cfg['work_item_type_key'], cfg['app_id']] = cfg
    matches = []
    for key, group in groups.items():
        try:
            rows = post(f"/open_api/{key}/work_item/{reference['kind']}/query",
                        {'work_item_ids': [int(reference['id'])], 'fields': ['name']}).get('data')
        except project.ProjectRejected as exc:
            if str(exc) in {'feishu_business_error_30005', 'feishu_business_error_30014'}:
                continue
            raise
        if not isinstance(rows, list):
            raise project.ProjectUnavailable('version_report_detail_unavailable')
        for row in rows:
            if (versions._id(row.get('id')) == reference['id'] and row.get('project_key') == key
                    and row.get('simple_name') == reference['slug'] and row.get('work_item_type_key') == reference['kind']):
                matches.append((row, list(group.values())))
    if len(matches) != 1:
        return None, 'version_report_ambiguous' if matches else 'version_report_not_found'
    return matches[0], None


def _case_items(outline):
    title, children = outline
    sections = {label: [text for text, _ in descendants] for label, descendants in children}
    steps = sections.get('执行步骤') or sections.get('测试步骤')
    if steps and sections.get('预期结果'):
        return [dict(name=title, scenario=sections.get('前置条件', []),
                     steps=steps, expected=sections['预期结果'])]
    return [item for child in children for item in _case_items(child)]


def _read_case_outline(case_id):
    from .agiletc_requirement_sync import persisted_outline

    outline = persisted_outline(case_id)
    revision = hashlib.sha256(json.dumps(outline, ensure_ascii=False).encode()).hexdigest()
    return outline, revision


def _cases(row, keys, read_cases, cache):
    links = {}
    for key in keys:
        value = _value(row.get('fields') or [], key)
        url = value.get('link') if isinstance(value, dict) else value
        match = CASE_LINK.fullmatch(url) if isinstance(url, str) else None
        if match:
            links[match[1]] = url
    if not links:
        return dict(status='missing')
    if len(links) != 1:
        return dict(status='ambiguous', links=sorted(links.values()))
    identifier, url = next(iter(links.items()))
    if identifier not in cache:
        try:
            outline, revision = read_cases(identifier)
            items = _case_items(outline)
            cache[identifier] = (dict(status='ready' if items else 'outline_only', revision=revision,
                                      items=items, outline=outline))
        except (OSError, ValueError, KeyError, BadZipFile, ParseError, RecursionError):
            cache[identifier] = dict(status='unavailable')
    return dict(cache[identifier], url=url)


def _defect_kind(cfg):
    from .feishu_project_defects import _config

    binding = _config(cfg['app_id'])
    if binding and binding['project_key'] == cfg['project_key']:
        return binding['work_item_type_key']
    return 'issue'


def _defects(post, cfg, identifier, kind, excluded):
    if not isinstance(kind, str) or not KEY.fullmatch(kind):
        return dict(status='unconfigured')
    try:
        linked_field = None
        if kind == 'issue':
            linked_field = '_field_linked_story'
            # Feishu's standard Follow-up Defects view uses the discovery version.
            field = 'discovery_version'
        else:
            schema = _field_metadata(post, cfg['project_key'], kind)
            fields = [key for key, meta in schema.items()
                      if meta.get('field_name') in {'跟版版本', '发现版本', '规划版本', '关联版本', '所属版本'}]
            if len(fields) != 1:
                return dict(status='unconfigured')
            field = fields[0]
            links = [key for key, meta in schema.items() if meta.get('field_name') == '关联需求']
            if len(links) == 1:
                linked_field = links[0]
        kind_scope = dict(cfg, work_item_type_key=kind)
        details = []
        labels = {'OPEN': '处理中', 'RESOLVED': '待验证', 'CLOSED': '已关闭'}
        fields = ['name', field, 'priority', 'severity']
        if linked_field:
            fields.append(linked_field)

        def label(values, key):
            value = _value(values, key)
            return value.get('label') if isinstance(value, dict) else (value if isinstance(value, str) else '')

        for row in _version_rows(post, kind_scope, identifier, field, fields):
            values = row.get('fields') or []
            linked = _value(values, linked_field) if linked_field else None
            linked = linked if isinstance(linked, list) else [linked]
            if linked and all(versions._id(value) in excluded for value in linked):
                continue
            status = row.get('work_item_status') or {}
            state_key = status.get('state_key') or row.get('sub_stage') or ''
            state = labels.get(state_key.upper()) or status.get('state_name') or state_key or '状态待核对'
            details.append(dict(id=versions._id(row['id']), title=row.get('name') or '未命名缺陷',
                                state=state, priority=label(values, 'priority') or '',
                                severity=label(values, 'severity') or ''))
        order = {'处理中': 0, '待验证': 1, '已关闭': 3}
        details.sort(key=lambda row: (order.get(row['state'], 2), -int(row['id'])))
        states = Counter(row['state'] for row in details)
        return dict(status='ready', count=len(details), states=dict(states), items=details)
    except (project.ProjectUnavailable, project.ProjectRejected, ValueError):
        return dict(status='unavailable')


def _acceptance(row):
    def node_name(node):
        return re.sub(r'\s+', '', str(node.get('name') or '')).casefold()

    active = {node_name(node) for node in (row.get('current_nodes') or ()) if isinstance(node, dict)}
    workflow = (row.get('workflow_infos') or {}).get('workflow_nodes') or ()
    finished = {node_name(node) for node in workflow if isinstance(node, dict) and node.get('actual_finish_time')}
    accepting = {'验收', '验收中', '产品验收', '生产验收', '产品生产验收', '版本验收', '发布验收'}
    qa = {'qa测试环境验证', '测试环境验证', 'qa验收', 'qa验证'}
    execution = qa | {'测试冒烟', '冒烟测试', '测试回归', '回归测试', '业务server测试', '测试中', '测试复验'}
    software_done = bool(qa & finished) or (
        bool({'测试冒烟','冒烟测试'} & finished) and bool({'测试回归','回归测试'} & finished))
    server_done = '业务server测试' in finished
    if active & accepting:
        return dict(stage='验收中', testing_complete=True)
    if active & execution:
        return dict(stage='测试中', testing_complete=False)
    if finished & accepting:
        return dict(stage='验收完成', testing_complete=True)
    if server_done and '业务server上线' in finished:
        return dict(stage='服务端已上线', testing_complete=True)
    if active & {'产品发布前体验', '发布前体验', '产品预发布体验'}:
        return dict(stage='发布前体验', testing_complete=software_done)
    if software_done or server_done:
        return dict(stage='测试完成待验收', testing_complete=True)
    return dict(stage='测试状态待确认', testing_complete=False)


def _api_totals_match(requirements, declared, execution):
    """The summary must account for each requirement's own formal run or exemption."""
    coverage, totals = execution.get('coverage') or {}, execution.get('api') or {}
    counted, seen = Counter(), set()
    for row, rule in zip(requirements, declared):
        if rule['api'] not in ('required', 'not_applicable'):
            continue
        details = coverage.get(row.get('id')) if isinstance(coverage, dict) else None
        item = details.get('api') if isinstance(details, dict) else None
        if not isinstance(item, dict) or versions.is_api_debug(item):
            return False
        status, run = item.get('status'), item.get('api_execution_id')
        if rule['api'] == 'not_applicable':
            if status != 'not_applicable' or run:
                return False
        else:
            counted['required'] += 1
            if status in ('accepted', 'failed'):
                if not isinstance(run, str) or not run.strip() or run in seen:
                    return False
                seen.add(run)
            elif status not in ('missing', 'unverified'):
                return False
        counted[status] += 1
    return all(type(totals.get(key)) is int and totals[key] == counted[key]
               for key in ('required', 'accepted', 'failed', 'missing', 'unverified', 'not_applicable'))


def _conclusion(requirements, defects, *, requested=None, execution=None):
    verified = sum(row['acceptance']['testing_complete'] for row in requirements)
    stages = Counter(row['acceptance']['stage'] for row in requirements)
    ordered = ('验收完成', '验收中', '发布前体验', '测试完成待验收', '服务端已上线', '测试中', '测试状态待确认')
    grouping = '、'.join(f'{stage} {stages[stage]} 条' for stage in ordered if stages[stage])
    pending = []
    all_tested = verified == len(requirements) and verified > 0
    if not all_tested:
        title = '测试结论待确认'
        note = f'已确认 {verified} 条需求完成测试阶段，另有 {len(requirements)-verified} 条待核对。'
        if requested == '通过':
            pending.append('本轮还有需求的测试阶段待核对，通过结论待确认。')
    else:
        if set(stages) == {'服务端已上线'}:
            title = '测试完成'
        elif set(stages) <= {'验收完成', '服务端已上线'}:
            title = '测试完成，验收已完成'
        elif stages['验收中'] or stages['发布前体验']:
            title = '测试完成，验收推进中'
        else:
            title = '测试完成，待验收'
        note = f'按飞书需求节点核对，本轮纳入的 {verified} 条需求均已完成测试阶段。'
    if defects['status'] == 'ready':
        unclosed = defects['count'] - defects.get('states', {}).get('已关闭', 0)
        if unclosed:
            pending.append(f'{unclosed} 条缺陷尚未关闭，待确认发布影响。')
    else:
        pending.append('飞书缺陷统计待核对。')
    for row in requirements:
        if row['cases']['status'] == 'missing':
            pending.append(f"「{row['title']}」用例归档待补。")
        elif row['cases']['status'] not in {'ready', 'platform_design'} or not row['cases'].get('count'):
            pending.append(f"「{row['title']}」的归档用例数待核对。")
    if execution:
        from .requirement_version_execution import PLATFORMS, PHASES

        before_scope = len(pending)
        declared = ([scope.for_report(row) for row in requirements]
                    if any('scope' in row or 'required_platforms' in row for row in requirements) else [])
        if declared:
            for label, state in [('范围待确认', 'unknown'), ('范围冲突', 'conflict')]:
                count = sum(rule.get('status') == state for rule in declared)
                if count:
                    pending.append(f'{count} 条需求测试{label}，未计入移动端缺口。')
            for platform in PLATFORMS:
                expected = sum(rule['status'] == 'confirmed' and platform in rule['required_platforms']
                               for rule in declared)
                stages = execution['summary'].get(platform, {})
                if any(data.get('required') != expected or
                       sum(data.get(k, 0) for k in ('verified', 'missing', 'unverified')) != expected
                       for data in stages.values()):
                    pending.append(f"{'Android' if platform == 'android' else 'iOS'} 的批次计数与测试范围不一致。")
            api = execution.get('api') or {}
            unknown = sum(rule.get('status') == 'confirmed' and rule['api'] == 'unknown' for rule in declared)
            if unknown:
                pending.append(f'{unknown} 条需求的接口范围待确认。')
            if api.get('failed'):
                pending.append(f"{api['failed']} 条需求的正式接口回归未通过。")
                held = sum(bool(row.get('api', {}).get('regression_held'))
                           for row in execution.get('coverage', {}).values())
                if held:
                    pending.append(f'其中 {held} 条需求因接口失败未启动移动端回归。')
            if api.get('missing'):
                pending.append(f"{api['missing']} 条需求缺少正式接口断言和执行回执。")
            if api.get('unverified'):
                pending.append(f"{api['unverified']} 条需求的接口执行回执待核对。")
            if not _api_totals_match(requirements, declared, execution):
                pending.append('接口执行证据与本版需求范围不一致，待核对。')
        elif 'api' in execution or 'coverage' in execution:
            pending.append('历史记录没有本版接口测试范围，请核对后再确认。')
        scope_risk = len(pending) > before_scope

        cells = [phase for platform in execution['summary'].values() for phase in platform.values()]
        missing_scope = any(phase not in execution['summary'].get(platform, {})
                            for platform in PLATFORMS for phase in PHASES)
        if missing_scope:
            pending.append('缺少完整的分端冒烟或回归结果，待核对。')
        failed_batches = sum(phase['failed_batches'] for phase in cells)
        failed = sum(phase['case_counts']['failed'] for phase in cells)
        blocked = sum(phase['case_counts']['blocked'] for phase in cells)
        not_run = sum(phase['case_counts'].get('not_run', 0) for phase in cells)
        missing = sum(phase['missing'] + phase['unverified'] for phase in cells)
        incomplete = sum(phase['incomplete'] for phase in cells)
        if failed_batches:
            pending.append(f"目标版本有 {failed_batches} 个批次终态为失败。")
        if failed or blocked:
            pending.append(f"按用例最新尝试统计，有 {failed} 项失败、{blocked} 项阻塞。")
        if not_run:
            pending.append(f"按用例最新尝试统计，有 {not_run} 项未执行。")
        if missing:
            pending.append(f"按需求、端和阶段核对，有 {missing} 处缺少可核验的目标版本批次。")
        if incomplete:
            pending.append(f"有 {incomplete} 处已有批次，执行或归档仍待核对。")
        pending.extend(execution['issues'])
        execution_risk = any((scope_risk, missing_scope, failed_batches, failed, blocked, not_run, missing,
                              incomplete, execution['issues']))
        if execution_risk and all_tested:
            title = '飞书测试节点已完成，执行结果待确认'
            if requested == '通过':
                note += '执行记录仍有风险或缺口，暂不能确认通过。'
    elif requested == '通过':
        pending.append('缺少可核验的分端执行记录，暂不能确认通过。')
    verdict = '测试阶段已完成' if all_tested and not pending else '待确认'
    if requested in {'待确认', '不通过'} or (requested == '通过' and all_tested and not pending):
        verdict = requested
    if requested:
        note += f'人工意见为「{requested}」。'
    return dict(verdict=verdict, manual_verdict=requested, title=title, note=note, progress=grouping, pending=pending)


def _verified_platform_cases(source, run, proof, app):
    expected = {'source':proof.get('source_origin'), 'requirement_id':proof.get('requirement_id'),
                'revision':proof.get('source_revision'), 'app_id':app}
    if source.get('id') != proof.get('source_id') or source.get('requirement_ref') != expected:
        return None
    items, outline = [], []
    for case in run['result'].get('cases', []):
        steps, title, expected_result = case.get('steps'), case.get('title'), case.get('expected')
        if (not isinstance(title, str) or not title.strip() or not isinstance(expected_result, str)
                or not expected_result.strip() or not isinstance(steps, list) or not steps
                or any(not isinstance(step, str) or not step.strip() for step in steps)):
            continue
        precondition = case.get('precondition')
        scenario = [precondition] if isinstance(precondition, str) and precondition.strip() else []
        items.append(dict(name=title, scenario=scenario, steps=steps, expected=[expected_result]))
        outline.append((title, [('前置条件', [(text, []) for text in scenario]),
                               ('执行步骤', [(text, []) for text in steps]),
                               ('预期结果', [(expected_result, [])])]))
    if items:
        return dict(status='platform_design', items=items, outline=(source.get('title') or '平台用例设计', outline),
                    design_id=run['id'], source_id=source['id'], reference_design_id=proof['design_id'])
    return None


def _load_platform_designs(actor, key, configs, stories, identifier):
    from . import business_line_service, requirement_design

    if not stories:
        return {}
    owner = actor['user_id']
    bound_apps = {}
    for cfg in configs:
        app = cfg['app_id']
        options = business_line_service.configured_test_application(app) or {}
        packages = {app, *(options.get('platform_mappings') or {}).values(), *(cfg.get('qa_packages') or {}).values()}
        for package in packages:
            bound_apps.setdefault(package, set()).add(app)
    found = {}
    with requirement_design._db() as db:
        for scope, _, _, _, _ in versions._release_rows(owner):
            story, package = str(scope.get('requirement_id')), scope.get('package')
            candidates = bound_apps.get(package, set())
            if story not in stories or story in found or len(candidates) != 1 or not versions.matches_release(
                    scope, key, {package}, story, identifier):
                continue
            app = next(iter(candidates))
            for proof in scope['proof'].get('eligible_designs') or []:
                sid, frozen_id = proof.get('source_id'), proof.get('design_id')
                if (proof.get('requirement_id') != story or proof.get('source_origin') != 'feishu-project:' + key
                        or not isinstance(sid, str) or not re.fullmatch(r'[a-f0-9]{64}', sid)
                        or not isinstance(frozen_id, str) or not re.fullmatch(r'[a-f0-9]{32}', frozen_id)):
                    continue
                if not db.execute("SELECT 1 FROM designs WHERE id=? AND owner=? AND source=? AND status='completed'",
                                  (frozen_id, owner, sid)).fetchone():
                    continue
                run = db.execute("SELECT id FROM designs WHERE owner=? AND source=? AND status='completed'"
                                 " ORDER BY created DESC LIMIT 1", (owner, sid)).fetchone()
                if run:
                    source, design = requirement_design.completed_design(owner, sid, run['id'])
                    result = _verified_platform_cases(source, design, proof, app)
                    if result:
                        found[story] = result
                        break
    return found


def _excluded_stories(requirements, targets):
    excluded = set()
    for target in targets:
        name = target.casefold()
        exact = [key for key, row in requirements.items() if key == target or row['title'].casefold() == name]
        matches = exact or [key for key, row in requirements.items()
                            if len(name) >= 2 and not name.isdecimal() and
                            re.match(re.escape(name) + r'(?![a-z0-9])', row['title'].casefold())]
        if len(matches) != 1:
            return None
        excluded.add(matches[0])
    return excluded


def _coverage(description, cases):
    def plain(value):
        if isinstance(value, dict):
            value = value.get('text') or value.get('content')
        if not isinstance(value, str):
            return ''
        value = unescape(value)
        value = re.sub(r'<[^>]*>|https?://[^\s<>]+', ' ', value)
        return ' '.join(value.split()).strip()

    text = plain(description)
    if text:
        if len(text) <= 92:
            return text
        snippet = text[:92]
        boundary = max(snippet.rfind(mark) for mark in '。；，、')
        return snippet[:boundary] + '等。' if boundary >= 44 else snippet.rstrip() + '…'
    topics = []
    for case in cases.get('items', ()):
        name = re.sub(r'^TC[-_ ]*\d+\s*', '', plain(case.get('name')), flags=re.I)
        name = re.sub(r'\s*\[(?:P|S)\d+\]\s*', ' ', name, flags=re.I).strip()
        name = re.split(r'\s+(?:flow|tier|category|flag|platform)\b', name, maxsplit=1, flags=re.I)[0]
        name = re.sub(r'^(?:验证|校验|检查|确认)\s*|(?:验证|校验|检查)$', '', name).strip(' -：:。')
        if name and name not in topics:
            topics.append(name)
    if len(topics) > 3:
        topics = [topics[0], topics[len(topics) // 2], topics[-1]]
    if topics:
        return '主要覆盖' + '、'.join(topic if len(topic) <= 45 else topic[:45] + '…' for topic in topics) + '。'
    return '测试重点待补充。'


def collect(reference, configs, *, post, headers, policies, defect_kind, read_cases,
            load_platform_designs=None, load_execution=None):
    resolved, reason = _release(reference, configs, post, headers, policies)
    if reason:
        return dict(status=reason, version_candidates=resolved) if resolved else dict(status=reason)
    release, groups = resolved
    key = release['project_key']
    identifier = versions._id(release['id'])
    requirements, sources, case_cache = {}, {}, {}
    scope_policies = policies.get(key, {})
    for cfg in groups:
        kind = cfg['work_item_type_key']
        case_fields = {field for rule in scope_policies.values() for field in rule.get('case_link_fields', ())
                       if isinstance(field, str) and KEY.fullmatch(field)}
        try:
            schema = _field_metadata(post, key, kind)
        except (project.ProjectUnavailable, project.ProjectRejected):
            schema = {}
        case_fields |= {field for field, meta in schema.items()
                        if meta.get('field_name') in {'全量用例', '测试用例', '测试用例链接', '用例链接'}}
        fields = ['name', 'description', 'planning_version', 'current_nodes',
                  *sorted(case_fields.union(scope.field_keys(schema)))]
        for row in _version_rows(post, cfg, identifier, 'planning_version', fields, workflow=True):
            story = versions._id(row['id'])
            sources[story] = row, case_fields
            declared = scope.resolve(row, schema, scope_policies.get(story), identifier)
            if story in requirements and requirements[story]['scope'] != declared:
                declared = scope.conflicting_sources()
            requirements[story] = dict(id=story, title=row.get('name') or '未命名需求',
                                       acceptance=_acceptance(row), scope=declared)
    if not requirements:
        return dict(status='version_report_scope_empty')
    excluded = _excluded_stories(requirements, reference.get('exclude', ()))
    if excluded is None:
        return dict(status='version_report_exclusion_unresolved')
    excluded_requirements = [dict(id=story, title=row['title']) for story, row in requirements.items() if story in excluded]
    requirements = {story: row for story, row in requirements.items() if story not in excluded}
    if not requirements:
        return dict(status='version_report_all_excluded')
    for story, requirement in requirements.items():
        row, case_fields = sources[story]
        requirement['cases'] = _cases(row, case_fields, read_cases, case_cache)
    designs = {}
    if load_platform_designs:
        missing = {story for story, row in requirements.items() if row['cases']['status'] == 'missing'}
        try:
            designs = load_platform_designs(key, groups, missing, identifier)
        except (OSError, sqlite3.Error, ValueError):
            pass
    for story, row in requirements.items():
        cases = designs.get(story, row['cases'])
        source = sources[story][0]
        row['summary'] = _coverage(source.get('description') or _value(source.get('fields') or [], 'description'), cases)
        row['cases'] = dict(status=cases['status'], count=len(cases.get('items', ())))
    kinds = {defect_kind(cfg) for cfg in groups}
    defects = (_defects(post, groups[0], identifier, kinds.pop(), excluded) if len(kinds) == 1
               else dict(status='unconfigured'))
    rows = list(requirements.values())
    title = release.get('name') or '未命名版本'
    numbers = set(VERSION_NUMBER.findall(title))
    target = next(iter(numbers)) if len(numbers) == 1 else None
    execution = load_execution(key, groups, requirements, identifier, target) if load_execution else None
    return dict(status='version_report_ready', version_report=dict(
        id=identifier, title=title,
        checked_at=time.time_ns() // 1_000_000, requirements=rows, excluded_requirements=excluded_requirements, defects=defects,
        execution=execution, conclusion=_conclusion(rows, defects, requested=reference.get('verdict'), execution=execution),
        case_count=sum(row['cases']['count'] for row in rows)))



def read(actor, configs, policies, reference):
    from functools import partial
    from . import requirement_version_execution

    profile = require_ui_actor(actor, permission='ui.view')
    if not configs or any(cfg['user_id'] != profile['user_id'] for cfg in configs):
        return dict(status='version_report_not_found')
    headers = project.project_headers()
    return collect(reference, configs, post=partial(project.project_post, headers=headers),
                   headers=headers, policies=policies, defect_kind=_defect_kind,
                   read_cases=_read_case_outline, load_platform_designs=partial(_load_platform_designs, actor),
                   load_execution=partial(requirement_version_execution.read, actor, policies=policies))


def word_export(report):
    from base64 import b64encode
    from datetime import datetime, timedelta, timezone
    from .report_word_service import render_report_docx

    def text(value):
        return ' '.join(str(value or '').split())
    def table(value):
        return text(value).replace('|', r'\|')
    requirements = report['requirements']
    conclusion = report['conclusion']
    stamp = datetime.fromtimestamp(report['checked_at']/1000, tz=timezone(timedelta(hours=8)))
    lines = ['# ' + text(report['title']) + ' 版本测试报告',
             f"统计日期 {stamp:%Y-%m-%d}（北京时间）", '', '## 测试结论',
             '### ' + ('✓ 通过' if conclusion['verdict'] == '通过' else conclusion['verdict']),
             conclusion['title'], conclusion['note'], conclusion['progress'] + '。']
    if conclusion['pending']:
        lines += ['', '## 待确认事项', *conclusion['pending']]
    execution = report.get('execution')
    if execution:
        lines += ['', '## Android 与 iOS 实测结果',
                  '仅统计明确要求的端和阶段。历史批次供参考，不计入本次结果。',
                  '| 端 | 阶段 | 应测 | 有批次 / 批次失败 | 缺口 | 最新用例尝试 |', '| --- | --- | --- | --- | --- | --- |']
        for platform, phases in execution['summary'].items():
            for phase, row in phases.items():
                counts = row['case_counts']
                results = (f"通过 {counts['passed']}、失败 {counts['failed']}、阻塞 {counts['blocked']}、"
                           f"未执行 {counts['not_run']}、未完成 {counts['incomplete']}") if row['verified'] else ''
                gap = row['missing'] + row['unverified']
                if not results and gap:
                    results = '缺证据或批次待核验'
                for key, label in [('not_applicable','不适用'), ('scope_unknown','范围待确认'), ('scope_conflict','范围冲突')]:
                    if row.get(key):
                        results += ('。' if results else '') + f"{label} {row[key]}"
                lines.append(f"| {'Android' if platform == 'android' else 'iOS'} | "
                             f"{'冒烟' if phase == 'smoke' else '回归'} | {row.get('required', '待核对')} | "
                             f"{row['verified']} / {row['failed_batches']} | {gap} | {results} |")
        api = execution.get('api')
        if api:
            lines += ['', '### 正式接口回归',
                      f"应测 {api['required']} 条需求，通过 {api['accepted']}、失败 {api['failed']}、"
                      f"缺证据 {api['missing']}、待核验 {api['unverified']}。"
                      f"不适用 {api['not_applicable']}、范围待确认 {api['scope_unknown']}、范围冲突 {api['scope_conflict']}。"]
        lines += ['', '### 需求执行证据',
                  '| 需求 | Android 冒烟 / 回归 | iOS 冒烟 / 回归 | 正式接口回归 |', '| --- | --- | --- | --- |']
        phase_statuses = {'passed': '通过', 'failed': '失败', 'preflight_blocked': '预检阻塞', 'blocked': '阻塞',
                          'missing': '缺证据', 'unverified': '批次待核验', 'cancelled': '已取消', 'interrupted': '已中断'}
        phase_statuses.update(not_applicable='不适用', scope_unknown='范围待确认', scope_conflict='范围冲突',
                              accepted='通过')
        for req in requirements:
            values = []
            for platform in ('android', 'ios'):
                entry = execution['coverage'][req['id']][platform]
                value = ' / '.join('接口失败，未启动' if result.get('reason') == 'joint_api_failed' else
                                   phase_statuses.get(result['status'], '待结算')
                                   + ('（归档或执行待核对）' if result.get('id') and not (
                                       result.get('archived') and result.get('settled')) else '')
                                   for result in entry['phases'].values())
                builds = [f"{row['version']} Build {row['build'] or '待核对'}" for row in entry['references']]
                if entry['build']:
                    value = f"Build {entry['build']} · " + value
                if builds:
                    value += '。历史参考 ' + '、'.join(dict.fromkeys(builds))
                values.append(table(value))
            api_status = execution['coverage'][req['id']].get('api', {}).get('status')
            api_label = phase_statuses.get(api_status, '范围待确认')
            lines.append(f"| {table(req['title'])} | {values[0]} | {values[1]} | {api_label} |")
    lines += ['', '## 测试范围',
              f"本轮纳入 {len(requirements)} 条需求，已归档用例 {report['case_count']} 条。"]
    if report.get('excluded_requirements'):
        names = '、'.join('「' + text(row['title']) + '」' for row in report['excluded_requirements'])
        lines.append(f'不纳入本轮测试的需求为{names}。')
    lines += ['| 需求 | 测试重点 | 当前阶段 | 用例数 | 范围依据 |', '| --- | --- | --- | --- | --- |']
    for req in requirements:
        cases = req['cases']
        count = cases['count'] or ('待补' if cases['status'] == 'missing' else '待核对')
        reason = (req.get('scope') or {}).get('reason') or '历史范围待确认'
        lines.append(f"| {table(req['title'])} | {table(req.get('summary'))} | {req['acceptance']['stage']} | "
                     f"{count} | {table(reason)} |")

    defects = report['defects']
    lines += ['', '## 缺陷汇总']
    if defects['status'] == 'ready':
        state_counts = '，'.join(f'{state} {n} 条' for state,n in defects.get('states', {}).items())
        lines.append(f"飞书跟版缺陷共 {defects['count']} 条" + ('，' + state_counts if state_counts else '') + '。')
        if defects.get('items'):
            lines += ['| 编号 | 缺陷 | 严重程度 | 优先级 | 状态 |', '| --- | --- | --- | --- | --- |']
            for defect in defects['items']:
                lines.append('| ' + ' | '.join(table(defect.get(key)) or '—'
                                               for key in ('id', 'title', 'severity', 'priority', 'state')) + ' |')
    else:
        lines.append('飞书缺陷统计待核对。')

    data = render_report_docx('\n'.join(lines), compact=True)
    return dict(filename=f"飞书版本-{report['id']}-版本测试报告.docx", base64=b64encode(data).decode('ascii'))
