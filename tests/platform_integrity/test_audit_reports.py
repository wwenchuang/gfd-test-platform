"""Offline regressions. Put the project root and its tests/ on PYTHONPATH.

Use the product's existing isolated SQLite and identity fixtures. No device, site,
live account, Feishu client or browser is needed.
"""
from contextlib import closing
import json
import sqlite3

import pytest

from test_delivery_knowledge import receipt
from test_review_report_evidence import CFG, SCOPE, batch
from test_visual_regression import env, picture
from task_server.services import (
    delivery_knowledge as knowledge, my_test_versions as versions,
    operation_attribution as actors, requirement_design as design,
    requirement_qa_report as qa, ui_batch_report_service as reports,
    ui_execution_service as execution, ui_report_presentation as presentation,
    visual_regression_worker as worker,
)

WHY = "环境预检阻塞：当前界面不属于目标应用。业务冒烟未执行。"


def test_ready_flag_without_snapshot_does_not_publish_ready_report(env):
    bid = env.add(1, picture())
    report = reports.get_ui_batch_report(actors.current_actor(), bid)
    assert not report.get("snapshot") and not report.get("report_revision")
    assert report["status"] != "ready", report


def test_missing_archive_cannot_approve_android_release(env):
    smoke, regression = env.add(1, picture()), env.add(2, picture())
    with closing(reports._connect()) as db, db:
        db.execute("UPDATE batches SET selection_json=?", (json.dumps(batch(smoke)["selection"]),))
        assert db.execute("SELECT count(*) FROM ui_report_snapshots").fetchone()[0] == 0
    runs = [(SCOPE, "passed", smoke, regression, True)]
    result = qa.summarize(CFG, "u", "7", "102", ["android"], runs, {},
                          lambda bid: execution.get_ui_batch(actors.current_actor(), bid))
    assert not result["accepted"], result
    phases = result["platforms"][0]
    assert not any(phases[name].get("archived") for name in ("smoke", "regression"))


def preflight():
    return dict(status="failed", case_id="first", job_id="job", platform="ios",
                started_ns=123, steps=[], result={"stderr": WHY})


def test_legacy_ios_environment_block_is_not_a_product_failure():
    evidence = dict(status="failed", case_attempts=[preflight()])
    assert versions.batch_outcome(evidence) == "preflight_blocked"


def test_legacy_ios_environment_block_does_not_count_as_executed():
    evidence = dict(snapshots=[dict(case_id="first", case_name="首屏展示")])
    counts, _, _, titles = qa._case_evidence(evidence, [preflight()])
    assert (counts["blocked"], counts["failed"], titles) == (1, 0, [])


@pytest.mark.parametrize("status,fields", [
    pytest.param("failed", {"result": {"stderr": WHY}}, id="legacy-stderr"),
    pytest.param("failed", {"result": {"business_executed": False}}, id="business-skipped"),
    pytest.param("failed", {"block_code": "fixture_preflight"}, id="fixture-preflight"),
    pytest.param("passed", {"result": {"business_executed": False}}, id="contradictory-success"),
])
def test_export_does_not_count_a_guard_as_a_business_attempt(status, fields):
    attempt = dict(case_id="first", started_ns=123, platform="ios", status=status, steps=[], **fields)
    view = presentation.build_presentation(dict(attempts=[attempt]))
    exported = presentation.render_markdown(view)
    assert (view["executed_cases"], view["failed_count"], view["passed_count"]) == (0, 0, 0), exported
    assert view["conclusion_status"] not in {"passed", "failed"}
    assert "已执行 1 条" not in exported


@pytest.fixture
def ios_guard(env):
    env.approve(env.shot(1, platform="ios"))
    env.add(2, picture(), platform="ios", status="failed")
    with closing(reports._connect()) as db, db:
        db.execute("UPDATE case_attempts SET result_json=? WHERE attempt_id='a2'",
                   (json.dumps({"stderr": WHY}),))
    return env


def test_skipped_step_is_not_a_visual_candidate(ios_guard):
    shots = ios_guard.call()["candidates"]
    assert [s["attempt_id"] for s in shots] == ["a1"]


def test_skipped_step_cannot_produce_a_visual_match(ios_guard):
    worker.run_once()
    results = ios_guard.call()["results"]
    assert not any(r["shot"]["attempt_id"] == "a2" and r["status"] == "matched" for r in results)


@pytest.mark.parametrize("platform,executed", [
    pytest.param("ios", True, id="mismatched-platform"),
    pytest.param("android", False, id="no-business-execution"),
])
def test_retest_backfill_rejects_conflicting_evidence(receipt, monkeypatch, tmp_path, platform, executed):
    bid, revision = "uib_" + "b" * 32, "c" * 64
    attempt = dict(attempt_id="a1", platform=platform, status="passed", job_id="job",
                   result={"business_executed": executed})
    snap = dict(ui_batch_id=bid, owner_user_id="me", app_id="demo.app", attempts=[attempt],
                artifacts=[dict(attempt_id="a1", kind="png")])
    path = tmp_path / "ui.sqlite"
    monkeypatch.setenv("TASK_UI_EXECUTION_DB", str(path))
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE batches(ui_batch_id,owner_user_id,app_id)")
        db.execute("CREATE TABLE ui_report_snapshots(ui_batch_id,report_revision,status,snapshot_json)")
        db.execute("INSERT INTO batches VALUES(?,?,?)", (bid, "me", "demo.app"))
        db.execute("INSERT INTO ui_report_snapshots VALUES(?,?,?,?)", (bid, revision, "ready", json.dumps(snap)))
    replay = dict(status="defect_closed", verified_retest_attempt="a1", issue_id=17,
                  retest_batch=bid, report_revision=revision, build_sequence=12,
                  builds=[dict(platform="android", version_name="2.0.6")], updated_at=receipt["updated_at"])
    with design._db() as db:
        db.execute("UPDATE requirement_commands SET intent='regress_build',result=?", (json.dumps(replay),))
    result = knowledge.retry("me", ["demo.app"])
    assert result["added"] == 0 and result["failed"] == 0, result
    assert not knowledge.list_items("me", ["demo.app"])["items"]
