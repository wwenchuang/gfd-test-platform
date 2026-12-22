"""Historical design review is never formal execution authority."""
import json
import pytest
from test_requirement_joint_api_tickets import story, flow, work
from task_server.services import requirement_joint as combine, requirement_api_joint as api
from task_server.services import requirement_command_jobs as jobs


def register(story):
    policy = json.loads(story.policy.read_text())
    policy["group"]["42"]["joint_api"].update(pilot_only=True, pilot_design_id="run1")
    story.policy.write_text(json.dumps(policy))
    return policy["group"]["42"]


def legacy(story, **changes):
    result = dict(status="completed", planning_version_ids=["206"], design=story.command["design"])
    result.update(changes)
    story.save(intent="design_cases", result=result)


def test_archived_pilot_with_exact_original_material_can_show_mapping_only(story):
    register(story)
    legacy(story)
    code, result = story.call("read")
    assert code == 200
    design = result["api_design"]
    assert [s["status"] for s in design["items"]] == ["mapped", "mapped"]
    assert "试点" in design["gaps"][0] and "签收" in design["gaps"][0]
    assert not result.get("joint_api")
    assert story.call()[0] in (400, 403)


@pytest.mark.parametrize("change", ["other_version", "explicit_empty", "conflict", "changed_source",
                                   "changed_design", "multiple", "inactive", "formal", "other_job"])
def test_read_only_mapping_rejects_unbound_or_conflicting_archives(story, change):
    register(story)
    legacy(story, **{"other_version":dict(planning_version_ids=["2"]),
                     "explicit_empty":dict(material_revision=""), "conflict":dict(material_revision="wrong"),
                     "inactive":dict(status="awaiting_materials"), "formal":dict(full_lifecycle=True)}.get(change,{}))
    if change in ("changed_design", "other_job"):
        policy=json.loads(story.policy.read_text())
        rule=policy["group"]["42"]["joint_api"]
        if change == "changed_design": rule["pilot_design_id"]="run2"
        else: rule.pop("pilot_only")
        story.policy.write_text(json.dumps(policy))
    with jobs.designs._db() as db:
        if change=="changed_source":
            db.execute("UPDATE sources SET meta=json_set(meta,'$.title','other')")
        if change=="multiple":
            db.execute("""INSERT INTO designs SELECT 'run2', owner, source, 'req2', status, created,
                          finished, result, error FROM designs WHERE id='run1'""")
    code,result=story.call("read")
    assert code==200 and not (result.get("api_design") or {}).get("items")


def test_pilot_with_real_mappings_cannot_authorize_dispatch_or_signoff(story):
    policy=register(story)
    assert combine.preview_scope(policy,"206")=="unknown"
    assert combine.gate(dict(status="api_passed",api_evidence_verified=True),policy,"206")=="joint_api_blocked"
    assert combine.dispatch({}, {}, policy, "206", [], None, {}, {})["reason"]=="api_scenarios_mismatch"
    assert story.work.call(rule=policy["joint_api"])["status"]=="api_coverage_blocked"
    assert story.call()[0]==400
    assert len(story.work.dispatch)==1
