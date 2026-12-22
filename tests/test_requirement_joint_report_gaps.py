"""A stale approval or manual coverage note cannot replace requirement-bound API evidence."""
import json

import pytest

from task_server.services import requirement_command_jobs as jobs, requirement_joint as joint
from task_server.services import requirement_qa_report as qa, requirement_version_report as versions
from test_requirement_api_joint import BUILD, CFG, ROW, RULE, work
from test_requirement_api_scenarios import _prepare
from test_requirement_version_scope import DEFECTS, STORY, resolve, story, summarize
from test_review_report_evidence import run_command


@pytest.mark.parametrize("mode", ["legacy", "no_receipt", "no_job", "no_run", "debug", "failed",
                                  "missing_cases", "failed_case", "no_assertion", "unverified", "unconfirmed",
                                  "false_exemption", "scope_changed", "scenario_gap", "valid", "exempt"])
def test_reopened_report_and_manual_notes_cannot_revive_stale_approval(
        work, tmp_path, monkeypatch, mode):
    monkeypatch.setattr(jobs.designs, "_root", lambda: tmp_path)
    pending = work.call()
    work.done()
    result = work.call(pending)
    report = joint.evaluate(dict(planning_version_id="206", accepted=True),
                            dict(builds=[BUILD], joint_api=result), CFG, dict(joint_api=RULE),
                            "42", "206", ROW["id"])
    assert report["accepted"]
    report.update(automation_accepted=True, scope=dict(status="confirmed", api="required"))
    api = report["joint_api"]
    if mode in ("legacy", "no_receipt"):
        del report["joint_api"]
    if mode == "legacy":
        del report["scope"]
    if mode == "no_job":
        del api["api_job_id"]
    if mode == "no_run":
        del api["api_execution_id"]
    if mode == "debug":
        api.update(api_execution_type="debug", api_execution_source="online_debug")
    if mode == "failed":
        api.update(status="api_failed")
        api["api_cases"][0]["status"] = "FAILED"
    if mode == "missing_cases":
        del api["api_cases"]
    if mode == "failed_case":
        api["api_cases"][0]["status"] = "FAILED"
    if mode == "no_assertion":
        api["api_cases"][0]["assertions_checked"] = 0
    if mode == "unverified":
        api["api_evidence_verified"] = False
    if mode == "unconfirmed":
        report["scope"]["status"] = "unknown"
    if mode in ("false_exemption", "exempt"):
        report["joint_api"] = dict(status="api_not_applicable", reason="仅客户端文案变化")
    if mode in ("exempt", "scope_changed"):
        report["scope"]["api"] = "not_applicable"
    if mode == "scenario_gap":
        api["api_scenario_coverage"] = dict(total=2, passed=1, failed=0, unverified=1)

    prior = dict(status="qa_report_ready", qa_report=report, selection=dict(finish_qa=True))
    with jobs.designs._db() as db:
        jobs._schema(db)
        db.execute("INSERT INTO requirement_commands VALUES (?,?,?,?,?,?,?)", (
            "report", "u", ROW["config_key"], "42", "qa_report", json.dumps(prior), jobs.TERMINAL_DUE))
    original = jobs.read("u", "report")
    updated = jobs.save_qa_report_details("u", "report", "206", original["details_revision"],
                                          {"coverage": {"android": "passed"}})
    for item in (original, updated, jobs.read("u", "report")):
        restored = item["qa_report"]
        assert restored["accepted"] is (mode in {"valid", "exempt"})
        if mode not in {"valid", "exempt"}:
            assert not restored["automation_accepted"]
            assert restored["joint_api"]["status"] not in {"api_passed", "api_not_applicable"}
        if mode == "failed":
            assert restored["joint_api"]["status"] == "api_failed"
    assert len(work.dispatch) == 1


@pytest.mark.parametrize("mode", ["ok", "duplicate", "changed_scenario", "no_totals", "duplicate_id",
                                  "empty_id", "boolean_count", "empty_scenarios", "manual_block"])
def test_public_receipt_keeps_verified_scenarios_and_cannot_hide_inconsistencies(work, mode):
    rule, pending = _prepare(work)
    result = work.call(pending, rule=rule)
    report = joint.evaluate(dict(planning_version_id="206", accepted=True),
                            dict(builds=[BUILD], joint_api=result), CFG, dict(joint_api=rule),
                            "42", "206", ROW["id"])
    assert report["accepted"]
    report.update(scope=dict(status="confirmed", api="required"))
    api = report["joint_api"]
    case, = api["api_cases"]
    if mode == "duplicate":
        api["api_cases"].append(case)
    if mode == "changed_scenario":
        case["scenarios"][0]["status"] = "UNVERIFIED"
    if mode == "duplicate_id":
        case["scenarios"][1]["id"] = case["scenarios"][0]["id"]
    if mode == "empty_id":
        case["scenarios"][0]["id"] = ""
    if mode == "boolean_count":
        api["api_scenario_coverage"]["failed"] = False
    if mode == "empty_scenarios":
        case["scenarios"] = []
        del api["api_scenario_coverage"]
    if mode == "no_totals":
        del api["api_scenario_coverage"]
    details = qa.normalize_details({"coverage": {"ios": "blocked"}} if mode == "manual_block" else {})
    item = qa.with_details(report, details)
    assert item["accepted"] is (mode == "ok")
    assert item["automation_accepted"] is (mode in {"ok", "manual_block"})
    assert len(work.dispatch) == 1


@pytest.mark.parametrize("mode", ["missing", "failed", "no_id", "debug", "old_no_scope", "valid"])
def test_version_conclusion_requires_the_actual_story_even_if_totals_still_say_passed(mode):
    req = story(resolve(["Android", "API"]))
    receipt = dict(status="api_passed", api_execution_id="run1", api_evidence_verified=True,
                   api_cases=[dict(execution_case_id="case1", status="PASSED")],
                   api_execution_type="baseline_regression", api_execution_source="baseline_regression")
    command = dict(run_command(), joint_api=receipt)
    result = summarize(req, commands=[(STORY, "app", command)], verify_api=lambda *a, **k: receipt)
    assert result["api"]["accepted"] == 1
    api = result["coverage"][STORY]["api"]
    if mode in {"missing", "failed"}:
        api["status"] = mode
    if mode == "no_id":
        del api["api_execution_id"]
    if mode == "debug":
        api["api_execution_source"] = "online_debug"
    if mode == "old_no_scope":
        del req["scope"]
    conclusion = versions._conclusion([req], DEFECTS, execution=result, requested="通过")
    assert conclusion["manual_verdict"] == "通过"
    assert conclusion["verdict"] == ("通过" if mode == "valid" else "待确认")
    if mode != "valid":
        assert any("接口" in msg for msg in conclusion["pending"])
