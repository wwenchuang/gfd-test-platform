"""Read scoped design and evidence for the workbench. No dispatch from the defect routes."""
import json
import os
from pathlib import Path
import re
import sqlite3

from . import my_test_versions as versions, requirement_command_jobs as jobs
from . import requirement_api_defects as defects, requirement_api_design as design
from . import requirement_api_joint as joint
from .ui_execution_contract import AccessDenied, require_ui_actor


def _require(condition):
    if not condition:
        raise ValueError("api_defect_scope_changed")


def _load(key):
    return json.loads(Path(os.environ[key]).read_text(encoding="utf-8"))


def _exact_command(owner, identifier):
    with jobs.designs._db() as db:
        row = db.execute("SELECT * FROM requirement_commands WHERE id=? AND owner=?",
                         (identifier, owner)).fetchone()
        if row is None:
            raise jobs.designs.Missing()
        return row, json.loads(row["result"])


def _policy(project, story):
    return _load("MIDSCENE_REQUIREMENT_COMMAND_POLICY").get(project, {}).get(story, {})


def _archive_matches(owner, descriptor, source, receipt, rule):
    """The very first design jobs did not store a revision. This path is display-only."""
    if ("material_revision" in receipt or receipt.get("status") != "completed"
            or receipt.get("full_lifecycle") or receipt.get("joint_required") or receipt.get("builds")
            or rule.get("pilot_only") is not True or rule.get("pilot_design_id") != descriptor["design_id"]
            or rule.get("material_source_id") != source["id"]
            or not source.get("version") or source["version"] != source["requirement_ref"]["revision"]
            or jobs.designs._source_id({k: v for k, v in source.items() if k != "id"}) != source["id"]):
        return False
    with jobs.designs._db() as db:
        completed = db.execute("""SELECT id FROM designs WHERE owner=? AND source=?
            AND status='completed' AND finished IS NOT NULL AND error IS NULL AND result IS NOT NULL""",
            (owner, source["id"])).fetchall()
    return len(completed) == 1 and completed[0]["id"] == descriptor["design_id"]


def _design(receipt, owner, project, app, story, *, archive_rule=None):
    descriptor = receipt["design"]
    source, run = jobs.designs.completed_design(owner, descriptor["source_id"], descriptor["design_id"])
    ref = source["requirement_ref"]
    _require(source["id"] == descriptor["source_id"] and
             ref["source"] == "feishu-project:" + project and ref["app_id"] == app
             and ref["requirement_id"] == story and ref.get("revision"))
    if archive_rule is None or "material_revision" in receipt:
        _require(ref["revision"] == receipt["material_revision"])
    else:
        _require(_archive_matches(owner, descriptor, source, receipt, archive_rule))
    return source, run["result"]


def command_view(owner, username, identifier):
    value = jobs.read(owner, identifier, include_story=True)
    if not value.get("design") and not value.get("qa_report"):
        return value
    profile = jobs.designs.identity.get_access_profile(username) or {}
    if (profile.get("user_id") != owner or profile.get("status", "active") != "active"
            or profile.get("must_change_password") or not (
                profile.get("is_superuser") or "api.view" in (profile.get("permissions") or []))):
        from .requirement_joint import display
        return display(value)
    if value.get("qa_report"):
        _compare_report(value, owner, username, identifier)
    if not value.get("design"):
        return value
    try:
        row, receipt = _exact_command(owner, identifier)
        project, app = json.loads(row["config_key"])
        _require(receipt.get("design") == value["design"])
        try:
            policy = _policy(project, row["story"])
            rule = policy.get("joint_api") or {}
            version = versions._command_version(receipt)
            if (not version or version != rule.get("planning_version_id")
                    or policy.get("planning_version_id", version) != version):
                rule = {}
        except (KeyError, AttributeError, OSError, ValueError):
            rule = {}
        pilot = rule.get("pilot_only") is True
        if pilot:
            _require(row["intent"] == "design_cases" and rule.get("pilot_design_id") == receipt["design"]["design_id"]
                     and joint.joint_applicability(policy, version_id=version) == "required")
        source, result = _design(receipt, owner, project, app, row["story"], archive_rule=rule if pilot else None)
        view = design.review(source, result, rule)
        if pilot:
            view["pilot_only"] = True
            view["gaps"].insert(0, "试点仅展示已核对的接口范围。未覆盖的业务规则仍需补测，本次关联不能用于签收。")
        if view["items"] or (view["gaps"] and rule):
            value["api_design"] = view
    except (jobs.designs.Missing, LookupError, OSError, ValueError, TypeError, AttributeError, sqlite3.Error):
        value["api_design"] = dict(items=[], gaps=["原需求材料或版本暂时无法核对，接口场景待确认。"])
    return value


def _compare_report(value, owner, username, identifier):
    """Read through the original command, current access policy and archived batches."""
    from . import requirement_scenario_matrix as matrix, ui_execution_service as execution
    from .operation_attribution import current_actor
    from .requirement_joint import public_result

    report = value["qa_report"]
    saved = public_result(report.get("joint_api") or {}, details=True)
    report["scenario_matrix"] = matrix.unavailable(report)
    if not saved.get("api_execution_id"):
        return
    # Do not reuse a saved detail view after project/environment access is revoked.
    report["joint_api"] = public_result(saved)
    try:
        actor = current_actor()
        _require(actor.get("user_id") == owner and actor.get("username") == username)
        original, _ = _exact_command(owner, identifier)
        row, receipt = _exact_command(owner, saved["api_job_id"])
        project, app = json.loads(row["config_key"])
        story, version = report["requirement_id"], report["planning_version_id"]
        _require(row["config_key"] == original["config_key"] and row["story"] == original["story"] == story
                 and receipt.get("joint_required") is True and versions._command_version(receipt) == version
                 and (row["intent"] == "run_tests" or
                      row["intent"] == "design_cases" and receipt.get("full_lifecycle") is True))
        run = receipt["lifecycle_execution"] if row["intent"] == "design_cases" else receipt
        _require(run["planning_version_ids"] == [version] and not versions.is_api_debug(run)
                 and run["joint_api"]["api_execution_id"] == saved["api_execution_id"])
        policy = _policy(project, story)
        _require(policy.get("planning_version_id", version) == version)
        observations = {}
        current = joint.joint_result(run["joint_api"], project=project, story=story, app_id=app,
                                     version_id=version, job_id=row["id"], builds=run["builds"],
                                     policy=policy, observations=observations)
        _require(current.get("api_evidence_verified") is True and current.get("status") in ("api_passed", "api_failed")
                 and joint._sha(public_result(current, details=True)) == joint._sha(saved))
        report["joint_api"] = saved
        source, draft = _design(run, owner, project, app, story)
        _require(not design.review(source, draft, policy["joint_api"])["reason"]
                 and all(b["source_id"] == source["id"] for b in run["builds"]))
        report["scenario_matrix"] = matrix.compare(
            report, run, draft, owner, app, lambda key: execution.get_ui_batch(actor, key), observations)
    except (jobs.designs.Missing, LookupError, OSError, ValueError, TypeError, AttributeError, sqlite3.Error):
        pass  # A missing or inaccessible association must never replace the report.


def _latest(row, receipt, version):
    # A newer joint command in the same requirement/version invalidates a stale
    # confirmation. Reject same-second ties rather than guessing which is newest.
    stamp = receipt["updated_at"]
    _require(type(stamp) is int and stamp > 0)
    with jobs.designs._db() as db:
        rows = db.execute("""SELECT id, result, intent FROM requirement_commands
            WHERE owner=? AND config_key=? AND story=? AND intent IN ('run_tests','regress_build','design_cases')""",
                          (row["owner"], row["config_key"], row["story"]))
        for other in rows:
            value = json.loads(other["result"])
            if other["id"] == row["id"]:
                _require(value == receipt)
            elif value.get("joint_required") and (other["intent"] != "design_cases" or value.get("full_lifecycle")):
                if versions._command_version(value) in (version, None, False):
                    _require(type(value.get("updated_at")) is int and value["updated_at"] < stamp)


def _verified(actor, identifier, execution_id):
    owner = actor["user_id"]
    row, receipt = _exact_command(owner, identifier)
    project, app = json.loads(row["config_key"])
    for permission in ("api.view", "platform.notify"):
        require_ui_actor(actor, permission=permission, app_id=app)
    _require(receipt.get("joint_required") is True and
             (row["intent"] in {"run_tests", "regress_build"} or
              (row["intent"] == "design_cases" and receipt.get("full_lifecycle") is True)))
    run = receipt["lifecycle_execution"] if row["intent"] == "design_cases" else receipt
    version = versions._command_version(receipt)
    _require(isinstance(version, str) and version and run.get("planning_version_ids") == [version])
    prior = run["joint_api"]
    _require(prior.get("api_execution_id") == execution_id and prior.get("status") == "api_failed"
             and prior.get("api_evidence_verified") is True
             and prior.get("api_execution_type") == prior.get("api_execution_source") == "baseline_regression")
    source, result = _design(run, owner, project, app, row["story"])
    configs = _load("MIDSCENE_FEISHU_REQUIREMENT_CONFIG")
    matches = [c for c in (configs if isinstance(configs, list) else [configs])
               if (c.get("user_id"), c.get("username"), c.get("project_key"), c.get("app_id"))
               == (owner, actor["username"], project, app)]
    _require(bool(matches))
    for cfg in matches:
        jobs._config(cfg)
    policy = _policy(project, row["story"])
    _require(policy.get("planning_version_id", version) == version and
             joint.joint_applicability(policy, version_id=version) == "required"
             and not design.review(source, result, policy["joint_api"])["reason"]
             and all(b["source_id"] == source["id"] for b in run["builds"]))
    current = joint.joint_result(prior, project=project, story=row["story"], app_id=app,
                                 version_id=version, job_id=identifier, builds=run["builds"], policy=policy)
    _require(current.get("status") == "api_failed" and current.get("api_evidence_verified") is True
             and current.get("api_execution_id") == execution_id and current["api_cases"] == prior["api_cases"]
             and current["api_scenario_coverage"] == prior["api_scenario_coverage"])
    _latest(row, receipt, version)
    return current


def ticket(actor, body, *, submit, recheck=False):
    """Only identifiers and the server preview digest are accepted from clients."""
    keys = {"id", "api_execution_id", "execution_case_id"}
    if submit or recheck:
        keys.add("fingerprint")
    if not isinstance(body, dict) or set(body) != keys or not all(
            isinstance(body[k], str) and re.fullmatch(
                r"[a-f0-9]{64}" if k in {"id", "fingerprint"} else r"[A-Za-z0-9_-]{1,128}", body[k]) for k in keys):
        raise ValueError("提单参数无效，请重新预览。")
    try:
        result = _verified(actor, body["id"], body["api_execution_id"])
        if recheck:
            return defects.recheck(actor, result, body["execution_case_id"], body["fingerprint"])
        if submit:
            return defects.submit(actor, result, body["execution_case_id"], body["fingerprint"])
        return defects.preview(actor, result, body["execution_case_id"])
    except (jobs.designs.Missing, AccessDenied):
        raise
    except (AttributeError, LookupError, ValueError, TypeError):
        raise ValueError("需求、执行证据或缺陷内容已变化，请刷新原任务后重新预览。") from None
    except (OSError, RuntimeError, sqlite3.Error):
        return dict(status="unavailable")
