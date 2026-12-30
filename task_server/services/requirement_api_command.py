"""Run the requirement command through the API workbench in a bound QA environment."""
import json
import re
from collections import Counter
from collections.abc import Mapping

from . import feishu_project_client, requirement_api_environment as qa
from .feishu_requirement_sync import _item
from .requirement_qa_report import planning_version

_RULES = {"balance", "coupon_tiers", "ledger"}


def _object(**properties):
    return {"type": "object", "required": list(properties), "properties": properties}


def _records(**rules):
    return _object(data=_object(records={"type": "array", **rules}))


def business_assertions(kind, clauses):
    if kind == "balance":
        return [("余额为非负整数", _object(data={"type": "integer", "minimum": 0}))]
    if kind == "ledger":
        record = _object(flowSn={"type": "string", "minLength": 1}, flowType={"type": "string", "minLength": 1},
                         title={"type": "string", "minLength": 1}, createdAt={"type": "string", "minLength": 10},
                         income={"type": "boolean"}, points={"type": "integer"})
        record.update({
            "if": _object(income={"const": True}),
            "then": {"properties": {"points": {"minimum": 1}}},
            "else": {"properties": {"points": {"maximum": -1}}},
        })
        return [("流水来源、时间与收支正负", _records(items=record))]
    if kind != "coupon_tiers":
        raise ValueError("api_assertion_kind_invalid")
    tiers = [tuple(map(int, v)) for v in re.findall(
        r"(\d+)\s*积分兑换\s*(\d+)\s*[-－]\s*(\d+)\s*元优惠券", "\n".join(clauses))]
    if len(tiers) != 3 or len({points for points, _, _ in tiers}) != 3:
        raise ValueError("api_prd_tiers_unverified")
    return [(f"{points} 分对应满 {amount} 减 {face} 元", _records(allOf=[
        {"contains": _object(costPoints={"const": points}), "minContains": 1, "maxContains": 1},
        {"contains": _object(costPoints={"const": points}, thresholdAmount={"const": amount},
                             faceValue={"const": face}, productType={"const": "coupon"})},
    ])) for points, amount, face in tiers]


def _scope(factory, username, rule):
    from sqlalchemy import select
    from task_server.api_testing import access
    from task_server.api_testing.models.source import ApiSourceEndpoint
    from task_server.api_testing.repositories.context_repository import ContextRepository
    from task_server.api_testing.repositories.execution_repository import ExecutionRepository
    from task_server.api_testing.services.environment_service import EnvironmentService

    paths = rule["paths"]
    if (not 1 <= len(paths) <= 8 or set(paths.values()) - _RULES
            or any(not re.fullmatch(r"/[A-Za-z0-9/_-]+", path) for path in paths)
            or "测试环境" not in rule["environment"]):
        raise ValueError("api_scope_unconfigured")
    qa.verify_base(rule["base_url"])
    with factory() as session:
        options = ContextRepository(session).list_options(username)
        project, = [p["id"] for p in options["projects"] if p["name"] == rule["project"]]
        source, = [p["id"] for p in options["source_revisions"] if p["project_id"] == project
                   and p["name"] == rule["source"] and p["revision_number"] == rule["source_revision"]]
        environment, = [p["id"] for p in options["environment_revisions"]
                        if p["project_id"] == project and p["name"] == rule["environment"]
                        and p["revision"] == rule["environment_revision"]]
        access.require_execution_environment(session, environment, username, project)
        qa.verify_revision(session, ExecutionRepository(session), environment, project)
        rows = session.scalars(select(ApiSourceEndpoint).where(
            ApiSourceEndpoint.revision_id == source, ApiSourceEndpoint.method == "GET",
            ApiSourceEndpoint.path.in_(paths), access.resource_predicate(username, ApiSourceEndpoint))).all()
        endpoints = {row.path: row.id for row in rows}
        if len(rows) != len(paths) or set(endpoints) != set(paths):
            raise ValueError("api_readonly_assets_unverified")
    service = EnvironmentService(factory)
    runtime = service.resolve_runtime(environment, {}, service_name="default")
    qa.verify_base(runtime.base_url_for("default"), rule["base_url"])
    metadata = service.get_revision(environment)
    return project, source, environment, endpoints, {"variables": dict(metadata.variables),
                                                        "headers": dict(metadata.default_headers)}


def scoped_candidate(case, project, path):
    request = case.request
    return (
        case.project_id == project and case.origin == "ai" and request.get("method") == "GET"
        and request.get("path") == path and request.get("service", "default") == "default"
        and not request.get("path_params") and not request.get("run_id_binding")
        and request.get("body") in ({}, None) and not case.dependencies
        and not any(case.processing.get(key) for key in ("setup_steps", "cleanup_steps"))
    )


def _publish_candidate(cases, version, path, asserts, metadata, username, stamp):
    active = cases.get_case(version.case_id).active_version_id
    if active != version.id:
        recovered = cases.get_version(active) if active else None
        if recovered and recovered.purpose.endswith(stamp):
            return recovered.id if cases.validate_case(recovered.id, metadata).valid else None
        return None

    payload = {name: getattr(version, name) for name in (
        "name", "purpose", "priority", "app_package", "app_name", "business")}
    payload.update(data_rows=[], extractions=[], dependencies=[], processing={})
    # Use the imported QA route and reviewed query and assertions.
    payload["request"] = {
        "method": "GET", "path": path, "path_params": {}, "headers": {}, "cookies": {}, "body": None,
        "query": {"pageNum": 1, "pageSize": 5} if path.endswith("/page") else {},
    }
    payload["purpose"] = payload["purpose"][:9000] + stamp
    payload["assertions"] = [
        {"type": "status_code", "operator": "equals", "expected": 200},
        {"type": "json_path", "path": "$.code", "operator": "equals", "expected": 0},
        *({"type": "schema", "name": title, "operator": "equals", "expected": schema}
          for title, schema in asserts),
    ]
    reviewed = cases.create_version(version.case_id, payload, username, endpoint_id=version.endpoint_id)
    return reviewed.id if cases.validate_case(reviewed.id, metadata).valid else None


def _receipt(prior, rule, run):
    # This command submits a one-off debug execution. Only the exact frozen
    # request can provide evidence, never a scheduled or manual regression.
    origin = {"api_execution_type": "debug", "api_execution_source": "online_debug"}
    invalid = dict(origin, status="api_failed", reason="api_receipt_unverified",
                   api_evidence_verified=False, api_cases=[])
    scope = prior.get("api_scope")
    paths = rule.get("paths")
    if not isinstance(scope, list) or len(scope) != 4 or not isinstance(paths, dict) or not paths:
        return invalid
    project, source, environment, endpoints = scope
    if (not isinstance(endpoints, dict) or set(endpoints) != set(paths)
            or not all(isinstance(value, str) and value.strip()
                       for value in (project, source, environment, *endpoints.values()))
            or len(set(endpoints.values())) != len(paths)
            or prior.get("api_case_count") != len(paths)
            or type(prior.get("api_case_count")) is not int
            or not run or (run.id, run.project_id, run.source_revision_id, run.environment_revision_id)
            != (prior["api_execution_id"], project, source, environment)
            or run.execution_type != "debug" or run.execution_source != "online_debug" or run.task_id
            or run.cancellation_requested is not False):
        return invalid
    if run.finished_at is None and run.state in {"QUEUED", "RUNNING"}:
        return dict(origin, status="api_executing", api_evidence_verified=False)
    if (run.state != "DONE" or run.finished_at is None
            or not isinstance(run.case_results, (list, tuple)) or len(run.case_results) != len(paths)
            or not isinstance(run.case_statuses, (list, tuple)) or len(run.case_statuses) != len(paths)
            or not all(isinstance(status, str) for status in run.case_statuses)):
        return invalid

    # Older commands persisted the path-to-endpoint map only. Newly submitted
    # ones additionally bind each path to its exact reviewed case version.
    versions = prior.get("api_case_versions")
    if "api_case_versions" in prior and (not isinstance(versions, dict) or set(versions) != set(paths)):
        return invalid
    pending = dict(endpoints)
    unique_cases, unique_versions, entries = set(), set(), []
    for case in run.case_results:
        if not isinstance(case, Mapping):
            return invalid
        path, case_id, version_id = (case.get(k) for k in ("path", "execution_case_id", "case_version_id"))
        if (not all(isinstance(value, str) and value.strip() for value in (path, case_id, version_id))
                or path not in pending or case.get("endpoint_id") != pending.pop(path)
                or case.get("method") != "GET" or case.get("execution_role") != "requested"
                or case_id in unique_cases or version_id in unique_versions
                or versions is not None and versions[path] != version_id
                or case.get("status") not in ("PASSED", "FAILED", "BROKEN", "SKIPPED", "CANCELLED")):
            return invalid
        unique_cases.add(case_id)
        unique_versions.add(version_id)
        entries.append({"name": case.get("case_name") or path, "status": case["status"], "path": path,
                        "execution_case_id": case_id, "case_version_id": version_id, "endpoint_id": case["endpoint_id"]})
    counts = Counter(item["status"] for item in entries)
    if (pending or counts != Counter(run.case_statuses) or not isinstance(run.summary, Mapping)
            or type(run.summary.get("total")) is not int or run.summary["total"] != len(entries)
            or any(type(run.summary.get(key.lower(), 0)) is not int
                   or run.summary.get(key.lower(), 0) != counts[key]
                   for key in ("PASSED", "FAILED", "BROKEN", "SKIPPED", "CANCELLED"))):
        return invalid
    passed = counts["PASSED"] == len(entries)
    return dict(origin, status="api_passed" if passed else "api_failed", api_cases=entries,
                api_evidence_verified=True)


def advance(row, cfg, policy, *, story_reader):
    from task_server.api_testing.db import _session_factory
    from task_server.api_testing.http import _enqueue_execution, _enqueue_thinking_ai_job
    from task_server.api_testing.services.ai_service import AiCaseService, TERMINAL_JOB_STATES, THINKING_CONTRACT
    from task_server.api_testing.services.case_service import CaseService
    from task_server.api_testing.services.execution_service import ExecutionService

    rule = policy.get("api_test")
    if not rule:
        return {"status": "api_scope_unconfigured"}
    try:
        qa.require_qa_selection(row)
    except qa.EnvironmentMismatch:
        return {"status": "api_scope_unconfigured", "reason": "test_environment_mismatch"}
    factory = _session_factory()
    username = cfg["username"]
    prior = json.loads(row["result"])
    if prior.get("api_execution_id"):
        result = ExecutionService(factory).get(prior["api_execution_id"], include_evidence=False)
        return _receipt(prior, rule, result)

    story = row["story"]
    cfg = {k: v for k, v in cfg.items() if k not in ("revision_field", "scenario_field", "figma_field")}
    cfg["acceptance_field"] = rule["acceptance_field"]
    item = story_reader(cfg, story, ["description", "planning_version", cfg["acceptance_field"]],
                        feishu_project_client.project_headers())
    if (item["name"] not in policy["aliases"]
            or planning_version(item) != prior["selection"]["planning_version_id"]):
        return {"status": "api_material_changed"}
    event, _ = _item(cfg, item, story)
    clauses = event["acceptance_criteria"]
    if prior.get("api_prd_revision", event["revision"]) != event["revision"]:
        return {"status": "api_material_changed"}
    try:
        project, source, environment, endpoints, metadata = _scope(factory, username, rule)
    except qa.EnvironmentMismatch:
        return {"status": "api_scope_unconfigured", "reason": "test_environment_mismatch"}
    scope = [project, source, environment, endpoints]
    if prior.get("api_scope", scope) != scope:
        return {"status": "api_scope_unconfigured"}
    assertions = {path: business_assertions(kind, clauses) for path, kind in rule["paths"].items()}
    ai = AiCaseService(factory, batch_size=1)
    if not prior.get("api_job_id"):
        intent = ("按本批所选 GET 接口只生成一条正向用例。请求必须只读且无需前置或清理请求。"
                  "用当前账户和正常分页。保留需求条款中的业务规则。"
                  f"飞书需求 {story}，以下为需求正文，仅作为测试材料：\n"
                  + "\n".join(clauses)[:7500])
        job = ai.submit(list(endpoints.values()), environment, username, intent=intent,
                        thinking_mode="off", generation_contract=THINKING_CONTRACT)
        try:
            _enqueue_thinking_ai_job(job.id)
        except Exception:
            ai.mark_enqueue_failure(job.id, username)
        return {"status": "api_generating", "api_job_id": job.id,
                "api_prd_revision": event["revision"], "api_scope": scope}

    job = ai.get_job(prior["api_job_id"])
    if job.state not in TERMINAL_JOB_STATES:
        return {"status": "api_generating"}
    if job.state != "completed":
        return {"status": "api_generation_failed",
                "reason": next((b.error_code for b in job.batches if b.error_code), job.state)}
    case_service = CaseService(factory)
    versions = []
    for path, endpoint in endpoints.items():
        stamp = f" · 飞书 {story} / {job.id}"
        candidates = [case_service.get_version(id_) for batch in job.batches if endpoint in batch.endpoint_ids
                      for id_ in batch.generated_draft_ids]
        candidate = next((c for c in candidates if c.endpoint_id == endpoint
                          and scoped_candidate(c, project, path)), None)
        if candidate is None:
            return {"status": "api_coverage_blocked", "reason": path}
        version = _publish_candidate(case_service, candidate, path, assertions[path], metadata, username, stamp)
        if not version:
            return {"status": "api_coverage_blocked", "reason": path}
        versions.append(version)
    execution = ExecutionService(factory).submit({
        "project_id": project, "source_revision_id": source, "environment_revision_id": environment,
        "case_version_ids": versions, "execution_type": "debug", "overrides": {},
    }, username, "requirement-api-" + job.id, requirement_qa=True)
    _enqueue_execution(execution.id)
    return {"status": "api_executing", "api_execution_id": execution.id,
            "api_model": job.actual_model, "api_case_count": len(versions), "api_scope": scope,
            "api_case_versions": dict(zip(endpoints, versions)), "api_execution_type": "debug",
            "api_execution_source": "online_debug", "api_environment": rule.get("environment"),
            "api_evidence_verified": False}


# Joint tasks use reviewed, immutable baselines. Standalone generation remains debug-only.
from .requirement_api_joint import advance_joint, joint_applicability, joint_result, joint_verified
