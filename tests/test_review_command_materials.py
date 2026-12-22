"""Ordinary command and preview must use the same embedded PRD snapshot."""
import json

import pytest

from task_server.services import feishu_development_design as generation, feishu_requirement_sync
from task_server.services import feishu_wiki_acceptance as wiki, requirement_command_jobs as jobs
from test_requirement_command_jobs import workflow


@pytest.fixture
def command(workflow, monkeypatch):
    workflow.cfg.update(mode="development_design")
    workflow.row["intent"] = "design_cases"
    workflow.story["current_nodes"] = [{"id": "design"}]
    workflow.story["workflow_infos"] = {"workflow_nodes": [
        {"id": "review", "name": "测试用例评审", "owners": ["qa-feishu"]},
    ]}
    workflow.material = wiki.DocumentMaterial(["正文", "内嵌表格 · 首次展示"],
                                              (wiki.DocumentImage("保存示例", b"before"),))
    monkeypatch.setattr(wiki, "read_wiki_material", lambda _: workflow.material)
    monkeypatch.setattr(wiki, "read_wiki_clauses", lambda _: ["正文"])
    monkeypatch.setattr(jobs, "_item", feishu_requirement_sync._item)
    return workflow


def replace_image(command):
    command.material = wiki.DocumentMaterial(command.material.clauses, (wiki.DocumentImage("保存示例", b"after"),))


@pytest.mark.parametrize("fallback", [False, True])
def test_confirmation_and_retry_include_images_and_table(command, monkeypatch, fallback):
    generated = []
    if not fallback:
        command.story["fields"].pop()
        command.cfg["figma_files"] = []

    def generate(cfg, event, links):
        if links:
            raise ValueError("figma_image_limits")
        generated.append((cfg.get("prd_images"), event["acceptance_criteria"]))
        return {"status": "design_busy"}

    monkeypatch.setattr(generation, "create_design", generate)
    approval = command.run()
    assert approval["status"] == "awaiting_design_confirmation"
    command.row["result"] = json.dumps({"prd_only_revision": approval["confirmation_revision"]})
    replace_image(command)
    updated = command.run()
    assert updated["status"] == "awaiting_design_confirmation" and not generated
    assert updated["confirmation_revision"] != approval["confirmation_revision"]
    command.row["result"] = json.dumps({"prd_only_revision": updated["confirmation_revision"]})
    assert command.run()["status"] == "design_busy"
    assert generated == [(command.material.images, command.material.clauses)]
    assert "prd_images" not in command.cfg and not command.calls


@pytest.mark.parametrize("change", ["generation", "sync", "review", "none"])
def test_image_changes_stop_remaining_writes(command, monkeypatch, change):
    observed = []
    def generate(cfg, event, links):
        observed.append((cfg.get("prd_images"), event["acceptance_criteria"], links))
        if change == "generation":
            replace_image(command)
        return {"status": "design_completed", "source_id": "source", "design_id": "design"}

    if change == "sync":
        def sync(cfg, story, policy, fields, headers, design, fetch, prior_url):
            replace_image(command)
            fetch()
            return "agiletc_url"
        monkeypatch.setattr(jobs, "_sync_and_writeback", sync)
    if change == "review":
        finish = jobs._finish_node
        def finish_node(*args):
            result = finish(*args)
            if args[3] == "design":
                replace_image(command)
            return result
        monkeypatch.setattr(jobs, "_finish_node", finish_node)
    monkeypatch.setattr(generation, "create_design", generate)
    original = command.material
    result = command.run()
    assert result["status"] == ("completed" if change == "none" else "design_inputs_changed")
    assert observed == [(original.images, original.clauses, [command.story["fields"][1]["field_value"]])]
    if change == "none":
        assert command.calls == ["case_link_verified", "design_verified", "review_verified"]
        assert result["prd_image_count"] == 1 and result["prd_review_revision"]
        assert "before" not in json.dumps(result)
    elif change == "review":
        assert command.calls == ["case_link_verified", "design_verified"]
    else:
        assert not command.calls


def test_locked_sheet_blocks_both_preview_and_generation(command, monkeypatch):
    def denied(_):
        raise ValueError("prd_document_embedded_sheet_access_denied")
    monkeypatch.setattr(wiki, "read_wiki_material", denied)
    monkeypatch.setattr(generation, "create_design", lambda *args: pytest.fail("must not generate"))
    blocked = [{"source": "prd", "status": "blocked", "reason": "prd_document_embedded_sheet_access_denied"}]
    assert jobs._preview_design_materials(command.cfg, "7", command.policy) == blocked
    assert command.run() == {"status": "awaiting_materials", "materials": blocked}
    assert not command.calls


def test_unpinned_run_must_have_approval_for_the_same_embedded_images(command, monkeypatch):
    command.cfg.update(mode="qa_build_smoke", figma_files=[])
    command.cfg.pop("figma_field")
    command.story["current_nodes"] = [{"id": "smoke"}]
    command.story["fields"].pop()
    command.row["intent"] = "run_tests"
    approved = jobs.design_materials.approval_revision(
        command.story, command.material.clauses, command.cfg, command.policy, images=command.material.images)
    monkeypatch.setattr(jobs.design_materials, "approved_prd_only", lambda *args: args[-1] == approved)
    attempts = []
    def generate(cfg, event, link):
        attempts.append(cfg["prd_images"])
        return {"status": "design_busy"}
    monkeypatch.setattr(generation, "create_design", generate)
    original = command.material
    assert command.run()["status"] == "design_busy"
    replace_image(command)
    assert command.run()["status"] == "design_confirmation_required"
    assert attempts == [original.images] and not command.calls


def test_legacy_pinned_build_keeps_pre_snapshot_text_and_does_not_regenerate(workflow, monkeypatch):
    workflow.cfg.update(acceptance_field="wiki")
    workflow.phases["ios"] = "smoke_pending"
    first = workflow.run()
    assert first["status"] == "smoke_pending"
    for key in ("design_material_source", "prd_review_revision", "prd_image_count"):
        first.pop(key, None)
    workflow.row["result"] = json.dumps(first)
    def reject(*args, **kwargs):
        pytest.fail("legacy pinned run must not switch sources or generate new cases")
    monkeypatch.setattr(wiki, "wiki_reference", lambda link: ("wiki", "Story"))
    monkeypatch.setattr(wiki, "read_wiki_material", reject)
    monkeypatch.setattr(generation, "create_design", reject)
    def store(cfg, event, link):
        assert not cfg.get("prd_images")
        return first["design"]["source_id"]
    monkeypatch.setattr(generation, "store_source", store)
    workflow.phases["ios"] = "smoke_passed"
    assert workflow.run()["status"] == "completed"
