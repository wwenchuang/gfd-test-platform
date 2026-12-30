"""One approved, read-only API baseline execution per requirement command.

Never infer approval from a debug rule, recent run or matching display name.
The API execution records a digest of the exact command, builds and baseline
versions in its immutable task snapshot. Only the summary leaves this module.
"""
import hashlib
import json
import re
from collections import Counter
from collections.abc import Mapping
from urllib.parse import urlsplit

from .operation_attribution import current_actor
from . import requirement_api_environment as qa, requirement_api_scenarios as scenarios

_CONTEXT = ("project_id", "source_revision_id", "environment_revision_id")
_BUILD = ("platform", "package", "build_id", "version_name", "version_code", "source_id", "environment")
_KIND = "baseline_regression"


def _id(value):
    return isinstance(value, str) and bool(value.strip()) and value.strip() == value


def _require(condition):
    if not condition:
        raise ValueError("api_scope_unverified")


def joint_applicability(policy, *, version_id):
    rule = policy.get("joint_api") if isinstance(policy, Mapping) else None
    if not isinstance(rule, dict) or not _id(version_id) or rule.get("planning_version_id") != version_id:
        return "unknown"
    if "pilot_only" in rule or "pilot_design_id" in rule:
        if (rule.get("pilot_only") is not True or not _id(rule.get("pilot_design_id"))
                or not rule.get("material_source_id") or not rule.get("scenarios")):
            return "unknown"
    if "material_source_id" in rule and not (
            _id(rule["material_source_id"]) and re.fullmatch(r"[a-f0-9]{64}", rule["material_source_id"])):
        return "unknown"
    if rule.get("applicable") is False:
        return "not_applicable" if (_id(rule.get("reason")) and not rule.get("baseline_ids")
                                    and "scenarios" not in rule) else "unknown"
    ids = rule.get("baseline_ids")
    if (rule.get("applicable", True) is not True or not all(_id(rule.get(key)) for key in _CONTEXT)
            or not isinstance(ids, list) or not 1 <= len(ids) <= 500 or not all(map(_id, ids))
            or len(set(ids)) != len(ids) or not _id(rule.get("base_url"))):
        return "unknown"
    try:
        if "scenarios" in rule:
            scenarios.validate_scenarios(rule)
        base = urlsplit(rule["base_url"])
        if (base.scheme != "https" or not base.hostname or base.username is not None
                or base.query or base.fragment or base.port == 0 or "\\" in rule["base_url"]):
            return "unknown"
    except ValueError:
        return "unknown"
    return "required"


def _target(job_id, project, story, app_id, version_id, builds):
    _require(all(map(_id, (job_id, project, story, app_id, version_id))))
    _require(isinstance(builds, (list, tuple)) and 1 <= len(builds) <= 2)
    rows = []
    for build in builds:
        _require(isinstance(build, Mapping) and build.get("environment") == "qa"
                 and build.get("platform") in ("android", "ios"))
        row = {k: build.get(k) for k in _BUILD}
        for key in ("version_code", "build_id"):
            if type(row[key]) is int and row[key] > 0:
                row[key] = str(row[key])
        _require(all(map(_id, row.values())))
        rows.append(row)
    _require(len({r["platform"] for r in rows}) == len(rows)
             and len({r["source_id"] for r in rows}) == 1
             and len({r["version_name"].lower().removeprefix("v") for r in rows}) == 1)
    return dict(job_id=job_id, project=project, story=story, app_id=app_id, version_id=version_id,
                builds=sorted(rows, key=lambda row: row["platform"]))


def _sha(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _scope(rule):
    scope = dict({key: rule[key] for key in _CONTEXT}, baseline_ids=sorted(rule["baseline_ids"]),
                 base_sha256=_sha(rule["base_url"].rstrip("/")))
    if "material_source_id" in rule:
        scope["material_source_id"] = rule["material_source_id"]
    if "scenarios" in rule:
        scope["scenarios_sha256"] = _sha(sorted(scenarios.validate_scenarios(rule), key=lambda row: row["id"]))
    return scope


def _check_material(scope, target):
    if "material_source_id" in scope:
        _require(all(build["source_id"] == scope["material_source_id"] for build in target["builds"]))


def _key(target):
    return "requirement-joint-" + _sha(target["job_id"])


def _binding(receipt):
    return _sha({key: receipt[key] for key in ("api_target", "api_scope", "api_plan")})


def _approved_plan(factory, rule, actor, packages):
    from task_server.api_testing import access
    from task_server.api_testing.repositories.execution_repository import ExecutionRepository
    from task_server.api_testing.repositories.case_repository import CaseRepository
    from task_server.api_testing.services.case_service import CaseService
    from task_server.api_testing.services.environment_service import EnvironmentService

    project, source, environment = (rule[key] for key in _CONTEXT)
    by_baseline = {}
    if "scenarios" in rule:
        for row in scenarios.validate_scenarios(rule):
            by_baseline.setdefault(row["baseline_id"], []).append(row)
    with factory() as session:
        repo = ExecutionRepository(session)
        cases = CaseRepository(session)
        access.require_execution_environment(session, environment, actor, project)
        src = repo.get_source_revision(source)
        env = repo.get_environment_revision(environment)
        access.require_resource(session, src, actor)
        access.require_resource(session, env, actor)
        asset = repo.get_source(src.source_id)
        server = qa.verify_revision(session, repo, environment, project)
        _require(asset.project_id == project and asset.status == "active"
                 and asset.active_revision_id == source and server.source_id in (None, asset.id))
        baselines = [cases.get_baseline(key) for key in sorted(rule["baseline_ids"])]
        for b in baselines:
            access.require_resource(session, b, actor)
            _require(b.status == "active" and b.project_id == project and b.environment_revision_id == environment)
        _require(len({b.case_id for b in baselines}) == len(baselines))
        versions = repo.get_case_versions(b.case_version_id for b in baselines)
        parents = repo.get_cases(b.case_id for b in baselines)
        endpoints = repo.get_endpoints(v.endpoint_id for v in versions.values())
        rows = []
        for b in baselines:
            version, case = versions[b.case_version_id], parents[b.case_id]
            endpoint = endpoints[version.endpoint_id]
            _require(case.project_id == project and case.status != "archived" and case.active_version_id == version.id
                     and version.case_id == case.id and case.endpoint_id == endpoint.id and endpoint.revision_id == source)
            view = CaseService._version_view(cases, version, case)
            _require(view.app_package in packages)
            rows.append(_plan_case(b.id, view, endpoint, by_baseline.get(b.id, [])))
    runtime = EnvironmentService(factory).resolve_runtime(environment, {}, service_name="default")
    qa.verify_base(runtime.base_url_for("default"), rule["base_url"])
    return rows


def _plan_case(baseline_id, view, endpoint, mapped):
    row = dict(baseline_id=baseline_id, case_version_id=view.id, endpoint_id=endpoint.id, path=endpoint.path,
               assertions=readonly_assertions(view, endpoint))
    if mapped:
        approved = scenarios.validate_scenarios(dict(baseline_ids=[baseline_id], scenarios=list(mapped)))
        row.update(scenarios=sorted(approved, key=lambda s: s["id"]),
                   assertion_specs=scenarios.freeze(view.assertions, mapped))
    return row


def _check_scenario_binding(scope, plan):
    if "scenarios_sha256" not in scope:
        _require(not any("scenarios" in row for row in plan))
        return
    _require([item["baseline_id"] for item in plan] == scope["baseline_ids"])
    _require(len({item["case_version_id"] for item in plan}) == len(plan))
    mapped = []
    for item in plan:
        _require(all(_id(item[key]) for key in ("case_version_id", "endpoint_id", "path")))
        _require(item["assertion_specs"] and item["scenarios"]
                 and all(s["baseline_id"] == item["baseline_id"] for s in item["scenarios"]))
        _require([spec["type"] for spec in item["assertion_specs"]] == item["assertions"])
        _require(all(_id(spec["operator"]) and re.fullmatch("[a-f0-9]{64}", spec["expected_sha256"])
                     for spec in item["assertion_specs"]))
        scenarios.assertion_indices(item["assertion_specs"], item["scenarios"])
        mapped.extend(item["scenarios"])
    rows = scenarios.validate_scenarios(dict(baseline_ids=scope["baseline_ids"], scenarios=mapped))
    _require(_sha(sorted(rows, key=lambda row: row["id"])) == scope["scenarios_sha256"])


def scenario_cases_match(receipt, rule, version):
    """A matching aggregate cannot move an assertion from one reviewed version to another."""
    try:
        scope, plan, target = receipt["api_scope"], receipt["api_plan"], receipt["api_target"]
        run_id = receipt["api_execution_id"]
        _require(_id(run_id) and receipt.get("api_queue_confirmed_id", run_id) == run_id
                 and receipt["api_execution_type"] == receipt["api_execution_source"] == _KIND
                 and isinstance(plan, list) and plan)
        _require(rule["planning_version_id"] == version == target["version_id"]
                 and target == _target(**target) and scope == _scope(rule))
        _check_material(scope, target)
        _check_scenario_binding(scope, plan)
        remaining = {item["case_version_id"]: item for item in plan}
        seen = set()
        for case in receipt["api_cases"]:
            original = remaining.pop(case["case_version_id"])
            cid = case["execution_case_id"]
            _require(_id(cid) and cid not in seen and case["endpoint_id"] == original["endpoint_id"]
                     and case["path"] == original["path"] and type(case["assertions_checked"]) is int
                     and case["assertions_checked"] == len(original["assertion_specs"])
                     and not case.get("failed_scenario_ids") and not case.get("failure_category")
                     and not case.get("defect_eligible"))
            seen.add(cid)
            approved = [dict(row, status="PASSED") for row in original["scenarios"]]
            _require(sorted(case["scenarios"], key=lambda s: s["id"]) ==
                     sorted(approved, key=lambda s: s["id"]))
        return not remaining
    except (LookupError, AttributeError, TypeError, ValueError):
        return False


def require_readonly_request(req, path):
    overrides = {"_method", "x-http-method-override", "x-http-method", "x-method-override",
                 "x-original-url", "x-rewrite-url", "host"}
    _require(req["method"] == "GET" and req["path"] == path and req.get("service", "default") == "default"
             and not req.get("run_id_binding") and not req.get("body") and not req.get("path_params")
             and not any(key.lower().strip() in overrides for field in ("headers", "query")
                         for key in (req.get(field) or {})))


_METADATA = frozenset({"code", "success", "msg", "message", "status", "status_code"})


def _business_schema(schema):
    from task_server.api_testing.contracts.case import _schema_has_meaningful_constraint

    if not isinstance(schema, dict) or not _schema_has_meaningful_constraint(schema):
        return False
    properties = schema.get("properties") or {}
    return bool(set(schema.get("required") or []) - _METADATA or set(properties) - _METADATA
                or set(schema) & {"const", "enum", "minItems", "minLength", "maximum", "minimum", "contains"}
                or any(_business_schema(item) for op in ("allOf", "anyOf", "oneOf") for item in schema.get(op, [])))


def readonly_assertions(case, endpoint):
    from task_server.api_testing.services.workflow_policy import classify_endpoint_workflow

    req = case.request
    workflow = classify_endpoint_workflow(endpoint)
    require_readonly_request(req, endpoint.path)
    _require(endpoint.method == "GET" and workflow["baseline_policy"] == "direct" and not workflow["requires_cleanup"]
             and not workflow["requires_setup"] and not case.dependencies
             and not any(case.processing.get(key) for key in ("setup_steps", "cleanup_steps", "pre", "post"))
             and re.fullmatch(r"/[\w./-]+", endpoint.path) and "//" not in endpoint.path and ".." not in endpoint.path
             and not re.search(r"/(delete|remove|create|add|set|update|reset|save|send|dispatch|publish|start|stop|cancel|bind|unbind|logout|redeem)(?:[A-Z]|/|$)", endpoint.path))
    enabled = [a for a in case.assertions if a.enabled]
    # HTTP status and a generic $.code/success check alone do not prove the feature.
    _require(any((a.type == "json_path" and a.path and a.path != "$"
                  and a.path.removeprefix("$.").casefold() not in _METADATA
                  and a.operator not in ("exists", "not_exists"))
                 or (a.type == "schema" and _business_schema(a.expected)) for a in enabled))
    return [a.type for a in enabled]


def _check_record(factory, receipt, actor):
    from task_server.api_testing import access
    from task_server.api_testing.repositories.execution_repository import ExecutionRepository
    with factory() as session:
        record = ExecutionRepository(session).get_by_idempotency(receipt["api_scope"]["project_id"],
                                                                 _key(receipt["api_target"]))
        access.require_resource(session, record, actor)
        _require(record.id == receipt["api_execution_id"] and
                 record.requested_case_ids == [c["case_version_id"] for c in receipt["api_plan"]])


def _blocked(reason, receipt=None, *, status="api_coverage_blocked"):
    blocked = dict(receipt or {}, status=status, reason=reason, api_cases=[], api_evidence_verified=False)
    blocked.pop("api_scenario_coverage", None)
    return blocked


def _evidence(case, detail, plan, base_sha256):
    for key in ("execution_case_id", "case_version_id", "endpoint_id", "path", "method", "status", "execution_role"):
        _require(case[key] == detail[key])
    data = detail["sanitized_result"]
    status = case["status"]
    assertions = data["assertions"]
    category = case.get("failure_category") or ""
    _require(detail.get("evidence_loaded") is True and data["status"] == status
             and category == (data.get("failure_category") or "") == (detail.get("failure_category") or "")
             and status in ("FAILED", "PASSED") and data["request"]["method"] == "GET"
             and isinstance(assertions, list) and assertions and all(type(a["passed"]) is bool for a in assertions)
             and type(data["response"]["status_code"]) is int)
    # The catalog path alone cannot establish which endpoint actually replied.
    # Ignore query values (which can be redacted); never persist the URLs.
    for part in ("request", "response"):
        url = urlsplit(data[part]["url"])
        _require(url.scheme == "https" and url.path.endswith(plan["path"])
                 and _sha(url._replace(path=url.path.removesuffix(plan["path"]), query="", fragment="").geturl())
                 == base_sha256)
    checked = [a["type"] for a in assertions]
    if status == "PASSED":
        _require(not category and not data.get("error_message") and checked == plan["assertions"]
                 and all(a["passed"] for a in assertions) and 200 <= data["response"]["status_code"] < 300
                 and not any(step.get("phase") in ("setup", "cleanup") or step.get("status") in ("FAILED", "BROKEN")
                             for step in data.get("trace", [])))
    else:
        _require(any(not a["passed"] for a in assertions) or category == "cleanup")
    fields = scenarios.results(plan, data) if "scenarios" in plan else {}
    return dict(execution_case_id=case["execution_case_id"], case_version_id=case["case_version_id"],
                endpoint_id=case["endpoint_id"], path=case["path"], name=case.get("case_name") or case["path"],
                status=status, failure_category=category, assertions_checked=len(assertions), **fields)


def _read(factory, receipt, actor, observations=None):
    from task_server.api_testing.services.execution_service import ExecutionService
    _check_record(factory, receipt, actor)
    service = ExecutionService(factory)
    run_id = receipt["api_execution_id"]
    run = service.get(run_id, include_evidence=False)
    scope = receipt["api_scope"]
    _require(run.id == run_id and run.execution_type == run.execution_source == _KIND
             and run.task_type == "requirement_joint" and run.task_id == _binding(receipt)
             and all(getattr(run, key) == scope[key] for key in _CONTEXT)
             and run.cancellation_requested is False)
    if run.state in ("QUEUED", "RUNNING") and run.finished_at is None:
        pending = _blocked("", receipt, status="api_executing")
        if (run.state == "QUEUED" and run.started_at is None
                and receipt.get("api_queue_confirmed_id") != run_id):
            pending["reason"] = "api_queue_retry"
        else:
            pending.pop("api_queue_pending", None)
        return pending
    plan = receipt["api_plan"]
    _check_scenario_binding(scope, plan)
    expected = {c["case_version_id"]: c for c in plan}
    _require(run.state == "DONE" and run.started_at is not None and run.finished_at is not None
             and len(expected) == len(plan) == len(run.case_results) > 0)
    rows, seen = [], set()
    for case in run.case_results:
        original = expected.pop(case["case_version_id"])
        case_id = case["execution_case_id"]
        _require(case["execution_role"] == "requested" and case["method"] == "GET"
                 and _id(case_id) and case_id not in seen and case["path"] == original["path"]
                 and case["endpoint_id"] == original["endpoint_id"])
        seen.add(case_id)
        detail = service.get_case_result(run_id, case_id)
        rows.append(_evidence(case, detail, original, scope["base_sha256"]))
        if observations is not None:
            checked = scenarios.business_observations(original, detail["sanitized_result"])
            observations.update({(case_id, key): value for key, value in checked.items()})
    counts = Counter(c["status"] for c in rows)
    _require(isinstance(run.case_statuses, (tuple, list)) and counts == Counter(run.case_statuses)
             and type(run.summary.get("total")) is int and run.summary["total"] == len(rows)
             and all(type(run.summary.get(key, 0)) is int and run.summary.get(key, 0) == counts[key.upper()]
                     for key in ("passed", "failed", "skipped", "broken", "cancelled")))
    result = dict(receipt, status="api_failed" if counts["FAILED"] else "api_passed",
                  reason="", api_cases=rows, api_evidence_verified=True)
    result.pop("api_scenario_coverage", None)
    if "scenarios_sha256" in scope:
        outcomes = Counter(s["status"] for row in rows for s in row["scenarios"])
        result["api_scenario_coverage"] = dict(total=sum(outcomes.values()), passed=outcomes["PASSED"],
                                               failed=outcomes["FAILED"], unverified=outcomes["UNVERIFIED"])
    return result


def joint_result(receipt, *, project, story, app_id, version_id, builds, job_id=None, policy=None, observations=None):
    """Read original cases under the caller's access. This never submits or enqueues."""
    if not isinstance(receipt, dict) or not _id(receipt.get("api_execution_id")):
        return _blocked("api_receipt_unverified")
    if receipt.get("reason") == "api_evidence_changed":
        return _blocked("api_evidence_changed", receipt)
    try:
        from task_server.api_testing import access
        from task_server.api_testing.db import _session_factory
        from sqlalchemy.exc import SQLAlchemyError
        target = receipt["api_target"]
        _require(target == _target(target["job_id"] if job_id is None else job_id, project, story,
                                   app_id, version_id, builds)
                 and receipt.get("api_queue_confirmed_id", receipt["api_execution_id"]) == receipt["api_execution_id"]
                 and receipt.get("api_execution_type") == receipt.get("api_execution_source") == _KIND)
        _check_material(receipt["api_scope"], target)
        if policy is not None:
            _require(joint_applicability(policy, version_id=version_id) == "required"
                     and "pilot_only" not in policy["joint_api"]
                     and receipt["api_scope"] == _scope(policy["joint_api"]))
        actor = current_actor()["username"]
        _require(_id(actor) and access.get_access_profile(actor) is not None)
        try:
            sidecar = {} if observations is not None else None
            current = _read(_session_factory(), receipt, actor, sidecar)
            if receipt.get("status") in ("api_passed", "api_failed"):
                # Return rows in the original receipt order. Never replace an already
                # settled result with a different case, altered type, or new outcome.
                rows = {case["execution_case_id"]: case for case in current["api_cases"]}
                previous = receipt.get("api_cases")
                same = (receipt.get("api_evidence_verified") is True and current["status"] == receipt["status"]
                        and isinstance(previous, list) and len(previous) == len(rows)
                        and _sha(current.get("api_scenario_coverage")) == _sha(receipt.get("api_scenario_coverage")))
                if same:
                    ordered = [rows.pop(case.get("execution_case_id"), None) if isinstance(case, dict) else None
                               for case in previous]
                    same = not rows and _sha(ordered) == _sha(previous)
                if not same:
                    return _blocked("api_evidence_changed", receipt)
                current["api_cases"] = ordered
                if observations is not None:
                    observations.update(sidecar)
            return current
        except PermissionError:
            return _blocked("api_permission_denied", receipt)
        except (SQLAlchemyError, RuntimeError, OSError):
            return _blocked("api_read_unavailable", receipt, status="api_executing")
    except (LookupError, AttributeError, TypeError, ValueError, PermissionError, ImportError):
        return _blocked("api_receipt_unverified", receipt)


def joint_verified(receipt, **scope):
    if (not isinstance(receipt, dict) or receipt.get("status") != "api_passed"
            or receipt.get("api_evidence_verified") is not True or scenarios.order_pending(receipt)):
        return False
    original = joint_result(receipt, **scope)
    return (original["status"] == "api_passed" and original["api_cases"] == receipt.get("api_cases")
            and original.get("api_scenario_coverage") == receipt.get("api_scenario_coverage"))


def _claim_queue_retry(factory, receipt, actor):
    """Recover a missing broker acknowledgement without creating another execution.

    A process may have stopped after the database commit but before on_created.
    Claim at most once per interval across workers, even after losing a receipt.
    """
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import update
    from task_server.api_testing.models.execution import ApiExecution

    now = datetime.now(timezone.utc)
    with factory.begin() as session:
        claimed = session.execute(update(ApiExecution).where(
            ApiExecution.id == receipt["api_execution_id"],
            ApiExecution.project_id == receipt["api_scope"]["project_id"],
            ApiExecution.created_by == actor,
            ApiExecution.idempotency_key == _key(receipt["api_target"]),
            ApiExecution.execution_type == _KIND,
            ApiExecution.state == "QUEUED",
            ApiExecution.started_at.is_(None), ApiExecution.finished_at.is_(None),
            ApiExecution.cancellation_requested_at.is_(None),
            ApiExecution.updated_at <= now - timedelta(seconds=120),
        ).values(updated_at=now, row_version=ApiExecution.row_version + 1))
        return claimed.rowcount == 1


def _enqueue(receipt):
    from task_server.api_testing.http import _enqueue_execution
    try:
        _enqueue_execution(receipt["api_execution_id"])
    except Exception:
        # A transport error may have occurred after delivery. Retry only after
        # reading QUEUED for this same id. The worker claims it atomically.
        receipt["api_queue_pending"] = True
    else:
        receipt["api_queue_confirmed_id"] = receipt["api_execution_id"]
        receipt.pop("api_queue_pending", None)


def advance_joint(row, cfg, policy, *, version_id, builds, prior=None):
    from .my_test_versions import package_bindings
    if prior is not None and not isinstance(prior, dict):
        return _blocked("api_receipt_unverified")
    stored = prior or {}
    try:
        qa.require_qa_selection(row)
        target = _target(row["id"], cfg["project_key"], row["story"], cfg["app_id"], version_id, builds)
        actor = current_actor()
        _require(actor["kind"] == "user" and actor["user_id"] == row["owner"] and actor["username"] == cfg["username"]
                 and json.loads(row["config_key"]) == [target["project"], target["app_id"]])
        if stored:
            # Older unconfigured receipts have no target. They never reached the API service.
            if "api_target" in stored:
                _require(stored["api_target"] == target)
            else:
                _require(stored.get("status") == "api_scope_unconfigured" and not stored.get("api_execution_id"))
            if not stored.get("api_execution_id"):
                _require(stored.get("status") in ("api_scope_unconfigured", "api_not_applicable")
                         or stored.get("api_not_submitted") is True)
        applicability = joint_applicability(policy, version_id=version_id)
        if applicability == "unknown":
            return _blocked("api_scope_unconfigured", stored or {"api_target": target}, status="api_scope_unconfigured")
        rule = policy["joint_api"]
        _require("pilot_only" not in rule)
        if applicability == "not_applicable":
            _require(not stored.get("api_execution_id"))
            return _blocked(rule["reason"], {"api_target": target}, status="api_not_applicable")
        packages = package_bindings([cfg], target["project"], {target["app_id"]})[target["app_id"]]
        _require(all(packages.get(b["platform"]) == b["package"] for b in target["builds"]))
        scope = _scope(rule)
        _check_material(scope, target)
        if stored.get("api_execution_id"):
            _require(stored["api_scope"] == scope)
            current = joint_result(stored, policy=policy, **target)
            if current.get("reason") != "api_queue_retry":
                return current
        return _submit(target, scope, actor, rule, packages, stored)
    except qa.EnvironmentMismatch:
        return _blocked("test_environment_mismatch", stored, status="api_scope_unconfigured")
    except (LookupError, AttributeError, TypeError, ValueError, PermissionError, ImportError):
        return _blocked("api_scope_unverified", stored)


def _submit(target, scope, actor, rule, packages, stored):
    from task_server.api_testing import access
    from task_server.api_testing.db import _session_factory
    from task_server.api_testing.services.execution_service import ExecutionService
    from sqlalchemy.exc import SQLAlchemyError
    receipt = dict(stored) if stored.get("api_execution_id") else dict(api_target=target, api_not_submitted=True)
    try:
        username = actor["username"]
        access.require_permission(username, "api.execute")
        access.require_permission(username, "api.view")
        _require(access.get_access_profile(username)["user_id"] == actor["user_id"])
        factory = _session_factory()
        plan = _approved_plan(factory, rule, username, {target["app_id"], *packages.values()} - {None, ""})
        _check_scenario_binding(scope, plan)
        if receipt.get("api_execution_id"):
            _require(plan == receipt["api_plan"])
            if _claim_queue_retry(factory, receipt, username):
                _enqueue(receipt)
        else:
            receipt.update(api_scope=scope, api_plan=plan, api_cases=[], api_execution_type=_KIND,
                           api_execution_source=_KIND, api_evidence_verified=False)
            task = dict(id=_binding(receipt), type="requirement_joint", name="需求 " + target["story"] + " 接口回归",
                        source=_KIND, trigger="requirement", notify_feishu=False)

            def enqueue(run_id):
                receipt.pop("api_not_submitted", None)
                receipt["api_execution_id"] = run_id
                _enqueue(receipt)

            request = {key: scope[key] for key in (*_CONTEXT, "baseline_ids")}
            execution = ExecutionService(factory).submit_active_baselines(
                request, username, _key(target), task=task,
                expected_version_ids=[c["case_version_id"] for c in plan], on_created=enqueue)
            receipt.pop("api_not_submitted", None)
            receipt["api_execution_id"] = execution.id
        return joint_result(receipt, **target)
    except PermissionError:
        return _blocked("api_permission_denied", receipt)
    except (SQLAlchemyError, OSError, RuntimeError):
        return _blocked("api_service_unavailable", receipt)
    except qa.EnvironmentMismatch:
        return _blocked("test_environment_mismatch", receipt, status="api_scope_unconfigured")
    except (LookupError, AttributeError, TypeError, ValueError):
        return _blocked("api_scope_unverified", receipt)
