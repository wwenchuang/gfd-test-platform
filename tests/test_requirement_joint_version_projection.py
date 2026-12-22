"""The version list and progress panel must project the same original API run."""
from copy import deepcopy
import json

import pytest

from task_server.services import my_test_versions as versions, requirement_design, requirement_progress
from task_server.services.operation_attribution import current_actor
from test_requirement_joint_api_tickets import CASE, RUN, flow, story, work


@pytest.fixture
def panels(story, monkeypatch):
    monkeypatch.setattr(requirement_design, "authorized", lambda *_: True)
    monkeypatch.setattr(versions, "_release_rows", lambda _: [])
    monkeypatch.setattr(versions, "_runs", lambda *_: [])
    monkeypatch.setattr(versions.project, "project_headers", lambda: {"X-USER-KEY": "user"})
    monkeypatch.setattr(versions, "collect", lambda *_: dict(incomplete=False, versions=[
        dict(project="group", id="206", updated_at=200, requirements=[dict(title="积分测试", id="42", status="todo")])]))

    def read():
        actor = current_actor()
        result = versions.read(actor)
        commands = result["versions"][0]["requirements"][0]["commands"]
        policy = json.loads(story.policy.read_text())["group"]["42"]
        item = dict(progress=dict(stage="qa", configured=True, version="206"), project="group",
                    requirement_id="42", app_id="app")
        detail = requirement_progress.read(actor, item, [], policy, preview_materials=lambda *_: [])
        assert len(story.work.dispatch) == 1 and not story.flow.remote.calls
        return commands, detail
    return read


@pytest.mark.parametrize("lifecycle", [False, True])
def test_cards_and_progress_recheck_original_and_project_only_trusted_identifiers(story, panels, lifecycle):
    intent = "design_cases" if lifecycle else "run_tests"
    if lifecycle:
        story.save(intent=intent, result=dict(status="lifecycle_blocked", updated_at=10,
                                              full_lifecycle=True, joint_required=True, lifecycle_execution=story.command))
    commands, progress = panels()
    visible = commands[intent]["joint_api"]
    assert visible == progress["joint_api"]
    assert visible["api_job_id"] == story.ids["id"] and visible["api_execution_id"] == RUN
    assert visible["api_evidence_verified"] and visible["status"] == "api_failed"
    case, = visible["api_cases"]
    assert case["execution_case_id"] == CASE and case["defect_eligible"]
    assert case["failed_scenario_ids"] == ["balance"]
    assert not {"api_target", "api_plan", "api_scope"} & visible.keys()
    assert "hidden-raw-response" not in str(visible)
    assert progress["next_steps"] == [{"kind": "verify_joint_api"}]


@pytest.mark.parametrize("edit", ["app_id", "story", "project", "job_id", "version_id", "material", "debug",
                                   "pilot", "same_second", "policy", "source", "owner", "execution", "cases",
                                   "forged_pass", "build", "case_evidence", "scope", "orphan", "missing_flag",
                                   "material_revision", "design_id", "design_review"])
def test_no_failed_case_or_ticket_for_mismatched_scope_or_unproven_history(story, panels, edit):
    command = deepcopy(story.command)
    receipt = command["joint_api"]
    if edit in {"app_id", "story", "project", "job_id", "version_id"}:
        receipt["api_target"][edit] = "e" * 64 if edit == "job_id" else "bad"
    if edit == "material":
        command["design"]["source_id"] = "e" * 64
    if edit == "material_revision":
        command["material_revision"] = "other"
    if edit == "design_id":
        command["design"]["design_id"] = "unknown"
    if edit == "design_review":
        with requirement_design._db() as db:
            db.execute("UPDATE designs SET result=? WHERE id=?", (
                json.dumps({"cases": [{"api_scenarios": [{"source_ref": "P-missing"}]}]}), "run1"))
    if edit == "debug":
        receipt.update(api_execution_type="debug", api_execution_source="online_debug")
    if edit == "pilot":
        policy = json.loads(story.policy.read_text())
        policy["group"]["42"]["joint_api"].update(pilot_only=True, pilot_design_id="run1")
        story.policy.write_text(json.dumps(policy))
    if edit == "same_second":
        story.save("e" * 64)
    if edit == "policy":
        story.policy.write_text(json.dumps({"group": {"42": {"planning_version_id": "208"}}}))
    if edit == "source":
        receipt["api_scope"]["source_revision_id"] = "unverified"
    if edit == "owner":
        story.flow.profile["permissions"].remove("api.view")
    if edit == "execution":
        receipt["api_execution_id"] = "not-a-run"
    if edit == "cases":
        receipt["api_cases"][0]["sanitized_result"] = {"body": "private-data"}
    if edit == "forged_pass":
        receipt["status"] = "api_passed"
    if edit == "build":
        command["builds"][0]["build_id"] = "different"
    if edit == "case_evidence":
        story.work.evidence["assertions"][-1]["passed"] = False
    if edit == "scope":
        receipt["api_scenario_coverage"]["failed"] = True
    if edit == "orphan":
        receipt.pop("api_target")
    if edit == "missing_flag":
        command.pop("joint_required")
    story.save(result=command)
    commands, progress = panels()
    for view in [commands.get("run_tests", {}).get("joint_api"), progress["joint_api"]]:
        assert not view or not view.get("api_evidence_verified")
        assert not view or not {"api_job_id", "api_cases", "api_scenario_coverage"} & view.keys()
        assert "private-data" not in str(view)
        if edit == "owner":
            assert not view
    if edit == "same_second":
        assert commands["run_tests"].get("joint_required")
        assert progress["next_steps"] == [{"kind": "verify_joint_api"}]


def test_standalone_debug_cannot_supply_a_joint_job_or_ticket(story, panels):
    story.save("e" * 64, intent="run_api_tests", result={
        **story.command, "status": "api_failed", "api_execution_id": RUN,
        "api_execution_source": "online_debug", "api_execution_type": "debug",
        "api_cases": [{"status": "FAILED", "defect_eligible": True, "sanitized_result": "forbidden"}],
    })
    commands, progress = panels()
    for item in [commands["run_api_tests"], progress["api_test"]]:
        assert item["api_execution_type"] == "debug" and item["api_execution_id"] == RUN
        assert "joint_api" not in item and "defect_eligible" not in str(item) and "forbidden" not in str(item)
    assert progress["joint_api"]["api_job_id"] == story.ids["id"]


def test_tied_lifecycle_commands_offer_neither_job_nor_stale_actions(story, panels):
    command = dict(status="lifecycle_blocked", updated_at=10, full_lifecycle=True, joint_required=True,
                   lifecycle_execution=story.command)
    story.save(intent="design_cases", result=command)
    story.save("e" * 64, intent="design_cases", result=command)
    commands, progress = panels()
    assert not commands["design_cases"].get("id")
    for view in (commands["design_cases"]["joint_api"], progress["joint_api"]):
        assert view["status"] == "api_coverage_blocked" and "api_job_id" not in view


def test_unbound_legacy_receipt_is_reference_only(story, panels):
    story.save(result=dict(updated_at=1, planning_version_ids=["206"], status="completed",
                           joint_api=dict(status="api_passed", api_execution_id=RUN,
                                          api_evidence_verified=True, api_cases=[{"status": "PASSED"}])))
    commands, progress = panels()
    for view in [commands["run_tests"]["joint_api"], progress["joint_api"]]:
        assert view["reference_only"] and view["status"] == "api_coverage_blocked"
        assert view["api_evidence_verified"] is False and "api_cases" not in view and "api_job_id" not in view
