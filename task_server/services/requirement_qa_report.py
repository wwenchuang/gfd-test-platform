"""Summarize scoped QA executions and confirm the mapped Feishu QA node."""
import re
from urllib.parse import urlsplit

from . import business_line_service, feishu_project_client as project
from .feishu_requirement_sync import KEY, _value
from .my_test_versions import (
    batch_outcome, command_build_sequence, is_api_debug, latest_build_indices, matches_release,
    mixed_build_versions, package_bindings,
)
from .ui_business_outcome import is_preflight_blocked
from .requirement_api_scenarios import order_pending

QA_NAMES = {"qa测试环境验证", "测试环境验证"}
ACTION = "prepare_qa_report"
TERMINAL = {
    "qa_report_ready", "qa_report_incomplete", "qa_report_mapping_missing", "qa_version_unverified",
    "qa_node_unverified", "qa_node_owner_unverified", "qa_report_field_occupied", "qa_completed",
}


REPORT_TARGETS = ("android", "ios", "pad")
MANUAL_OUTCOMES = {"passed", "failed", "blocked", "not_run", "not_applicable"}
DEFECT_GRADES = ("fatal", "serious", "normal", "minor")
MAX_DEFECT_COUNT = 9999


def normalize_details(payload):
    if not isinstance(payload, dict) or set(payload) - {"coverage", "unfiled", "filed", "note"}:
        raise ValueError("报告补录数据无效")
    coverage, unfiled, filed, note = (payload.get("coverage", {}), payload.get("unfiled", {}),
                                       payload.get("filed", []), payload.get("note", ""))
    if (not isinstance(coverage, dict) or any(key not in REPORT_TARGETS or not isinstance(value, str)
            or value not in MANUAL_OUTCOMES for key, value in coverage.items())):
        raise ValueError("请选择有效的测试端和人工结果")
    if not isinstance(note, str) or len(note) > 500:
        raise ValueError("测试说明不能超过 500 字")
    if not isinstance(unfiled, dict) or set(unfiled) - set(DEFECT_GRADES):
        raise ValueError("未提单缺陷等级无效")
    for row in unfiled.values():
        if (not isinstance(row, dict) or set(row) != {"count", "verified_fixed"}
                or any(type(number) is not int for number in row.values())
                or not 0 <= row["verified_fixed"] <= row["count"] <= MAX_DEFECT_COUNT):
            raise ValueError("已复测通过数不能超过该等级未提单数")
    if not isinstance(filed, list) or len(filed) > 50:
        raise ValueError("最多补录 50 个飞书单号")
    issues = {}
    for row in filed:
        if (not isinstance(row, dict) or set(row) != {"id", "grade"}
                or not isinstance(row["id"], str) or not re.fullmatch(r"[1-9][0-9]{0,19}", row["id"])
                or row["grade"] not in (*DEFECT_GRADES, "unknown")):
            raise ValueError("飞书单号或缺陷等级无效")
        identifier, grade = row["id"], row["grade"]
        if identifier in issues and issues[identifier] != grade:
            raise ValueError("同一飞书单号只能填写一个等级")
        issues[identifier] = grade
    return dict(coverage=coverage, unfiled=unfiled, note=note.strip(),
                filed=[dict(id=identifier, grade=issues[identifier]) for identifier in sorted(issues)])


def _api_ready(scope, api):
    """Recheck the saved public receipt before applying manual notes, without dispatch."""
    if (not isinstance(scope, dict) or scope.get("status") != "confirmed" or not isinstance(api, dict)
            or order_pending(api) or is_api_debug(api) or "pilot_only" in api or "pilot_design_id" in api):
        return False
    if scope.get("api") == "not_applicable":
        return (api.get("status") == "api_not_applicable" and not api.get("api_execution_id")
                and isinstance(api.get("reason"), str) and bool(api["reason"].strip()))
    cases = api.get("api_cases")
    if (scope.get("api") != "required" or api.get("status") != "api_passed"
            or api.get("api_evidence_verified") is not True or not isinstance(cases, list) or not cases
            or not all(isinstance(api.get(key), str) and api[key].strip()
                       for key in ("api_execution_id", "api_job_id"))):
        return False
    seen, scenario_ids = set(), set()
    detailed = "api_scenario_coverage" in api or any(isinstance(c, dict) and "scenarios" in c for c in cases)
    for case in cases:
        if (not isinstance(case, dict) or case.get("status") != "PASSED"
                or not isinstance(case.get("execution_case_id"), str) or not case["execution_case_id"].strip()
                or case["execution_case_id"] in seen or type(case.get("assertions_checked")) is not int
                or case["assertions_checked"] <= 0):
            return False
        seen.add(case["execution_case_id"])
        if detailed:
            rows = case.get("scenarios")
            if not isinstance(rows, list) or not rows:
                return False
            for row in rows:
                sid = row.get("id") if isinstance(row, dict) else None
                if not isinstance(sid, str) or not sid.strip() or sid in scenario_ids or row.get("status") != "PASSED":
                    return False
                scenario_ids.add(sid)
    if detailed:
        totals = api.get("api_scenario_coverage")
        n = len(scenario_ids)
        return (totals == dict(total=n, passed=n, failed=0, unverified=0)
                and all(type(count) is int for count in totals.values()))
    return True


def with_details(report, details):
    recorded = {str(identifier): "unknown" for identifier in report.get("issue_ids", ())}
    recorded.update({row["id"]: row["grade"] for row in details["filed"]})
    unfiled = details["unfiled"]
    stats = {grade: sum(level == grade for level in recorded.values()) + unfiled.get(grade, {}).get("count", 0)
             for grade in DEFECT_GRADES}
    stats["unknown"] = sum(level == "unknown" for level in recorded.values())
    total = sum(stats.values())
    stats.update(total=total, filed=len(recorded), unfiled=sum(row["count"] for row in unfiled.values()) if unfiled else None,
                 verified_fixed=sum(row["verified_fixed"] for row in unfiled.values()))
    automatic = report.get("automation_accepted", report["accepted"])
    if any(key in report for key in ("planning_version_id", "scope", "joint_api")):
        api = report.get("joint_api")
        if not _api_ready(report.get("scope"), api):
            automatic = False
            if (not isinstance(api, dict) or not api.get("status") or is_api_debug(api)
                    or (api["status"] in ("api_passed", "api_not_applicable") and not order_pending(api))):
                report = dict(report, joint_api=dict(status="api_coverage_blocked",
                              reason="api_receipt_unverified", api_evidence_verified=False))
    accepted = automatic and not ({"failed", "blocked", "not_run"} & set(details["coverage"].values()))
    return dict(report, automation_accepted=automatic, accepted=accepted, details=details,
                defect_statistics=stats, recorded_issues=[dict(id=key, grade=recorded[key]) for key in sorted(recorded)])


def _case_evidence(batch, attempts):
    labels = {row['case_id']: (row.get('metadata') or {}).get('task_name') or row.get('case_name')
              for row in batch.get('snapshots', ()) if row.get('case_id')}
    latest = {}
    for index, attempt in enumerate(attempts):
        key = (attempt.get('case_id') or index, attempt.get('runner_id'), attempt.get('device_id'))
        if key not in latest or (attempt.get('attempt_no') or 0) >= (latest[key].get('attempt_no') or 0):
            latest[key] = attempt
    counts = dict(passed=0, failed=0, blocked=0, not_run=0, incomplete=0)
    concerns, devices, executed_titles = [], set(), []
    for attempt in latest.values():
        outcome = attempt.get('status')
        target = (attempt.get('target_resolution') or {}).get('device_snapshot') or {}
        device = target.get('label') or target.get('model')
        if isinstance(device, str) and device:
            devices.add(device)
        if is_preflight_blocked(attempt):
            key = 'blocked'
        elif outcome in {'passed', 'failed'} and attempt.get('job_id'):
            key = outcome
        elif outcome in {'not_run', 'skipped'} or (outcome in {'queued', 'pending'} and not attempt.get('job_id')):
            key = 'not_run'
        else:
            key = 'incomplete'
        counts[key] += 1
        name = labels.get(attempt.get('case_id'))
        if key in {'passed', 'failed'} and name and name not in executed_titles:
            executed_titles.append(name)
        if key in {'blocked', 'failed', 'incomplete'}:
            reason = attempt.get('block_message') if key == 'blocked' else None
            issue = dict(title=str(name or '查看原始用例')[:160], status=key,
                         reason=' '.join(reason.split())[:240] if isinstance(reason, str) else '')
            attempt_id = attempt.get('attempt_id')
            if isinstance(attempt_id, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,128}', attempt_id):
                issue['attempt_id'] = attempt_id
            concerns.append(issue)
    return counts, concerns, sorted(devices), [str(name)[:160] for name in executed_titles[:4]]


def _phase(owner, app, platform, build, batch, batch_id):
    from .requirement_environment import missing_readback
    if not batch:
        return {"status": "not_run"}
    attempts = batch.get("case_attempts") or []
    expected = (batch.get("selection") or {}).get("expected_build") or {}
    if (not batch_id or batch.get("ui_batch_id", batch_id) != batch_id
            or batch.get("owner_user_id") != owner or batch.get("app_id") != app
            or not build.get("package") or not build.get("version")
            or (build.get("code") not in (None, "") and str(expected.get("version_code")) != str(build["code"]))
            or not build.get("id") or expected.get("build_id") != build["id"]
            or expected.get("environment") != "qa" or expected.get("package") != build.get("package")
            or expected.get("version_name") != build.get("version")
            or not attempts or any(attempt.get("platform") != platform for attempt in attempts)
            or missing_readback(batch)):
        return {"status": "unverified"}
    status = batch_outcome(batch)
    passed = sum(attempt.get("status") == "passed" and bool(attempt.get("job_id"))
                 and not is_preflight_blocked(attempt) for attempt in attempts)
    if status == "passed" and (passed != len(attempts) or not batch.get("finished_ns")):
        status = "unverified"
    case_counts, concerns, devices, executed_titles = _case_evidence(batch, attempts)
    revision = batch.get('report_revision')
    archived = (batch.get('report_status') == 'ready' and isinstance(revision, str)
                and bool(re.fullmatch(r'[0-9a-f]{64}', revision)))
    return dict(status=status, id=batch_id, passed=passed, total=len(attempts),
                case_counts=case_counts, concerns=concerns, devices=devices, executed_titles=executed_titles,
                started_ms=(batch.get("started_ns") or 0) // 1_000_000,
                finished_ms=(batch.get("finished_ns") or 0) // 1_000_000,
                settled=bool(batch.get("execution_settled")), archived=archived,
                report_revision=revision if archived else None)


def command_batches(receipt, build):
    """Do not infer a regression from the name of the submit call alone."""
    phases = {field: [] for field in ('smoke', 'remaining')}
    for field, ids in phases.items():
        for run in receipt.get(field) or ():
            context = run.get('build_context') or {}
            if context.get('phase', field) != field or any(
                    key in context and str(context[key]) != str(build.get(key))
                    for key in ('platform', 'build_id', 'package', 'version_name', 'version_code')):
                continue
            if context.get('environment', 'qa') != 'qa':
                continue
            ids.extend(batch['ui_batch_id'] for batch in run.get('batches') or ()
                       if batch.get('platform') == build.get('platform')
                       and isinstance(batch.get('ui_batch_id'), str) and batch['ui_batch_id'])
        # One command dispatches at most one batch per phase and platform.
        phases[field] = ids[:1] if len(set(ids)) == 1 else []
    return phases


def _same_build(left, right):
    if not all(left.get(key) and left[key] == right.get(key) for key in ("id", "package", "version")):
        return False
    return (str(left.get("code")) == str(right.get("code")) and
            (not left.get("sequence") or not right.get("sequence")
             or str(left["sequence"]) == str(right["sequence"])))


def summarize(cfg, owner, story, version, platforms, releases, receipt, read_batch, *, review_batch=None):
    candidates, conflicts, associated = {}, set(), []
    packages = package_bindings([cfg], cfg["project_key"], {cfg["app_id"]},
                                lookup=business_line_service.configured_test_application)[cfg["app_id"]]
    bound = (receipt.get("planning_version_ids") == [version] and receipt.get("app_id") == cfg["app_id"]
             and bool(receipt.get("builds")))
    if bound and not is_api_debug(receipt):
        for build in receipt["builds"]:
            platform = build.get("platform")
            if platform not in platforms or not build.get("package") or packages.get(platform) != build["package"]:
                continue
            identity = dict(id=build.get("build_id"), package=build["package"], version=build.get("version_name"),
                            code=build.get("version_code"), sequence=command_build_sequence(receipt, build))
            phases = command_batches(receipt, build)
            smoke = next(iter(phases["smoke"]), None)
            regression = next(iter(phases["remaining"]), None)
            if platform in candidates:
                conflicts.add(platform)
            candidates.setdefault(platform, (identity, smoke, regression, None))
            if review_batch:
                associated.extend((identifier, platform, identity) for identifier in (smoke, regression) if identifier)

    def created(platform, build, identifier):
        batch = read_batch(identifier)
        if not _phase(owner, cfg["app_id"], platform, build, batch, identifier).get("id"):
            return None
        stamp = batch.get("created_ns")
        return stamp if type(stamp) is int and stamp > 0 else None

    per_platform = {}
    for scope, _, smoke, regression, installed in releases:
        platform = scope.get("platform")
        if (platform not in platforms or not packages.get(platform)
                or not matches_release(scope, cfg["project_key"], {packages[platform]}, story, version)):
            continue
        build = dict(id=scope.get("message_id"), package=scope.get("package"),
                     version=scope.get("version"), sequence=scope.get("build"),
                     code=scope.get("code") or (scope.get("identity") or {}).get("version_code"))
        if review_batch:
            associated.extend((identifier, platform, build) for identifier in (smoke, regression) if identifier)
        per_platform.setdefault(platform, []).append((build, smoke, regression, installed))

    for platform, runs in per_platform.items():
        if not bound:
            newest = latest_build_indices([run[0] for run in runs])
            if not newest:
                conflicts.add(platform)
                # Keep the highest known notice visible without attributing a run.
                known = [r[0] for r in runs if re.fullmatch(r"[0-9]{1,20}", str(r[0].get("sequence")))]
                if known:
                    candidates[platform] = (max(known, key=lambda b: int(b["sequence"])), None, None, None)
                continue
            selected = [runs[i] for i in newest]
            if len(selected) > 1:
                # Only order revisions of the same package by their actual batch time.
                ranked = [(created(platform, run[0], run[1]) if run[1] else None, run) for run in selected]
                latest = max((stamp or 0 for stamp, _ in ranked), default=0)
                selected = [run for stamp, run in ranked if stamp == latest]
                if any(not stamp for stamp, _ in ranked) or len({r[1:3] for r in selected}) != 1:
                    conflicts.add(platform)
                    continue
            candidates[platform] = selected[0]
            continue
        # An explicitly bound command owns the entire run, including missing phases
        # and platforms. Only its own installation proof can be reused.
        if platform not in candidates:
            continue
        current, first, remaining, proof = candidates[platform]
        newest = latest_build_indices([current, *(run[0] for run in runs)])
        if 0 not in newest:
            conflicts.add(platform)
        for build, smoke, regression, installed in runs:
            if not _same_build(current, build):
                continue
            if first and first == smoke:
                current["sequence"] = current.get("sequence") or build["sequence"]
                candidates[platform] = (current, first, remaining, proof or installed)
            # Never compare batches across packages, phases or platforms.
            for selected, other in ((first, smoke), (remaining, regression)):
                if not selected or not other or selected == other:
                    continue
                actual, competing = created(platform, current, selected), created(platform, build, other)
                if not actual or not competing or actual <= competing:
                    conflicts.add(platform)

    def phase(platform, build, identifier):
        if not identifier:
            return {"status": "not_run"}
        return _phase(owner, cfg["app_id"], platform, build, read_batch(identifier), identifier)

    evidence = []
    for platform in platforms:
        build, smoke, regression, installed = candidates.get(platform, ({}, None, None, None))
        # A smoke-only plan may return the smoke receipt again on the remaining call.
        duplicate = smoke and regression == smoke
        first = phase(platform, build, smoke)
        evidence.append(dict(platform=platform, version=build.get("version"), build=build.get("sequence"),
                             package=build.get("package"), build_id=build.get("id"), version_code=build.get("code"),
                             installed=installed if first.get("id") else None, source_conflict=platform in conflicts,
                             smoke=first,
                             regression={"status": "unverified"} if duplicate else phase(platform, build, regression)))
    phases = [row[phase] for row in evidence for phase in ("smoke", "regression")]
    issues = set()
    checked = set()
    for identifier, platform, build in associated:
        if identifier in checked:
            continue
        batch = read_batch(identifier)
        if not batch or not batch.get("execution_settled") or not _phase(
                owner, cfg["app_id"], platform, build, batch, identifier).get("id"):
            continue
        checked.add(identifier)
        review = review_batch(batch) or {}
        issues.update(str(row["issue_id"]) for row in review.get("attempts", ())
                      if row.get("status") == "submitted" and type(row.get("issue_id")) is int and row["issue_id"] > 0)
    passed = bool(phases) and all(phase["status"] == "passed" and phase["settled"] and phase["archived"]
                                  and phase["finished_ms"] > 0 for phase in phases)
    conflict = mixed_build_versions(evidence)
    return dict(requirement_id=story, planning_version_id=version, platforms=evidence, issue_ids=sorted(issues),
                accepted=passed and not conflict and not conflicts, build_version_conflict=conflict,
                execution_source_conflict=bool(conflicts),
                last_execution_at=max((phase.get("finished_ms", 0) for phase in phases), default=0))


def publish(cfg, story, rule, url, version, fetch, headers):
    node_id, field = rule["node_id"], rule["link_field"]
    item = fetch()
    nodes = (item.get("workflow_infos") or {}).get("workflow_nodes") or []
    nodes = [node for node in nodes if node.get("id") == node_id
             and "".join(str(node.get("name", "")).lower().split()) in QA_NAMES]
    current = [node for node in (item.get("current_nodes") or []) if node.get("id") == node_id]
    linked = _value(item.get("fields") or [], field)
    expected = (url, {"link": url, "text": url})
    finished_at = nodes[0].get("actual_finish_time") if len(nodes) == 1 else None
    if str(item.get("id")) != story or planning_version(item) != version or len(nodes) != 1:
        return {"status": "qa_node_unverified"}
    if not current and finished_at and linked in expected:
        return {"status": "qa_completed", "feishu_finished_at": finished_at}
    if len(current) != 1 or finished_at:
        return {"status": "qa_node_unverified"}
    owners = current[0].get("owners") or nodes[0].get("owners") or []
    if not headers.get("X-USER-KEY") or headers["X-USER-KEY"] not in owners:
        return {"status": "qa_node_owner_unverified"}
    if linked and linked not in expected:
        return {"status": "qa_report_field_occupied"}
    prefix = f"/open_api/{cfg['project_key']}"
    if linked not in expected:
        project.project_put_item(f"{prefix}/work_item/story/{story}", {"update_fields": [
            {"field_key": field, "field_value": url},
        ]}, headers=headers)
        return {"status": "qa_report_link_pending"}
    project.project_post(f"{prefix}/workflow/story/{story}/node/{node_id}/operate",
                         {"action": "confirm"}, headers=headers)
    confirmed = fetch()
    timestamp = next((node.get("actual_finish_time") for node in
                      (confirmed.get("workflow_infos") or {}).get("workflow_nodes") or []
                      if node.get("id") == node_id), None)
    if (str(confirmed.get("id")) == story and planning_version(confirmed) == version and timestamp
            and _value(confirmed.get("fields") or [], field) in expected
            and not any(node.get("id") == node_id for node in confirmed.get("current_nodes") or [])):
        return {"status": "qa_completed", "feishu_finished_at": timestamp}
    return {"status": "qa_confirmation_pending"}


def planning_version(item):
    values = _value(item.get("fields") or [], "planning_version")
    if isinstance(values, list) and values and all(type(value) in (str, int) and str(value).isascii()
                                                  and str(value).isdigit() for value in values):
        unique = {str(value) for value in values}
        if len(unique) == 1:
            return unique.pop()
    return None


def report_url(base, identifier):
    parsed = urlsplit(base)
    if (parsed.scheme in {"http", "https"} and parsed.hostname and not parsed.username
            and not parsed.query and not parsed.fragment and parsed.path in {"", "/"}):
        return base.rstrip("/") + "/task-manager.html?workbench_view=home&requirement_command=" + identifier
    return None


def mapping(rule):
    return isinstance(rule, dict) and all(isinstance(rule.get(key), str) and KEY.fullmatch(rule[key])
                                         for key in ("node_id", "link_field"))
