"""Personal QA view over Feishu planning versions and workbench evidence."""
from collections import defaultdict
from contextlib import closing
from functools import partial
import json
import os
from pathlib import Path
import re
import sqlite3
import time

from . import feishu_project_client as project
from .feishu_requirement_sync import KEY, _config, _scoped_id, _value
from .ui_business_outcome import is_preflight_blocked
from .ui_execution_contract import require_ui_actor

DAY_MS = 86_400_000
STORY_FIELDS = ['name', 'planning_version', 'current_nodes', 'updated_at']
VERSION_FIELDS = ['name', 'updated_at', 'current_nodes', 'finish_status', 'is_frozen', 'finish_time']
QA_NODES = {
    '测试用例设计': 'design', '测试用例评审': 'review', '测试冒烟': 'smoke',
    'qa测试环境验证': 'qa', '测试环境验证': 'qa', '生产验收': 'production',
}
ORDER = {'blocked': 0, 'todo': 1, 'running': 2, 'waiting': 3, 'done': 4}
AGILETC = re.compile(r'http://qa-agiletc\.gongfudou\.com/caseManager/[0-9]+/[0-9]+/undefined/0')


def _id(value):
    return str(value) if re.fullmatch(r'[1-9][0-9]{0,19}', str(value)) else None


def _link(item, item_type, item_id):
    slug = item.get('simple_name')
    if isinstance(slug, str) and KEY.fullmatch(slug):
        return f'https://project.feishu.cn/{slug}/{item_type}/detail/{item_id}'
    return None


def _relations(row, project_key):
    values = _value(row.get('fields') or [], 'planning_version')
    ids = {_id(value) for value in values} if isinstance(values, list) else set()
    for field in row.get('relation_fields_detail') or []:
        if field.get('field_key') != 'planning_version':
            continue
        for rel in field.get('detail') or []:
            target = _id(rel.get('story_id'))
            kind = rel.get('work_item_type_key')
            if (target and target in ids and rel.get('project_key') == project_key
                    and isinstance(kind, str) and KEY.fullmatch(kind)):
                yield kind, target


def _search(post, base, criterion, *, workflow=False, fields=STORY_FIELDS):
    for page in range(1, 101):
        reply = post(base + '/search/params', {
            'search_group': {'conjunction': 'AND', 'search_params': [criterion]},
            'fields': fields,
            'expand': {'relation_fields_detail': True, **({'need_workflow': True} if workflow else {})},
            'page_num': page, 'page_size': 50,
        })
        rows = reply.get('data')
        if not isinstance(rows, list) or len(rows) > 50:
            raise project.ProjectUnavailable('invalid_project_page')
        yield from rows
        total = (reply.get('pagination') or {}).get('total')
        if len(rows) < 50 or (type(total) is int and page * 50 >= total):
            return
    raise project.ProjectUnavailable('version_search_limit')


def _chunks(values):
    ordered = sorted(values)
    for index in range(0, len(ordered), 50):
        yield ordered[index:index + 50]


def _version_status(row):
    fields = row.get('fields') or []
    if row.get('sub_stage') in {'terminated', 'closed'} and _value(fields, 'finish_status') is not True:
        return 'closed'
    if _value(fields, 'finish_status') is True or row.get('sub_stage') in {'completed', 'done'}:
        return 'done'
    if _value(fields, 'is_frozen') is True:
        return 'frozen'
    return {'started': 'in_progress', 'init': 'not_started', 'not_started': 'not_started'}.get(
        row.get('sub_stage'), 'unknown')


def _assignment(row, user_key, item_id, item_type):
    active = {node['id']: node for node in row.get('current_nodes') or [] if node.get('id')}
    workflow = (row.get('workflow_infos') or {}).get('workflow_nodes') or []
    steps = []
    for node in workflow or active.values():
        label = node.get('name') or ''
        phase = QA_NODES.get(re.sub(r'\s+', '', label).lower())
        if not phase:
            continue
        current = active.get(node.get('id'))
        is_mine = user_key in ((current or node).get('owners') or [])
        if current:
            status = 'todo' if is_mine else 'waiting'
        else:
            status = 'done' if node.get('actual_finish_time') else 'waiting'
        steps.append(dict(label=label, phase=phase, status=status, mine=is_mine))
    mine = [step for step in steps if step['mine']]
    if not mine:
        return None
    status = ('todo' if any(step['status'] == 'todo' for step in mine) else
              'done' if all(step['status'] == 'done' for step in mine) else 'waiting')
    return dict(id=item_id, title=row.get('name') or '未命名需求', status=status,
                current_nodes=[node['name'] for node in active.values() if node.get('name')],
                steps=steps, link=_link(row, item_type, item_id))


def _material_status(fields, prd_field, figma_field):
    def status(key, kind):
        if not key:
            return 'unknown'
        raw = _value(fields, key)
        value = raw.get('link') or raw.get('url') if isinstance(raw, dict) else raw
        if not isinstance(value, str):
            return 'missing'
        valid = (value.startswith('https://') if kind == 'prd' else
                 bool(re.match(r'https://(?:www\.)?figma\.com/(?:design|file|proto)/', value)))
        return 'linked' if valid else 'missing'

    return {'prd':status(prd_field, 'prd'), 'figma':status(figma_field, 'figma')}


def collect(cfg, user_key, now_ms, post, policies=None):
    """Use real release IDs, and read all stories in each recent release."""
    key, item_type = cfg['project_key'], cfg['work_item_type_key']
    base = f'/open_api/{key}/work_item'
    policies = policies or {}
    case_fields = sorted({field for policy in policies.values() for field in policy.get('case_link_fields', ())
                          if isinstance(field, str) and KEY.fullmatch(field)})
    from .workbench_design_materials import design_field, document_field

    materials = {field for rule in ({}, *policies.values()) for field in
                 (document_field(cfg, rule), design_field(cfg, rule))
                 if isinstance(field, str) and KEY.fullmatch(field)}
    cutoff = now_ms - 30 * DAY_MS
    discovered = defaultdict(set)
    recent = dict(param_key='updated_at', value=cutoff, operator='>=')
    for row in _search(post, f'{base}/{item_type}', recent):
        try:
            _scoped_id(cfg, row)
        except ValueError:
            continue
        for kind, version in _relations(row, key):
            discovered[kind].add(int(version))
    groups = {}
    incomplete = False
    for kind, ids in discovered.items():
        try:
            ids.update(int(row['id']) for row in _search(post, f'{base}/{kind}', recent, fields=['name', 'updated_at'])
                       if row.get('project_key') == key and row.get('work_item_type_key') == kind and _id(row.get('id')))
        except (project.ProjectUnavailable, project.ProjectRejected):
            incomplete = True
        for chunk in _chunks(ids):
            try:
                rows = post(f'{base}/{kind}/query', dict(work_item_ids=chunk, fields=VERSION_FIELDS))['data']
                if not isinstance(rows, list):
                    raise project.ProjectUnavailable('invalid_version_detail')
            except (project.ProjectUnavailable, project.ProjectRejected, KeyError):
                incomplete = True
                continue
            requested = {str(value) for value in chunk}
            observed = set()
            for row in rows:
                version = _id(row.get('id'))
                if (version not in requested or row.get('project_key') != key
                        or row.get('work_item_type_key') != kind):
                    continue
                observed.add(version)
                updated = row.get('updated_at')
                if type(updated) is not int:
                    incomplete = True
                    continue
                if cutoff <= updated <= now_ms:
                    groups[kind, version] = dict(id=version, project=key, title=row.get('name') or '未命名版本',
                                                 status=_version_status(row), updated_at=updated,
                                                 stage_names=[n['name'] for n in row.get('current_nodes') or []
                                                              if n.get('name')],
                                                 link=_link(row, kind, version), requirements={})
            incomplete |= requested != observed
    for chunk in _chunks({int(version) for _, version in groups}):
        criterion = dict(param_key='planning_version', operator='HAS ANY OF', value=chunk)
        for row in _search(post, f'{base}/{item_type}', criterion, workflow=True, fields=list(dict.fromkeys([*STORY_FIELDS, *case_fields, *sorted(materials)]))):
            try:
                story = _scoped_id(cfg, row)
            except ValueError:
                continue
            item = _assignment(row, user_key, story, item_type)
            if item:
                policy = policies.get(story, {})
                required = policy.get('required_platforms')
                if (isinstance(required, list) and required and
                        all(p in ('android', 'ios', 'pad', 'windows', 'web') for p in required)):
                    item['required_platforms'] = list(dict.fromkeys(required))
                item['materials'] = _material_status(row.get('fields') or [],
                                                      document_field(cfg, policy), design_field(cfg, policy))
                urls = set()
                for field in policy.get('case_link_fields', []):
                    value = _value(row.get('fields') or [], field)
                    link = value.get('link') if isinstance(value, dict) else value
                    if isinstance(link, str) and AGILETC.fullmatch(link):
                        urls.add(link)
                if len(urls) == 1:
                    item['agiletc_url'] = urls.pop()
                item['command_configured'] = bool(policy.get('agiletc') and policy.get('case_link_fields'))
                for rel in _relations(row, key):
                    if rel in groups:
                        groups[rel]['requirements'][story] = item.copy()
    result = []
    for version in groups.values():
        if version['requirements']:
            version['requirements'] = sorted(version['requirements'].values(),
                                             key=lambda row: (ORDER[row['status']], row['title'], row['id']))
            result.append(version)
    result.sort(key=lambda version: version['updated_at'], reverse=True)
    return dict(versions=result, incomplete=incomplete)


def matches_release(scope, key, apps, story, version):
    proof = scope.get('proof') or {}
    return (str(scope.get('requirement_id')) == story and scope.get('package') in apps
            and proof.get('project_key') == key and proof.get('planning_version_ids') == [version])


def _receipts(db, owner, projects, *, by_version=False, for_display=False):
    from . import requirement_command_jobs

    requirement_command_jobs._schema(db)
    sources = {'feishu-project:' + key: key for key in projects}
    stages = defaultdict(dict)
    commands = defaultdict(dict)
    for source, key in sources.items():
        for app, story, stage, status, design_source in db.execute(
                '''SELECT app_id,requirement_id,stage,status,design_source FROM requirement_stage_progress
                   WHERE owner=? AND source=?''', (owner, source)):
            if app in projects[key]:
                stages[key, story][stage] = dict(status=status, source=design_source)
    retry_cache = {}
    for identifier, cfg, story, intent, receipt, due in db.execute(
            'SELECT id,config_key,story,intent,result,due FROM requirement_commands WHERE owner=? ORDER BY rowid', (owner,)):
        key, app = json.loads(cfg)
        if app in projects.get(key, ()):
            value = json.loads(receipt)
            if value.get('app_id', app) != app:
                continue
            group = commands[key, story]
            if by_version:
                scope = _command_version(value)
                if scope is False:
                    continue
                group = group.setdefault(scope, {})
            existing = group.get(intent, {})
            # rowid is not evidence of which concurrent command completed last.
            # Keep the conflict visible without picking a job or exposing its cases.
            if (for_display and existing and existing.get('updated_at') == value.get('updated_at')
                    and (intent == 'run_tests' or intent == 'design_cases'
                         and (value.get('full_lifecycle') or existing.get('full_lifecycle')))):
                group[intent] = dict(id=None, app_id=app, updated_at=value.get('updated_at', 0),
                                     status='joint_api_blocked', full_lifecycle=intent == 'design_cases',
                                     joint_required=True, _projection_conflict=True)
                continue
            if value.get('updated_at', 0) >= existing.get('updated_at', 0):
                if for_display and intent == 'design_cases' and value.get('status') == 'design_failed':
                    row = dict(id=identifier, config_key=cfg, owner=owner, story=story, intent=intent, due=due)
                    value = requirement_command_jobs.display_design_retry(db, row, value, retry_cache)
                if for_display and intent == 'design_cases':
                    value = requirement_command_jobs.design_delivery_view(value)
                group[intent] = dict(value, id=identifier, app_id=app)
    return stages, commands


def _command_version(receipt):
    bound = [receipt[key]["planning_version_id"] for key in ('selection', 'qa_report')
             if (receipt.get(key) or {}).get("planning_version_id")]
    execution = receipt.get("lifecycle_execution") if receipt.get("full_lifecycle") else None
    for row in (receipt, execution or {}):
        if not isinstance(row, dict):
            return False
        planned = row.get("planning_version_ids") or []
        if not isinstance(planned, list) or len(planned) > 1:
            return False
        bound.extend(planned)
    versions = set(bound)
    if len(versions) > 1:
        return False
    return next(iter(versions), None)


def version_commands(versions, version):
    current = versions.get(version, {}) if version else {}
    unverified = {intent: task for intent, task in versions.get(None, {}).items()
                  if intent in {'design_cases', 'run_tests'} and intent not in current}
    return current, unverified


def latest_requirement_run(scoped):
    """Pick one full execution before looking for API data. Never backfill from another task."""
    candidates = []
    for intent in ('run_tests', 'design_cases'):
        row = scoped.get(intent)
        if not row or (intent == 'design_cases' and not row.get('full_lifecycle')):
            continue
        candidates.append(row)
    if not candidates:
        return None, None
    stamp = max(row.get('updated_at', 0) for row in candidates)
    selected = [row for row in candidates if row.get('updated_at', 0) == stamp]
    return selected[0] if len(selected) == 1 else None, stamp


_RUN_ID = re.compile(r'[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}', re.I)


def unverified_joint():
    return dict(status='api_coverage_blocked', reason='api_receipt_unverified', api_evidence_verified=False)


def _project_joint(receipt, execution, owner, project, story, version, app, policy):
    """Re-read the original execution under the current actor, without dispatch or writeback."""
    from . import requirement_api_joint as api, requirement_joint as controller
    from . import requirement_api_workbench as workbench, requirement_design
    blocked = unverified_joint()
    try:
        original = execution['joint_api']
        if (is_api_debug(receipt) or is_api_debug(execution) or is_api_debug(original)
                or 'pilot_only' in original or 'pilot_design_id' in original
                or controller._pilot(policy) or policy.get('planning_version_id', version) != version):
            return blocked
        run = original.get('api_execution_id')
        if not run:
            if original.get('status') == 'api_not_applicable' and controller.gate(original, policy, version) is None:
                return controller.public_result(original)
            if original.get('status') in ('api_scope_unconfigured', 'api_executing', 'api_coverage_blocked'):
                return dict(controller.public_result(original), api_evidence_verified=False)
            return blocked
        if (not any(k in original for k in ('api_target', 'api_plan', 'api_scope')) and
                not receipt.get('joint_required') and not execution.get('joint_required')):
            if re.fullmatch(r'[A-Za-z0-9_-]{1,128}', run):
                return dict(blocked, api_execution_id=run, reference_only=True)
            return blocked
        if (receipt.get('joint_required') is not True or not _RUN_ID.fullmatch(run)
                or type(receipt.get('updated_at')) is not int or receipt['updated_at'] <= 0
                or not re.fullmatch('[a-f0-9]{64}', receipt['id'])
                or receipt['app_id'] != app or execution.get('app_id', app) != app
                or execution.get('planning_version_ids') != [version] or _command_version(receipt) != version
                or controller.preview_scope(policy, version) != 'required'
                or not re.fullmatch('[a-f0-9]{64}', execution['design']['source_id'])
                or execution['design']['source_id'] != policy['joint_api']['material_source_id']):
            return blocked
        source, draft = workbench._design(execution, owner, project, app, story)
        if workbench.design.review(source, draft, policy['joint_api'])['reason']:
            return blocked
        current = api.joint_result(original, project=project, story=story, app_id=app,
                                   job_id=receipt['id'], version_id=version, builds=execution['builds'], policy=policy)
        if original.get('status') == current.get('status') == 'api_executing':
            return dict(status='api_executing', api_evidence_verified=False)
        if (current.get('status') not in ('api_failed', 'api_passed')
                or original.get('api_evidence_verified') is not True or current.get('api_evidence_verified') is not True
                or controller.gate(current, policy, version) not in (None, 'joint_api_failed')
                or any(api._sha(current[k]) != api._sha(original[k]) for k in
                       ('status', 'api_execution_id', 'api_cases', 'api_scenario_coverage'))):
            return blocked
        return controller.public_result(current, details=True)
    except (AttributeError, LookupError, TypeError, ValueError, RuntimeError, OSError, sqlite3.Error, requirement_design.Missing):
        return blocked


def summarize_command(receipt, *, include_api=False, joint_context=None):
    fields = ('id', 'status', 'agiletc_url', 'updated_at', 'materials', 'case_count', 'design_node', 'reason',
              'full_lifecycle', 'lifecycle_status', 'design_only_recovery', 'review_option',
              'prd_sync_confirmation_revision', 'evidence_changed', 'delivery_unverified', 'completed_design_delivery')
    if include_api and joint_context is None:
        fields += ('api_execution_id', 'api_execution_type', 'api_execution_source',
                   'api_evidence_verified', 'api_environment')
    summary = {name: receipt[name] for name in fields if name in receipt}
    if include_api:
        if joint_context is None and ('api_execution_id' in receipt or 'api_cases' in receipt):
            # A standalone command must never inherit ticket actions from an attached receipt.
            allowed = ('name', 'status', 'path', 'execution_case_id', 'case_version_id', 'endpoint_id')
            summary['api_cases'] = [{k: row[k] for k in allowed if k in row}
                                    for row in receipt.get('api_cases') or [] if isinstance(row, dict)]
            return summary
        execution = receipt.get("lifecycle_execution") if receipt.get("full_lifecycle") else receipt
        if receipt.get("joint_required") or (isinstance(execution, dict) and execution.get("joint_required")):
            summary["joint_required"] = True
        if receipt.get('_projection_conflict'):
            summary["joint_api"] = unverified_joint()
        elif isinstance(execution, dict) and execution.get("joint_api"):
            summary["joint_api"] = (_project_joint(receipt, execution, **joint_context)
                                    if joint_context else unverified_joint())
    return summary


def _release_rows(owner):
    from .mobile_build_groups import DATABASE

    if not DATABASE.is_file():
        return []
    with closing(sqlite3.connect(DATABASE.as_uri() + '?mode=ro', uri=True, timeout=3)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='mobile_release_runs'").fetchone():
            return []
        return [(json.loads(scope), status, smoke, remaining, bool(installation))
                for scope, status, smoke, remaining, installation in db.execute(
                    '''SELECT scope,status,smoke,remaining,installation FROM mobile_release_runs
                       WHERE owner=? ORDER BY rowid DESC''', (owner,))]


def batch_outcome(batch):
    if batch['status'] in {'passed', 'failed'}:
        unsuccessful = [attempt for attempt in batch.get('case_attempts', ())
                        if attempt.get('status') != 'passed' or is_preflight_blocked(attempt)]
        if unsuccessful and all(is_preflight_blocked(attempt) for attempt in unsuccessful):
            return 'preflight_blocked'
    return batch['status']


def latest_build_indices(builds):
    """Select one package per platform before ordering reruns by execution time.

    Receipt order, version codes and device timestamps do not order different builds.
    A legacy receipt can inherit the sequence of the same pinned build only.
    """
    groups = {}
    for index, build in enumerate(builds):
        key = (build.get('id'), build.get('package'), build.get('version'), str(build.get('code')))
        indexes, sequences = groups.setdefault(key, ([], set()))
        indexes.append(index)
        raw = str(build.get('sequence') or '')
        if re.fullmatch(r'[0-9]{1,20}', raw):
            sequences.add(int(raw))
    ranks = {}
    for indexes, sequences in groups.values():
        if len(sequences) > 1 or (len(groups) > 1 and not sequences):
            return []
        ranks.setdefault(next(iter(sequences), 0), []).append(indexes)
    if not ranks:
        return []
    newest = ranks[max(ranks)]
    return newest[0] if len(newest) == 1 else []


def personal_status(status, runs):
    if status == 'done':
        return status
    live = {batch['status'] for run in runs for batch in run['batches'].values() if not batch['settled']}
    if live & {'running', 'queued'}:
        return 'running'
    if 'blocked' in live:
        return 'blocked'
    return status


def _batch(actor, allowed_apps, batch_id, platform, build):
    from .feishu_project_defects import batch_review
    from .requirement_qa_report import _phase
    from .ui_execution_service import get_ui_batch
    from .ui_execution_contract import AccessDenied

    if not isinstance(batch_id, str) or not re.fullmatch(r'uib_[0-9a-f]{32}', batch_id):
        return None
    try:
        batch = get_ui_batch(actor, batch_id)
    except (AccessDenied, OSError, sqlite3.Error, ValueError):
        return None
    app = (batch or {}).get('app_id')
    if app not in allowed_apps or not build['code']:
        return None
    phase = _phase(actor['user_id'], app, platform, build, batch, batch_id)
    if not phase.get('id'):
        return None
    review = batch_review(batch) if phase['settled'] else None
    defects = sorted({attempt['issue_id'] for attempt in (review or {}).get('attempts', ())
                      if attempt.get('status') == 'submitted' and type(attempt.get('issue_id')) is int})
    revision = phase.get('report_revision') if phase['settled'] and phase['archived'] else None
    # Reuse the report's latest-attempt classification. No raw device or job data.
    concerns = []
    for issue in phase.get('concerns', ()):
        row = dict(title=issue['title'], status=issue['status'])
        if revision and issue.get('attempt_id') and issue['status'] == 'failed':
            row['attempt_id'] = issue['attempt_id']
        concerns.append(row)
    return dict(id=batch_id, status=phase['status'], settled=phase['settled'], archived=phase['archived'],
                report_revision=revision, executed_titles=phase.get('executed_titles', []), concerns=concerns,
                report_status=batch.get('report_status'), case_counts=phase['case_counts'],
                defect_review=(review or {}).get('status'), defects=defects)


def is_api_debug(receipt):
    return (receipt.get('api_execution_type') == 'debug'
            or receipt.get('api_execution_source') == 'online_debug')


def _execution_commands(commands, release, apps):
    # A lifecycle is stored on its original design command, not a new run_tests row.
    for intent in ('run_tests', 'regress_build', 'design_cases'):
        outer = commands.get(intent) or {}
        app = outer.get('app_id')
        if app not in apps or _command_version(outer) != release:
            continue
        if intent == 'design_cases':
            if not outer.get('full_lifecycle'):
                continue
            run = outer.get('lifecycle_execution') or {}
        else:
            run = outer
        if (isinstance(run, dict) and not is_api_debug(run) and run.get('app_id', app) == app and
                run.get('planning_version_ids') == [release] and _command_version(run) == release):
            yield app, run


def command_build_sequence(receipt, build):
    entry = (receipt.get('build_sequences') or {}).get(build.get('platform')) or {}
    if entry.get('build_id') and entry['build_id'] == build.get('build_id'):
        return entry.get('sequence')
    # Specified-build replays used one sequence before the multi-platform inbox.
    return receipt.get('build_sequence')


def mixed_build_versions(rows):
    # The human-facing version must agree. Android and iOS may have different build codes.
    return len({str(row['version']).strip().lower().removeprefix('v') for row in rows if row.get('version')}) > 1


def package_bindings(configs, key, apps, *, lookup=None):
    """Bind each permitted app to its own QA package on each platform."""
    from . import business_line_service

    lookup = lookup or business_line_service.configured_test_application
    packages = {}
    for app in apps:
        options = lookup(app) or {}
        mappings = options.get('platform_mappings') or {}
        rules = [cfg.get('qa_packages') or {} for cfg in configs
                 if cfg.get('project_key') == key and cfg.get('app_id') == app]
        packages[app] = {}
        for platform in ('android', 'ios'):
            explicit = {rule[platform] for rule in rules if rule.get(platform)}
            if len(explicit) <= 1:
                packages[app][platform] = next(iter(explicit), mappings.get(platform) or app)
    return packages


def _runs(actor, rows, key, apps, packages, story, release, commands):
    from .requirement_qa_report import command_batches

    runs = []
    seen = set()

    def add(platform, build, allowed, status, smoke, remaining, installed, ambiguous=()):
        allowed = {app for app in allowed if packages.get(app, {}).get(platform) == build['package']}
        if not allowed or not build['package']:
            return
        batches, unverified = {}, list(ambiguous)
        for phase, ids in [('smoke', smoke), ('regression', remaining)]:
            if not ids:
                continue
            # A smoke-only plan may return the original smoke on its second submission.
            valid = len(ids) == 1 and not (phase == 'regression' and ids[0] in smoke)
            evidence = _batch(actor, allowed, ids[0], platform, build) if valid else None
            if evidence:
                batches[phase] = evidence
            else:
                unverified.append(phase)
        # Two scripts can use the very same notice. Keep distinct attempts for
        # inspection and only collapse identical evidence, never join phases.
        identity = (platform, build['version'], build['id'], build['package'], str(build['code']),
                    tuple((key, batch['id']) for key, batch in batches.items()), tuple(unverified))
        if identity in seen:
            return
        seen.add(identity)
        if unverified:
            status = 'unverified'
        elif batches:
            complete = len(batches) == 2 and all(b['settled'] and b['archived'] for b in batches.values())
            status = next((b['status'] for b in batches.values() if b['status'] != 'passed'),
                          'passed' if complete else 'incomplete')
        elif status not in {'blocked', 'smoke_preflight_blocked'}:
            status = 'unverified'
        run = dict(platform=platform, status=status, build=build.get('sequence'), version=build['version'],
                   batches=batches, unverified=unverified)
        if installed is not None:
            run['installed'] = installed
        runs.append(run)

    for scope, status, smoke, remaining, installed in rows:
        if not matches_release(scope, key, {scope.get('package')}, story, release):
            continue
        build = dict(id=scope.get('message_id'), package=scope.get('package'), version=scope.get('version'),
                     code=scope.get('code') or (scope.get('identity') or {}).get('version_code'),
                     sequence=scope.get('build'))
        add(scope.get('platform'), build, apps, status, [smoke] if smoke else [],
            [remaining] if remaining else [], installed)
    for app, command in _execution_commands(commands, release, apps):
        for row in command.get('builds') or ():
            phases = command_batches(command, row)
            build = dict(id=row.get('build_id'), package=row.get('package'), version=row.get('version_name'),
                         code=row.get('version_code'), sequence=command_build_sequence(command, row))
            ambiguous = [phase for field, phase in (('smoke', 'smoke'), ('remaining', 'regression'))
                         if not phases[field] and any(
                             batch.get('platform') == row.get('platform')
                             for event in command.get(field) or () for batch in event.get('batches') or ())]
            add(row.get('platform'), build, {app}, command.get('status'), phases['smoke'], phases['remaining'],
                None, ambiguous)
    return runs


def read(actor):
    from . import requirement_design, requirement_intake

    profile = require_ui_actor(actor, permission='ui.view')
    owner = profile['user_id']
    if not requirement_design.authorized(owner, actor['username']):
        return dict(status='not_connected', versions=[])
    path = os.getenv('MIDSCENE_FEISHU_REQUIREMENT_CONFIG')
    if not path:
        return dict(status='not_connected', versions=[])
    try:
        config = json.loads(Path(path).read_text())
        configs = config if isinstance(config, list) else [config]
        # A shared plugin header carries one Feishu user key. Only its bound workbench
        # account may see the personal view.
        if {cfg.get('user_id') for cfg in configs} != {owner}:
            return dict(status='not_connected', versions=[])
        allowed = (profile.get('scope') or {}).get('ui_apps')
        configs = [cfg for cfg in configs if
                   (allowed == '*' or cfg.get('app_id') in (allowed or []))]
        for cfg in configs:
            _config(cfg)
    except (OSError, ValueError, AttributeError, TypeError):
        return dict(status='not_connected', versions=[])
    if not configs:
        return dict(status='not_connected', versions=[])

    policy_path = os.getenv('MIDSCENE_REQUIREMENT_COMMAND_POLICY')
    try:
        policies = json.loads(Path(policy_path).read_text()) if policy_path else {}
    except (OSError, ValueError):
        policies = {}
    headers = project.project_headers()
    now_ms = time.time_ns() // 1_000_000
    post = partial(project.project_post, headers=headers)
    projects = defaultdict(set)
    scopes = {}
    for cfg in configs:
        key = cfg['project_key']
        projects[key].add(cfg['app_id'])
        scopes[key, cfg['work_item_type_key']] = cfg

    groups = []
    incomplete = False
    for cfg in scopes.values():
        result = collect(cfg, headers['X-USER-KEY'], now_ms, post, policies.get(cfg['project_key']))
        groups.extend(result['versions'])
        incomplete |= result['incomplete']
    groups.sort(key=lambda version: version['updated_at'], reverse=True)
    from .daily_case_design import notices
    with requirement_intake._db() as db:
        daily = notices(db, owner, projects)
        extra = {'daily_design': daily} if daily else {}
        if not groups:
            return dict(status='partial' if incomplete else 'ready', versions=[], checked_at=now_ms, **extra)
        stages, commands = _receipts(db, owner, projects, by_version=True, for_display=True)
    releases = _release_rows(owner)
    packages = {key: package_bindings(configs, key, apps) for key, apps in projects.items()}
    for version in groups:
        key = version['project']
        for item in version['requirements']:
            story = item['id']
            item['design'] = stages.get((key, story), {}).get('development_design')
            receipts = commands.get((key, story), {})
            scoped, unverified = version_commands(receipts, version['id'])
            can_view_api = profile.get('is_superuser') or 'api.view' in (profile.get('permissions') or ())
            current_run, run_time = latest_requirement_run(scoped)
            item['commands'] = {
                intent: summarize_command(receipt, include_api=bool(
                    can_view_api and (intent == 'run_api_tests' or receipt is current_run)),
                    joint_context=dict(owner=owner, project=key, story=story, version=version['id'], app=receipt.get('app_id'),
                                       policy=policies.get(key, {}).get(story) or {}) if receipt is current_run else None)
                for intent, receipt in scoped.items() if intent != 'run_api_tests' or can_view_api
            }
            if can_view_api and current_run is None and run_time is not None:
                item['commands']['run_tests']['joint_required'] = True
            item['reference_commands'] = {
                intent: {name: receipt[name] for name in ('id', 'status', 'updated_at', 'materials') if name in receipt}
                for intent, receipt in unverified.items()
            }
            item['runs'] = _runs(actor, releases, key, projects[key], packages[key], story, version['id'],
                                scoped)
            item['workflow_status'] = item['status']
            item['status'] = personal_status(item['workflow_status'], item['runs'])
        version['requirements'].sort(key=lambda row: (ORDER[row['status']], row['title'], row['id']))
    return dict(status='partial' if incomplete else 'ready', versions=groups, checked_at=now_ms, **extra)
