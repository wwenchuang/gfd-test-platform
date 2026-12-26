"""Confirm a Feishu Project defect from a freshly verified joint API execution."""
from contextlib import closing
import hmac
import json
import os
import re
import sqlite3
from urllib.parse import urlencode, urlsplit

from . import feishu_project_defects as delivery, requirement_api_joint as joint
from .feishu_requirement_sync import _value
from .requirement_api_scenarios import assertion_indices, safe_comparison, validate_scenarios, requires_same_order
from .requirement_defect_retest import read_issue
from .ui_execution_contract import require_ui_actor


def _evidence(result, case_id):
    """Use only the selected result and its frozen, reviewed scenario definitions."""
    if (result["status"] != "api_failed" or result["api_evidence_verified"] is not True
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", result["api_execution_id"])
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", case_id)):
        raise ValueError()
    context = joint._target(**result["api_target"])
    if (not re.fullmatch(r"[1-9][0-9]{0,18}", context["story"]) or int(context["story"]) >= 2**63
            or any(not re.fullmatch(r"[A-Za-z0-9_.+-]{1,128}", value)
                   for build in context["builds"]
                   for value in (build["build_id"], build["version_name"], build["version_code"]))):
        raise ValueError()
    case, = [c for c in result["api_cases"] if c["execution_case_id"] == case_id]
    plan, = [p for p in result["api_plan"] if p["case_version_id"] == case["case_version_id"]]
    if (case["status"] != "FAILED" or case["failure_category"] != "product_assertion"
            or case["defect_eligible"] is not True or case["endpoint_id"] != plan["endpoint_id"]
            or case["path"] != plan["path"] or not re.fullmatch(r"/[\w./-]+", case["path"])):
        raise ValueError()
    approved = validate_scenarios({"baseline_ids": [plan["baseline_id"]], "scenarios": plan["scenarios"]})
    failed = []
    for scenario, outcome in zip(approved, case["scenarios"], strict=True):
        if any(outcome[k] != v for k, v in scenario.items()) or outcome["status"] not in ("PASSED", "FAILED"):
            raise ValueError()
        if outcome["status"] == "FAILED":
            if requires_same_order(scenario):
                # Historical eligibility only verified the API assertion, not the UI order.
                raise ValueError()
            failed.append(outcome)
    if not failed or sorted(case["failed_scenario_ids"]) != sorted(s["id"] for s in failed):
        raise ValueError()
    return context, case, failed


def _report_url(run, case_id):
    base = (os.getenv("TASK_PUBLIC_BASE_URL") or os.getenv("MIDSCENE_PUBLIC_BASE_URL")
            or os.getenv("PUBLIC_BASE_URL") or "").strip().rstrip("/")
    url = urlsplit(base)
    if (url.scheme not in {"https", "http"} or not url.hostname or url.username is not None
            or url.query or url.fragment or "\\" in base or url.port == 0):
        raise ValueError("report_link_unconfigured")
    return base + "/api-test/#/runs?" + urlencode({"executionId": run, "executionCaseId": case_id})


def _comparison(scenario):
    operator = {"equals": "应等于", "not_equals": "应不等于", "greater_than": "应大于",
                "less_than": "应小于"}.get(scenario.get("assertion_operator"))
    actual, expected = scenario.get("assertion_actual"), scenario.get("assertion_expected")
    # Never render a raw value, object, response, or a free-form failure message.
    if operator and safe_comparison(scenario["assertion_path"], actual, expected):
        return f"{operator} {json.dumps(expected)}，实际为 {json.dumps(actual)}"
    return "断言未通过，详情见有权限访问的执行报告"


def _origin(result, target, case, failed, config, owner):
    """Project identifiers and hashes only. A client build is not a server fix."""
    scope = result.get("api_scope") or {}
    if not scope.get("material_source_id") or not scope.get("scenarios_sha256"):
        return None  # Historical receipts cannot prove the exact source and failure.
    if (result.get("api_execution_type") != "baseline_regression"
            or result.get("api_execution_source") != "baseline_regression"
            or not re.fullmatch("[0-9a-f]{64}", scope["material_source_id"])):
        raise ValueError("defect_evidence_required")
    joint._check_material(scope, target)
    joint._check_scenario_binding(scope, result["api_plan"])
    plan, = [p for p in result["api_plan"] if p["case_version_id"] == case["case_version_id"]]
    fields = dict(project=target["project"], app_id=target["app_id"], job_id=target["job_id"],
                  story=target["story"], version_id=target["version_id"], kind=config["work_item_type_key"],
                  api_project_id=scope["project_id"], source_revision_id=scope["source_revision_id"],
                  environment_revision_id=scope["environment_revision_id"], material_source_id=scope["material_source_id"],
                  execution_id=result["api_execution_id"], execution_case_id=case["execution_case_id"],
                  baseline_id=plan["baseline_id"], case_version_id=case["case_version_id"], endpoint_id=case["endpoint_id"])
    if not all(re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", value) for value in fields.values()):
        raise ValueError("defect_evidence_required")
    checks = []
    positions = assertion_indices(plan["assertion_specs"], plan["scenarios"])
    for item in failed:
        index = positions[item["assertion_path"]]
        spec = plan["assertion_specs"][index]
        if spec["operator"] != item.get("assertion_operator") or not re.fullmatch("[a-z_]{1,32}", spec["operator"]):
            raise ValueError("defect_evidence_required")
        checks.append(dict(scenario_id=item["id"], assertion_index=index, operator=spec["operator"],
                           assertion_sha256=joint._sha(spec)))
    return dict(fields, schema=1, owner_sha256=joint._sha(owner), plan_sha256=joint._binding(result),
                failed_assertions=checks)


def _prepare(actor, result, execution_case_id):
    try:
        target, case, failed = _evidence(result, execution_case_id)
    except (ValueError, TypeError, AttributeError, KeyError):
        raise ValueError("defect_evidence_required") from None
    for permission in ("api.view", "platform.notify"):
        profile = require_ui_actor(actor, permission=permission, app_id=target["app_id"])
    run = result["api_execution_id"]
    try:
        config = delivery._config(target["app_id"])
        url = _report_url(run, execution_case_id)
    except ValueError:
        return None
    if config and config["project_key"] != target["project"]:
        raise ValueError("defect_evidence_required")
    if not config or not config.get("requirement_link_field"):
        return None
    # An approval can expire, but its delivery identity must survive changes of
    # wording, user and routing configuration. Never include the preview hash here.
    key = joint._sha(["joint-api-defect", run, execution_case_id])
    title = f"【接口】{failed[0]['title'][:80]} · 业务断言失败 [QA-{key[:20]}]"
    lines = [f"需求 {target['story']}，QA 接口联测", f"GET {case['path']}"]
    for build in target["builds"]:
        lines.append(f"{build['platform']} {build['version_name']} ({build['version_code']})，构建 {build['build_id']}")
    for row in failed:
        lines.extend((f"场景 {row['id']} · {row['title']}（依据 {row['source_ref']}）",
                      f"前置 {row['precondition']}", "步骤 " + " → ".join(row["steps"]),
                      f"预期 {row['expected']}", f"实际 {row['assertion_path']} {_comparison(row)}"))
    lines.append("执行报告 " + url)
    text = "\n".join(lines)
    routing = {k: v for k, v in config.items() if k != "rules"}
    # Changing assignment or a required field after a rejected creation needs
    # a fresh confirmation, but can recover the same failed delivery.
    destination = {k: config[k] for k in ("project_key", "work_item_type_key", "requirement_link_field", "evidence_field")}
    binding = joint._sha([target, destination, run, execution_case_id, case["case_version_id"],
                          case["endpoint_id"], failed, title, text])
    origin = _origin(result, target, case, failed, config, profile["user_id"])
    fingerprint = joint._sha([binding, routing, origin] if origin else [binding, routing])
    requirement = dict(requirement_id=target["story"], source="feishu-project:" + target["project"])
    draft = dict(status="ready", title=title, description=text, fingerprint=fingerprint)
    return config, key, binding, requirement, draft, origin


def _verified_receipt(config, issue):
    return delivery._issue_link(dict(status="submitted", issue_id=issue), config)


def _previous(db, config, key, binding, draft):
    row = db.execute("""SELECT a.binding,a.verified_issue_id,r.status
                        FROM api_defect_confirmations a LEFT JOIN ui_defect_receipts r USING(tracking_key)
                        WHERE tracking_key=?""", (key,)).fetchone()
    if not row:
        return None
    if row[0] != binding:
        raise ValueError("defect_report_changed")
    if row[1]:
        return _verified_receipt(config, row[1])
    if row[2] in ("submitted", "receipt_unknown"):
        return dict(draft, status="receipt_unknown")
    return None


def preview(actor, result, execution_case_id):
    """Preview is a local read. It never creates database state or calls Feishu."""
    prepared = _prepare(actor, result, execution_case_id)
    if not prepared:
        return dict(status="configuration_required")
    config, key, binding, _, draft, _ = prepared
    path = delivery.UiExecutionStore().path
    if path.is_file():
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=3)) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='api_defect_confirmations'").fetchone():
                prior = _previous(db, config, key, binding, draft)
                if prior:
                    return prior
    return dict(status="configuration_required") if delivery.project.missing_credentials() else draft


def _verified(config, issue, story, draft):
    link, evidence = config["requirement_link_field"], config["evidence_field"]
    try:
        row = read_issue(config, config, issue, delivery.project.project_headers(), fields=["name", link, evidence])
        fields = row.get("fields")
        if not isinstance(fields, list) or row.get("name") != draft["title"]:
            return False
        linked = _value(fields, link)
        if isinstance(linked, list) and len(linked) == 1:
            linked = linked[0]
        text = _value(fields, evidence, rich_text=True)
        return (str(linked) == story and isinstance(text, str)
                and text.replace("\r\n", "\n").strip() == draft["description"])
    except (delivery.project.ProjectUnavailable, delivery.project.ProjectRejected, ValueError, KeyError):
        return False


def _reserve(db, key, binding, proof):
    # Freeze only the digest before delivery. Never infer an old ticket's
    # original plan from a later request, even if the issue text still matches.
    db.execute("""CREATE TABLE IF NOT EXISTS api_defect_origins (
               tracking_key TEXT PRIMARY KEY REFERENCES api_defect_confirmations(tracking_key),
               proof_sha256 TEXT NOT NULL, issue_id INTEGER, origin TEXT)""")
    with db:
        db.execute("BEGIN IMMEDIATE")
        created = db.execute("INSERT OR IGNORE INTO api_defect_confirmations(tracking_key,binding) VALUES(?,?)",
                             (key, binding)).rowcount
        if created and not db.execute("SELECT 1 FROM ui_defect_receipts WHERE tracking_key=?", (key,)).fetchone():
            db.execute("INSERT INTO api_defect_origins(tracking_key,proof_sha256) VALUES(?,?)", (key, proof))
        else:
            row = db.execute("SELECT proof_sha256 FROM api_defect_origins WHERE tracking_key=?", (key,)).fetchone()
            if row and row[0] != proof:
                raise ValueError("defect_report_changed")


def _confirm(db, key, binding, issue, proof, origin, *, recovered=None):
    with db:
        db.execute("BEGIN IMMEDIATE")
        if recovered is not None:
            # A concurrent submit may already have recorded an ID. Never replace it.
            if not db.execute("""UPDATE ui_defect_receipts SET issue_id=?,status='submitted',detail=''
                      WHERE tracking_key=? AND title=? AND description=?
                      AND ((status='receipt_unknown' AND issue_id IS NULL) OR (status='submitted' AND issue_id=?))
                      AND EXISTS(SELECT 1 FROM api_defect_origins WHERE tracking_key=? AND proof_sha256=?)""",
                              (issue, key, recovered["title"], recovered["description"], issue, key, proof)).rowcount:
                raise ValueError("defect_report_changed")
        changed = db.execute("""UPDATE api_defect_confirmations SET verified_issue_id=?
                  WHERE tracking_key=? AND binding=? AND (verified_issue_id IS NULL OR verified_issue_id=?)
                  AND EXISTS(SELECT 1 FROM ui_defect_receipts WHERE tracking_key=? AND issue_id=? AND status='submitted')""",
                             (issue, key, binding, issue, key, issue)).rowcount
        if not changed:
            raise ValueError("defect_report_changed")
        if origin:
            db.execute("""UPDATE api_defect_origins SET issue_id=?,origin=? WHERE tracking_key=?
                       AND proof_sha256=? AND issue_id IS NULL AND origin IS NULL""",
                       (issue, json.dumps(origin, sort_keys=True), key, proof))


def read_origin(actor, result, execution_case_id, issue_id):
    """Check the original trusted command receipt and raw API evidence. No writes or Feishu calls."""
    missing = dict(status="unverified", reason="original_evidence_unavailable")
    if type(issue_id) is not int or not 0 < issue_id < 2**63:
        return missing
    try:
        prepared = _prepare(actor, result, execution_case_id)
        if not prepared or not prepared[-1]:
            return missing
        _, key, binding, _, draft, origin = prepared
        path = delivery.UiExecutionStore().path
        if not path.is_file():
            return missing
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=3)) as db:
            row = db.execute("""SELECT o.origin FROM api_defect_origins o JOIN api_defect_confirmations a
                            USING(tracking_key) JOIN ui_defect_receipts r USING(tracking_key)
                            WHERE tracking_key=? AND a.binding=? AND o.proof_sha256=? AND o.issue_id=?
                            AND a.verified_issue_id=o.issue_id AND r.issue_id=o.issue_id AND r.status='submitted'
                            AND r.title=? AND r.description=?""",
                             (key, binding, joint._sha([binding, origin]), issue_id, draft["title"],
                              draft["description"])).fetchone()
        if not row or row[0] != json.dumps(origin, sort_keys=True):
            return missing
        current = joint.joint_result(result, **result["api_target"])
        if (current.get("api_evidence_verified") is not True or current.get("status") != "api_failed"
                or current.get("api_cases") != result["api_cases"]):
            return missing
        return dict(status="verified", issue_id=issue_id, origin=origin)
    except PermissionError:
        raise
    except (AttributeError, LookupError, OSError, RuntimeError, sqlite3.Error, TypeError, ValueError):
        return missing


def _checked_preview(actor, result, execution_case_id, fingerprint):
    prepared = _prepare(actor, result, execution_case_id)
    if not prepared:
        return None
    draft = prepared[4]
    if (not isinstance(fingerprint, str) or not fingerprint.isascii()
            or not hmac.compare_digest(fingerprint, draft["fingerprint"])):
        raise ValueError("defect_report_changed")
    return prepared


def recheck(actor, result, execution_case_id, fingerprint):
    """Only reconcile a recorded attempt. Never reserve, assign or create a ticket."""
    prepared = _checked_preview(actor, result, execution_case_id, fingerprint)
    if not prepared or delivery.project.missing_credentials():
        return dict(status="configuration_required")
    config, key, binding, requirement, draft, origin = prepared
    pending = dict(draft, status="receipt_unknown")
    proof = joint._sha([binding, origin])
    path = delivery.UiExecutionStore().path
    if not path.is_file():
        return pending
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=3)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='api_defect_origins'").fetchone():
            return pending
        row = db.execute("""SELECT r.issue_id FROM ui_defect_receipts r
                         JOIN api_defect_confirmations a USING(tracking_key)
                         JOIN api_defect_origins o USING(tracking_key)
                         WHERE tracking_key=? AND a.binding=? AND o.proof_sha256=?
                         AND r.title=? AND r.description=?
                         AND ((r.status='receipt_unknown' AND r.issue_id IS NULL)
                              OR (r.status='submitted' AND r.issue_id IS NOT NULL))""",
                         (key, binding, proof, draft["title"], draft["description"])).fetchone()
        if not row:
            return pending
        issue = row[0]
        if issue is None:
            try:
                issue = delivery._find_issue(config, draft["title"], delivery.project.project_headers())
            except (delivery.project.ProjectUnavailable, delivery.project.ProjectRejected):
                return pending
        if (type(issue) is not int or not 0 < issue < 2**63
                or not _verified(config, issue, requirement["requirement_id"], draft)):
            return pending
        _confirm(db, key, binding, issue, proof, origin, recovered=draft)
        return _verified_receipt(config, issue)


def submit(actor, result, execution_case_id, fingerprint):
    """Recheck the exact preview and recover lost receipts without a second creation."""
    prepared = _checked_preview(actor, result, execution_case_id, fingerprint)
    if not prepared:
        return dict(status="configuration_required")
    config, key, binding, requirement, draft, origin = prepared
    with closing(delivery._connect()) as db:
        # Preserve separate milestones for Feishu accepting a creation request
        # and us reading back its exact project, issue, requirement and evidence.
        db.execute("""CREATE TABLE IF NOT EXISTS api_defect_confirmations (
                     tracking_key TEXT PRIMARY KEY, binding TEXT NOT NULL, verified_issue_id INTEGER)""")
        proof = joint._sha([binding, origin])
        _reserve(db, key, binding, proof)
        prior = _previous(db, config, key, binding, draft)
        if prior and prior["status"] == "submitted":
            return prior
        receipt = delivery._deliver(db, config, key, draft["title"], draft["description"], requirement)
        if receipt["status"] == "submitted":
            issue = receipt["issue_id"]
            if _verified(config, issue, requirement["requirement_id"], draft):
                _confirm(db, key, binding, issue, proof, origin)
                return _verified_receipt(config, issue)
            return dict(draft, status="receipt_unknown")
        if receipt["status"] == "receipt_unknown":
            return dict(draft, status="receipt_unknown")
        return dict(status="unavailable" if receipt["status"] == "draft" else receipt["status"])
