"""Summarize version-bound mobile execution from workbench receipts."""

from collections import defaultdict
from contextlib import closing
from functools import lru_cache
import json
import re
import sqlite3

from . import my_test_versions, requirement_api_command, requirement_design, requirement_qa_report
from . import requirement_version_scope as applicability_scope
from .ui_execution_contract import AccessDenied, require_ui_actor
from .ui_execution_service import get_ui_batch


PLATFORMS = applicability_scope.MOBILE
PHASES = ('smoke', 'regression')
CASES = ('passed', 'failed', 'blocked', 'not_run', 'incomplete')
BATCH_ID = re.compile(r'uib_[0-9a-f]{32}')


def _command_receipts(owner, project, apps, stories, version):
    path = requirement_design._root() / 'requirement-design.sqlite3'
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=3)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='requirement_commands'").fetchone():
            return []
        rows = []
        # Some historical command tables predate the task id. They cannot prove a joint API run.
        columns = {col[1] for col in db.execute('PRAGMA table_info(requirement_commands)')}
        for job, intent, config, story, raw in db.execute(
                f'''SELECT {"id" if "id" in columns else "NULL"},{"intent" if "intent" in columns else "NULL"},
                           config_key,story,result FROM requirement_commands
                   WHERE owner=? ORDER BY rowid DESC''', (owner,)):
            if story not in stories:
                continue
            key, app = json.loads(config)
            if key != project or app not in apps:
                continue
            receipt = json.loads(raw)
            if my_test_versions._command_version(receipt) not in (None, version) or receipt.get('app_id', app) != app:
                continue
            # Include queued work in the ordering, before looking for a completed API receipt.
            # A defect-only run contributes mobile evidence but cannot replace the full task.
            complete_run = intent == 'run_tests' or receipt.get('full_lifecycle') is True
            run = receipt.get('lifecycle_execution', receipt)
            stamp = receipt.get('updated_at', 0)
            stamp = stamp if type(stamp) is int else 0
            if (complete_run and receipt.get('joint_required') and my_test_versions._command_version(receipt) == version
                    and (not isinstance(run, dict) or not run.get('builds') or run.get('planning_version_ids') != [version])):
                rows.append((story, app, dict(_waiting_joint=True, _updated=stamp)))
                continue
            if (isinstance(run, dict) and run.get('app_id', app) == app and run.get('planning_version_ids') == [version]
                    and my_test_versions._command_version(run) == version):
                if run.get('joint_api'):
                    run = dict(run, _job_id=job)
                if stamp:
                    run = dict(run, _updated=stamp)
                if intent == 'regress_build':
                    run = dict(run, _targeted=True)
                rows.append((story, app, run))
        return rows


def _candidates(project, version, stories, packages, releases, commands):
    for scope, _, smoke, regression, _ in releases:
        story, package, platform = str(scope.get('requirement_id')), scope.get('package'), scope.get('platform')
        if story not in stories or platform not in PLATFORMS or not my_test_versions.matches_release(
                scope, project, {package}, story, version):
            continue
        allowed = {app for app, platforms in packages.items() if platforms.get(platform) == package}
        if not allowed or not package:
            continue
        build = dict(id=scope.get('message_id'), package=package, version=scope.get('version'),
                     code=scope.get('code') or (scope.get('identity') or {}).get('version_code'), sequence=scope.get('build'))
        yield story, platform, build, allowed, dict(smoke=[smoke], regression=[regression])

    for story, app, receipt in commands:
        if my_test_versions.is_api_debug(receipt):
            continue
        for row in receipt.get('builds') or []:
            platform, package = row.get('platform'), row.get('package')
            if platform not in PLATFORMS or not package or packages[app].get(platform) != package:
                continue
            build = dict(id=row.get('build_id'), package=package, version=row.get('version_name'),
                         code=row.get('version_code'), sequence=my_test_versions.command_build_sequence(receipt, row))
            phases = requirement_qa_report.command_batches(receipt, row)
            yield story, platform, build, {app}, dict(smoke=phases['smoke'], regression=phases['remaining'])


def _same_stage(owner, app, build, stage, identifiers, read_batch):
    identifier = stage.get('id')
    if (not identifier or identifiers != [identifier] or not stage.get('archived') or not stage.get('settled')
            or build.get('environment') != 'qa' or not str(build.get('version_code') or '').strip()):
        return False
    pinned = dict(id=build.get('build_id'), version=build.get('version_name'),
                  package=build.get('package'), code=build.get('version_code'))
    match = requirement_qa_report._phase(owner, app, build['platform'], pinned, read_batch(identifier), identifier)
    return (match.get('id') == identifier and match.get('settled') and match.get('archived')
            and match['report_revision'] == stage.get('report_revision'))


def _joint_outcome(owner, project, story, version, declared, mobile, commands, read_batch, verify):
    """Require the same command, app, platform builds and two mobile stages. Never start a job."""
    api = declared.get('api')
    if api != 'required':
        return dict(status={'unknown':'scope_unknown', 'conflict':'scope_conflict',
                            'not_applicable':'not_applicable'}.get(api, 'scope_unknown'))
    # Receipts are newest first. A fresh run can reuse mobile batches while its
    # API stage is still pending. Never fall back to an older command's approval.
    latest = {}
    for key, app, run in commands:
        if (key != story or run.get('_targeted') or my_test_versions.is_api_debug(run)
                or not (run.get('builds') or run.get('_waiting_joint'))):
            continue
        stamp = run.get('_updated', 0)
        if app not in latest or stamp > latest[app].get('_updated', 0):
            latest[app] = run
        elif stamp and stamp == latest[app].get('_updated'):
            latest[app] = dict(_waiting_joint=True, _updated=stamp)
    candidates = [(app, run) for app, run in latest.items() if run.get('joint_api')]
    if not candidates:
        return dict(status='missing')
    pending = dict(status='unverified')
    targets = set(declared['required_platforms']).intersection(PLATFORMS)
    if not targets or not verify:
        return pending
    matched = []
    for app, run in candidates:
        builds, joint = run.get('builds'), run['joint_api']
        if (not isinstance(joint, dict) or not isinstance(builds, list) or len(builds) != len(targets)
                or {b.get('platform') for b in builds if isinstance(b, dict)} != targets
                or run.get('planning_version_ids') != [version] or run.get('app_id', app) != app
                or ('_job_id' in run and (not run['_job_id'] or not isinstance(joint.get('api_target'), dict)
                    or joint['api_target'].get('job_id') != run['_job_id']))):
            continue
        # The worker intentionally stops before submitting the remaining mobile
        # cases when a formal API failure is confirmed after smoke. A pass still
        # requires both stages. Never waive a present but invalid stage.
        failure_before_regression = joint.get('status') == 'api_failed' and run.get('remaining') in (None, [])
        held = failure_before_regression and run.get('status') == 'joint_api_failed'
        # A confirmed mobile smoke failure takes precedence in the worker's
        # status. Show both failures without attributing the stop to API alone.
        both_failed = (failure_before_regression and run.get('status') == 'smoke_blocked'
                       and any(mobile[platform]['phases']['smoke']['status'] in
                               {'failed', 'blocked', 'preflight_blocked'} for platform in targets))
        for build in builds:
            phases = mobile[build['platform']]['phases']
            ids = requirement_qa_report.command_batches(run, build)
            if not _same_stage(owner, app, build, phases['smoke'], ids['smoke'], read_batch):
                break
            if held or both_failed:
                if phases['regression']['status'] != 'missing':
                    break
            elif not _same_stage(owner, app, build, phases['regression'], ids['remaining'], read_batch):
                break
        else:
            matched.append((app, builds, joint, run.get('_job_id'), held))
    if len(matched) != 1:
        return pending
    app, builds, joint, job, held = matched[0]
    if (my_test_versions.is_api_debug(joint) or joint.get('api_evidence_verified') is not True
            or joint.get('status') not in {'api_passed', 'api_failed'}):
        return pending
    try:
        checked = verify(joint, project=project, story=story, app_id=app, version_id=version, builds=builds,
                         **({'job_id':job} if job else {}))
    except (AccessDenied, OSError, sqlite3.Error, ValueError, RuntimeError, KeyError, TypeError):
        return pending
    if (not isinstance(checked, dict) or checked.get('api_evidence_verified') is not True
            or checked.get('status') != joint.get('status')
            or not isinstance(checked.get('api_cases'), list) or not checked['api_cases']
            or checked['api_cases'] != joint.get('api_cases')
            or not checked.get('api_execution_id') or checked.get('api_execution_id') != joint.get('api_execution_id')
            or checked.get('api_execution_type') != 'baseline_regression'
            or checked.get('api_execution_source') != 'baseline_regression'):
        return pending
    from .requirement_api_scenarios import order_pending
    if order_pending(checked):
        return pending
    state = 'accepted' if checked['status'] == 'api_passed' else 'failed'
    return dict(status=state, api_execution_id=checked['api_execution_id'], regression_held=held)


def summarize(owner, project, version, target, stories, packages, releases, commands, read_batch, *,
              issues=(), verify_api=None):
    candidates = defaultdict(dict)
    issues = list(issues)
    for story, platform, build, allowed, batches in _candidates(project, version, stories, packages, releases, commands):
        if not build['id'] or not build['version']:
            continue
        scope = candidates[story, platform]
        # A reviewed script gets a new smoke even on the same notice and device.
        # Never complete that new revision with an earlier revision's regression.
        smoke_ids = tuple(i for i in batches.get('smoke', ()) if isinstance(i, str) and BATCH_ID.fullmatch(i))
        anchor = ('smoke', smoke_ids) if smoke_ids else ('regression', tuple(
            i for i in batches.get('regression', ()) if isinstance(i, str) and BATCH_ID.fullmatch(i)))
        entry = scope.setdefault((build['id'], build['version'], build['package'], str(build['code']), anchor), dict(
            identity=build, version=build['version'], build=build['sequence'] or build['code'], phases={}, latest=0))
        for phase in PHASES:
            for identifier in batches.get(phase, ()):
                if not isinstance(identifier, str) or not BATCH_ID.fullmatch(identifier):
                    continue
                batch = read_batch(identifier)
                app = (batch or {}).get('app_id')
                expected = ((batch or {}).get('selection') or {}).get('expected_build') or {}
                rank = (batch or {}).get('created_ns', 0) or 0
                entry['latest'] = max(entry['latest'], rank)
                prior_rank, prior = entry['phases'].get(phase, (-1, {}))
                if rank < prior_rank or (rank == prior_rank and prior.get('id')):
                    continue
                evidence = {}
                if (app in allowed and build['code'] and str(expected.get('version_code')) == str(build['code'])
                        and not (phase == 'regression' and identifier in smoke_ids)):
                    evidence = requirement_qa_report._phase(owner, app, platform, build, batch, identifier)
                if not evidence.get('id'):
                    entry['phases'][phase] = (rank, {'status': 'unverified'})
                    continue
                result = {key: evidence[key] for key in ('id', 'status', 'settled', 'archived', 'report_revision', 'case_counts', 'finished_ms')}
                entry['phases'][phase] = rank, result

    # Unscoped historical id lists keep their legacy display. Current reports pass a
    # mapping of requirement rows, including explicit unknown/contradictory scopes.
    scopes = {key: applicability_scope.for_report(row) for key, row in stories.items()} if isinstance(stories, dict) else {}
    summary = {}
    coverage = {story: {} for story in stories}
    for platform in PLATFORMS:
        totals = summary[platform] = {phase: dict(required=0, not_applicable=0, scope_unknown=0, scope_conflict=0,
                                                   verified=0, missing=0, unverified=0, failed_batches=0,
                                                   incomplete=0, case_counts=dict.fromkeys(CASES, 0))
                                      for phase in PHASES}
        seen = {phase: set() for phase in PHASES}
        for story in stories:
            builds = sorted(candidates[story, platform].values(), key=lambda row: row['latest'], reverse=True)
            applicability = 'required'
            if story in scopes:
                declared = scopes[story]
                if declared['status'] != 'confirmed':
                    applicability = 'scope_' + declared['status']
                elif platform not in declared['required_platforms']:
                    applicability = 'not_applicable'
            matched = [row for row in builds if applicability == 'required' and target
                       and row['version'].lower().removeprefix('v') == target]
            selected_build = my_test_versions.latest_build_indices([row['identity'] for row in matched])
            latest = matched[selected_build[0]] if selected_build else None
            if matched and (not latest or (len(selected_build) > 1 and (
                    not matched[selected_build[-1]]['latest']
                    or matched[selected_build[1]]['latest'] == latest['latest']))):
                issues.append(f"需求 {story} 的 {platform} 构建或执行顺序不明确，待核对。")
                latest = None
            selected = {}
            for phase in PHASES:
                counter = totals[phase]
                counter[applicability] += 1
                if applicability != 'required':
                    selected[phase] = dict(status=applicability)
                    continue
                result = latest['phases'].get(phase, (0, {'status': 'missing'}))[1] if latest else {'status': 'missing'}
                selected[phase] = result
                if result.get('id'):
                    counter['verified'] += 1
                    if (not result['settled'] or not result['archived'] or result['case_counts']['incomplete']
                            or result['status'] not in {'passed', 'failed', 'preflight_blocked', 'blocked'}):
                        counter['incomplete'] += 1
                    if result['id'] not in seen[phase]:
                        seen[phase].add(result['id'])
                        counter['failed_batches'] += result['status'] == 'failed'
                        for key, count in result['case_counts'].items():
                            counter['case_counts'][key] += count
                else:
                    counter[result['status']] += 1
            coverage[story][platform] = dict(
                version=latest['version'] if latest else None, build=latest['build'] if latest else None,
                phases=selected, references=[
                    dict(version=row['version'], build=row['build'],
                         phases={phase: record for phase, (_, record) in row['phases'].items() if record.get('id')})
                    for row in builds if row is not latest and any(record.get('id') for _, record in row['phases'].values())
                ])
    api = dict(required=0, accepted=0, failed=0, missing=0, unverified=0, not_applicable=0,
               scope_unknown=0, scope_conflict=0)
    for story, declared in scopes.items():
        outcome = _joint_outcome(owner, project, story, version, declared, coverage[story], commands, read_batch, verify_api)
        coverage[story]['api'] = outcome
        if outcome.get('regression_held'):
            for platform in PLATFORMS:
                phase = coverage[story][platform]['phases']['regression']
                if phase['status'] == 'missing':
                    phase['reason'] = 'joint_api_failed'
        api['required'] += declared.get('api') == 'required'
        api[outcome['status']] += 1
    return dict(target=target, summary=summary, coverage=coverage, issues=issues, api=api)


def read(actor, project, configs, stories, version, target, *, policies=None):
    owner = actor['user_id']
    packages = my_test_versions.package_bindings(configs, project, {cfg['app_id'] for cfg in configs})
    issues = []
    try:
        releases = my_test_versions._release_rows(owner)
    except (OSError, sqlite3.Error, ValueError):
        releases = []
        issues.append('发包验收回执暂时无法读取。')
    try:
        commands = _command_receipts(owner, project, packages, stories, version)
    except (OSError, sqlite3.Error, ValueError):
        commands = []
        issues.append('工作台执行回执暂时无法读取。')

    @lru_cache(maxsize=128)
    def read_batch(identifier):
        try:
            return get_ui_batch(actor, identifier)
        except (AccessDenied, OSError, sqlite3.Error, ValueError):
            return None

    if not target and (not isinstance(stories, dict) or any(
            set(applicability_scope.for_report(row)['required_platforms']).intersection(PLATFORMS)
            for row in stories.values())):
        issues.append('飞书版本标题中的目标 App 版本号待核对。')
    profile = require_ui_actor(actor, permission='ui.view')
    can_view_api = profile.get('is_superuser') or 'api.view' in (profile.get('permissions') or ())

    def verify_api(receipt, **binding):
        # require_ui_actor verifies the existing trusted actor context and app permission.
        require_ui_actor(actor, permission='ui.view', app_id=binding['app_id'])
        policy = (policies or {}).get(project, {}).get(binding['story'], {})
        if requirement_api_command.joint_applicability(policy, version_id=version) != 'required':
            return None
        return requirement_api_command.joint_result(receipt, **binding, policy=policy)

    return summarize(owner, project, version, target, stories, packages, releases, commands, read_batch,
                     issues=issues, verify_api=verify_api if can_view_api else None)
