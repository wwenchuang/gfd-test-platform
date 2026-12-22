"""Coordinate the requirement worker and its QA API execution. No task submission on reads."""
from . import requirement_api_command as api


def public_result(result, *, details=False):
    """Never expose the frozen dispatch plan, target or internal policy."""
    if not isinstance(result, dict):
        return {}
    fields = ["status", "api_evidence_verified", "reason"]
    if details:
        fields.extend(["api_execution_id", "api_cases", "api_scenario_coverage", "api_job_id"])
    visible = {key: result[key] for key in fields if key in result}
    if details and isinstance(result.get("api_target"), dict) and result["api_target"].get("job_id"):
        visible["api_job_id"] = result["api_target"]["job_id"]
    return visible


def display(receipt, *, details=False):
    if not isinstance(receipt, dict):
        return receipt
    value = dict(receipt)
    if not details:
        value.pop("api_design", None)
    value.pop("_joint_reservation", None)
    if "joint_api" in value:
        value["joint_api"] = public_result(value["joint_api"], details=details)
    for key in ("lifecycle_execution", "qa_report"):
        if isinstance(value.get(key), dict) and "joint_api" in value[key]:
            value[key] = display(value[key], details=details)
    return value


def _pilot(policy):
    rule = policy.get("joint_api") if isinstance(policy, dict) else None
    return isinstance(rule, dict) and ("pilot_only" in rule or "pilot_design_id" in rule)


def preview_scope(policy, version):
    """Read old receipts as recorded, but don't advertise old scopes as ready for a new run."""
    if _pilot(policy):
        return "unknown"
    state = api.joint_applicability(policy, version_id=version)
    if state == "required":
        rule = policy["joint_api"]
        if not rule.get("scenarios") or not rule.get("material_source_id"):
            return "unknown"
    return state


def _scenarios_passed(result, rule, version):
    rows = rule.get("scenarios")
    if not isinstance(rows, list) or not rows:
        return False
    expected = dict(total=len(rows), passed=len(rows), failed=0, unverified=0)
    coverage = result.get("api_scenario_coverage")
    cases = result.get("api_cases")
    if (coverage != expected or any(type(n) is not int for n in coverage.values())
            or not isinstance(cases, list)):
        return False
    observed = []
    for case in cases:
        if (not isinstance(case, dict) or case.get("status") != "PASSED"
                or not isinstance(case.get("scenarios"), list) or not case["scenarios"]):
            return False
        observed.extend(case["scenarios"])
    if not all(isinstance(s, dict) and isinstance(s.get("id"), str) and s["id"] for s in rows + observed):
        return False
    # Keep the compact single-case coverage check for design previews. An
    # execution receipt always needs the plan and its per-version bindings.
    if (len(cases) == 1 and set(cases[0]) == {"status", "scenarios"} and
            set(result) == {"status", "api_evidence_verified", "api_cases", "api_scenario_coverage"}):
        from .requirement_api_scenarios import validate_scenarios
        try:
            planned = validate_scenarios(rule)
        except (ValueError, TypeError, KeyError):
            return False
        return (rule.get("planning_version_id") == version and len(rule["baseline_ids"]) == 1
                and len(observed) == len(planned)
                and {s["id"]: s for s in observed} == {s["id"]: dict(s, status="PASSED") for s in planned})
    from .requirement_api_joint import scenario_cases_match
    return scenario_cases_match(result, rule, version)


def gate(result, policy, version):
    if _pilot(policy):
        return "joint_api_blocked"
    status = result.get("status")
    if status == "api_executing":
        return "joint_api_pending"
    if status == "api_not_applicable" and not result.get("api_execution_id") and (
            api.joint_applicability(policy, version_id=version) == "not_applicable"
            and result.get("reason") == policy["joint_api"]["reason"]):
        return None
    if result.get("api_evidence_verified") is True:
        if status == "api_passed":
            rule = policy.get("joint_api") or {}
            scope = result.get("api_scope")
            mapped = ("scenarios" in rule or "api_scenario_coverage" in result
                      or isinstance(scope, dict) and "scenarios_sha256" in scope)
            if mapped and not _scenarios_passed(result, rule, version):
                return "joint_api_blocked"
            return None
        if status == "api_failed":
            return "joint_api_failed"
    return "joint_api_blocked"


def evaluate(report, receipt, cfg, policy, story, version, job_id):
    """Bind acceptance to the original job. A policy change cannot clear a failed run."""
    prior = receipt.get("joint_api") or {}
    applicability = api.joint_applicability(policy, version_id=version)
    if prior.get("api_execution_id") and job_id:
        result = api.joint_result(prior, project=cfg["project_key"], app_id=cfg["app_id"], story=story,
                                  version_id=version, builds=receipt.get("builds"), job_id=job_id, policy=policy)
        if (result.get("status") == "api_passed" and
                (prior.get("status") != "api_passed" or prior.get("api_evidence_verified") is not True
                 or result.get("api_cases") != prior.get("api_cases")
                 or result.get("api_scenario_coverage") != prior.get("api_scenario_coverage"))):
            result = dict(result, status="api_coverage_blocked", reason="api_evidence_changed",
                          api_evidence_verified=False)
    elif applicability == "not_applicable" and not prior.get("api_execution_id") and (
            not prior or prior.get("status") == "api_not_applicable"):
        result = dict(status="api_not_applicable", reason=policy["joint_api"]["reason"])
    else:
        result = dict(status="api_scope_unconfigured" if applicability == "unknown" else "api_coverage_blocked",
                      reason="api_scope_unconfigured" if applicability == "unknown" else "api_receipt_unverified")
    return dict(report, joint_api=public_result(result, details=True),
                accepted=bool(report["accepted"] and gate(result, policy, version) is None))


def dispatch(row, cfg, policy, version, builds, prior, source, draft):
    """Only start reviewed mappings. Keep pending executions pinned to the original receipt."""
    if _pilot(policy):
        return dict(status="api_coverage_blocked", api_evidence_verified=False,
                    reason="api_scenarios_mismatch", api_cases=[], api_not_submitted=True)
    from .requirement_api_design import review
    if "joint_api" in policy and not (prior or {}).get("api_execution_id"):
        problem = review(source, draft, policy["joint_api"])["reason"]
        if problem:
            return dict(status="api_coverage_blocked", api_evidence_verified=False, reason=problem,
                        api_cases=[], api_not_submitted=True)
    if (prior or {}).get("api_not_submitted") and "api_target" not in prior:
        prior = None
    return api.advance_joint(row, cfg, policy, version_id=version, builds=builds, prior=prior)
