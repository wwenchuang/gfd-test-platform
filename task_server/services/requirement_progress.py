"""Read a requirement's current QA stage and the evidence for its next step."""
from . import my_test_versions, requirement_intake
from .ui_execution_contract import require_ui_actor

OPEN_STATES = {"queued", "running", "dispatching", "cancelling"}


def next_steps(context, runs, report):
    if not context.get("version"):
        return [{"kind": "resolve_version"}]
    stage = context["stage"]
    after_qa = {"pre_release": "pre_release_experience", "production": "production_validation"}
    if stage in after_qa:
        return [{"kind": after_qa[stage]}]
    platforms = context.get("required_platforms") or []
    if platforms:
        runs = [run for run in runs if run["platform"] in platforms]
    # A planning version can contain several packages or reviewed scripts.
    # Without an explicit selection there is no safe way to combine them.
    by_platform = {run["platform"]: run for run in runs}
    if stage in {"qa", "smoke"} and (len(by_platform) != len(runs) or my_test_versions.mixed_build_versions(runs)):
        return [{"kind": "verify_build"}]
    batches = [(run["platform"], batch) for run in runs for batch in run["batches"].values()]
    if any(batch["status"] in OPEN_STATES and not batch["settled"] for _, batch in batches):
        return [{"kind": "execution_running"}]
    attention = {"failed": "inspect_failure", "preflight_blocked": "resolve_preflight",
                 "blocked": "resolve_preflight", "interrupted": "check_execution",
                 "cancelled": "check_execution", "unverified": "check_execution"}
    blockers = [dict(kind=attention[batch["status"]], platform=platform, batch_id=batch.get("id"))
                for platform, batch in batches if batch["status"] in attention]
    blockers.extend(dict(kind="check_execution", platform=platform, batch_id=batch.get("id"))
                    for platform, batch in batches if batch["status"] not in attention
                    and (batch["status"] != "passed" or not batch.get("settled")
                         or batch.get("report_status") == "failed"))
    if blockers:
        return blockers
    if any(run.get("unverified") for run in runs):
        return [{"kind": "verify_build"}]
    joint = context.get("joint_api") or {}
    joint_pending = joint and joint.get("status") != "api_not_applicable" and not (
        joint.get("status") == "api_passed" and joint.get("api_evidence_verified") is True)
    if report and report["status"] == "qa_completed" and (not joint_pending or joint.get("reference_only")):
        return [{"kind": "qa_finished"}]
    if joint_pending:
        return [{"kind": "verify_joint_api"}]
    if any(row["status"] == "blocked" for row in context.get("materials", ())):
        return [{"kind": "resolve_materials"}]
    if not context.get("configured"):
        return [{"kind": "configure_requirement"}]
    if stage == "development":
        design = context.get("design_task") or {}
        if design.get("version_verified") and any(design[key] for key in (
            "unresolved_expectations", "script_cases", "coverage_gaps",
        )):
            return [{"kind": "resolve_design_review"}]
        if context.get("case_url") and any(
            step.get("status") == "active" and step.get("missing_fields")
            for step in context.get("milestones", ())
        ):
            return [{"kind": "verify_design_fields"}]
        return [{"kind": "review_cases" if context.get("case_url") else "prepare_design"}]
    if stage in {"qa", "smoke"}:
        if not runs:
            return [{"kind": "awaiting_build"}]
        if not batches:
            return [{"kind": "verify_build"}]
        if not platforms:
            return [{"kind": "verify_coverage"}]
        phases = ("smoke", "regression") if stage == "qa" else ("smoke",)
        pending = []
        for platform in platforms:
            evidence = by_platform.get(platform, {}).get("batches", {})
            for phase in phases:
                batch = evidence.get(phase)
                if not batch or not batch.get("id"):
                    pending.append(dict(kind="verify_coverage", platform=platform, phase=phase))
                elif not batch.get("archived"):
                    pending.append(dict(kind="awaiting_report", platform=platform, phase=phase, batch_id=batch["id"]))
        return pending or [{"kind": "report_ready" if stage == "qa" else "review_smoke"}]
    return [{"kind": "verify_node"}]


def _design_task(receipt, *, version_verified):
    gaps = receipt.get("review_gaps") or []
    return {
        "id": receipt["id"], "status": receipt["status"], "version_verified": version_verified,
        "case_count": receipt.get("case_count"),
        "unresolved_expectations": sum(
            gap.get("count", 0) for gap in gaps if gap.get("code") == "expectations_unresolved"
        ),
        "script_cases": len({gap["case"] for gap in gaps
                             if gap.get("code") in {"script_not_ready", "case_not_automated"} and gap.get("case")}),
        "coverage_gaps": sum(gap.get("code") in {"design_incomplete", "scope_uncovered", "source_unused", "point_uncovered"}
                             for gap in gaps),
    }


def read(actor, result, configs, policy, *, preview_materials):
    context = result["progress"]
    app = result["app_id"]
    profile = require_ui_actor(actor, permission="ui.view", app_id=app)
    owner = profile["user_id"]
    key, story, version = result["project"], str(result["requirement_id"]), context["version"]
    apps = {app}
    packages = my_test_versions.package_bindings(configs, key, apps)
    with requirement_intake._db() as db:
        _, records = my_test_versions._receipts(db, owner, {key: apps}, by_version=True, for_display=True)
    receipts = records.get((key, story), {})
    current, unverified = my_test_versions.version_commands(receipts, version)
    current_run, latest_time = my_test_versions.latest_requirement_run(current)
    api_test = joint_api = None
    if profile.get("is_superuser") or "api.view" in (profile.get("permissions") or ()):
        if current_run:
            joint_api = my_test_versions.summarize_command(
                current_run, include_api=True, joint_context=dict(
                    owner=owner, project=key, story=story, version=version, app=app, policy=policy or {})).get("joint_api")
        elif latest_time is not None:
            joint_api = my_test_versions.unverified_joint()
        if current.get("run_api_tests"):
            api_test = my_test_versions.summarize_command(current["run_api_tests"], include_api=True)
    runs = my_test_versions._runs(actor, my_test_versions._release_rows(owner), key, apps, packages,
                                  story, version, current) if version else []
    design = current.get("design_cases")
    version_verified = design is not None and not design.get("_projection_conflict")
    if not design:
        design = unverified.get("design_cases")
    candidates = [current.get("qa_report")]
    if version_verified and design.get("full_lifecycle"):
        candidates.append(design)
    report = max((row for row in candidates if row and version
                  and (row.get("qa_report") or {}).get("planning_version_id") == version),
                 key=lambda row: row.get("updated_at", 0), default=None)
    # A later test on the same version supersedes the previous acceptance.
    # Commands timestamped in the same second are not a reliable order.
    if (report and latest_time is not None and report is not current_run
            and report.get("updated_at", 0) <= latest_time):
        report = None
    if report:
        report = {name: report[name] for name in ("id", "status")}
    wait_task = None
    materials = []
    if policy and context["stage"] in {"development", "smoke"}:
        intent = "design_cases" if context["stage"] == "development" else "run_tests"
        task = current.get(intent) or unverified.get(intent) or {}
        if task.get("status") == "awaiting_materials":
            wait_task = task["id"]
        try:
            materials = preview_materials(configs, dict(result, intent=intent), policy)
        except (RuntimeError, OSError, ValueError):
            materials = [{"source": "requirement", "status": "unverified"}]
    context = dict(context, materials=materials, runs=runs, report=report, wait_task=wait_task,
                   required_platforms=(policy or {}).get("required_platforms") or [],
                   api_test=api_test, joint_api=joint_api, design_task=_design_task(design, version_verified=version_verified) if design else None)
    return dict(context, next_steps=next_steps(context, runs, report))
