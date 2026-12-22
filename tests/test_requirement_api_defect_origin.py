"""No Feishu network or real API. Use workbench / original executor / SQLite together."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
import json
import sqlite3
import threading

import pytest

from task_server.services import requirement_api_defects as tickets
from task_server.services.operation_attribution import actor_context, current_actor
from task_server.services.ui_execution_contract import AccessDenied
from test_requirement_api_defects import ACTOR, CASE, RUN, creates, flow, preview, submit
from test_requirement_joint_api_tickets import story, work


def origin(story, *, receipt=None, issue=871):
    original = receipt if receipt is not None else story.command["joint_api"]
    return tickets.read_origin(current_actor(), original, CASE, issue)


def confirm(story):
    code, draft = story.call()
    assert code == 200 and draft["status"] == "ready"
    code, response = story.call("submit", fingerprint=draft["fingerprint"])
    assert code == 200 and response["status"] == "submitted"
    return draft


def test_only_confirmed_issue_can_recover_its_original_failure_without_writing_or_resubmitting(story):
    assert origin(story)["status"] == "unverified"
    assert not story.flow.db.exists() and not story.flow.remote.calls
    first = confirm(story)
    calls = len(story.flow.remote.calls)
    verified = origin(story)
    assert verified["status"] == "verified" and verified["issue_id"] == 871
    proof = verified["origin"]
    assert (proof["story"], proof["version_id"], proof["job_id"]) == ("42", "206", story.ids["id"])
    assert (proof["execution_id"], proof["execution_case_id"]) == (RUN, CASE)
    assert (proof["baseline_id"], proof["case_version_id"], proof["endpoint_id"]) == ("base1", "v1", "e1")
    assert proof["environment_revision_id"] == "env-qa" and proof["source_revision_id"] == "source-1"
    assert proof["material_source_id"] == story.command["design"]["source_id"]
    failed, = proof["failed_assertions"]
    assert failed["scenario_id"] == "balance" and failed["operator"] == "equals"
    assert len(failed["assertion_sha256"]) == 64
    with closing(sqlite3.connect(story.flow.db)) as db:
        stored, = db.execute("SELECT origin FROM api_defect_origins").fetchone()
    assert json.loads(stored) == proof
    for forbidden in ("Bearer", "secret", "token", "hidden", "http", "income",
                      "assertion_actual", "assertion_expected", "build_id", "fix_version", "builds", "description"):
        assert forbidden not in stored
    assert origin(story, issue=872)["status"] == "unverified"
    assert story.call("submit", fingerprint=first["fingerprint"])[1]["issue_id"] == 871
    assert origin(story) == verified and len(story.flow.remote.calls) == calls
    assert len(creates(story.flow)) == len(story.work.dispatch) == 1


def test_unknown_receipt_is_not_original_evidence_until_the_same_issue_is_recovered(story):
    story.flow.remote.alter = {"fields": []}
    first = story.call()[1]
    assert story.call("submit", fingerprint=first["fingerprint"])[1]["status"] == "receipt_unknown"
    assert origin(story)["status"] == "unverified"
    with closing(sqlite3.connect(story.flow.db)) as db:
        assert db.execute("SELECT origin FROM api_defect_origins").fetchone() == (None,)
    story.flow.remote.alter = {}
    assert story.call("submit", fingerprint=first["fingerprint"])[1]["status"] == "submitted"
    assert origin(story)["status"] == "verified" and len(creates(story.flow)) == 1


@pytest.mark.parametrize("edit", ["result", "case", "environment", "build", "payload", "confirmation",
                                  "receipt", "original", "proof_digest", "missing"])
def test_mismatched_or_unavailable_origin_never_becomes_retest_evidence(story, edit):
    confirm(story)
    calls = len(story.flow.remote.calls)
    receipt = deepcopy(story.command["joint_api"])
    updates = {
        "payload": "UPDATE api_defect_origins SET origin='{}'",
        "confirmation": "UPDATE api_defect_confirmations SET verified_issue_id=98",
        "receipt": "UPDATE ui_defect_receipts SET status='receipt_unknown'",
        "proof_digest": "UPDATE api_defect_origins SET proof_sha256='changed'",
        "missing": "DELETE FROM api_defect_origins",
    }
    if edit in updates:
        with closing(sqlite3.connect(story.flow.db, isolation_level=None)) as db:
            db.execute(updates[edit])
    elif edit == "result":
        receipt["api_cases"][0]["scenarios"][0]["assertion_actual"] = 18
    elif edit == "case":
        receipt["api_plan"][0]["case_version_id"] = "v2"
    elif edit == "environment":
        receipt["api_scope"]["environment_revision_id"] = "env-other"
    elif edit == "build":
        receipt["api_target"]["builds"][0]["build_id"] = "other"
    elif edit == "original":
        story.work.evidence["assertions"][-1]["passed"] = False
    denied = origin(story, receipt=receipt)
    assert denied["status"] == "unverified" and denied["reason"] and "origin" not in denied
    assert len(story.flow.remote.calls) == calls and len(story.work.dispatch) == 1


def test_legacy_receipt_is_not_backfilled_or_reposted(story):
    first = confirm(story)
    with closing(sqlite3.connect(story.flow.db, isolation_level=None)) as db:
        db.execute("DROP TABLE api_defect_origins")
    assert origin(story)["status"] == "unverified"
    assert story.call()[1]["issue_id"] == 871
    assert story.call("submit", fingerprint=first["fingerprint"])[1]["issue_id"] == 871
    assert origin(story)["status"] == "unverified" and len(creates(story.flow)) == 1


def test_unscoped_legacy_confirmation_cannot_supply_verified_origin(flow):
    assert submit(flow, preview(flow))["issue_id"] == 871
    assert tickets.read_origin(ACTOR, flow.result, CASE, 871)["status"] == "unverified"


def test_original_failure_read_requires_current_view_permission(story):
    confirm(story)
    story.flow.profile["permissions"].remove("api.view")
    with pytest.raises(AccessDenied):
        origin(story)


def test_concurrent_ticket_recovery_keeps_one_confirmed_origin(story):
    receipt = story.command["joint_api"]
    actor = current_actor()
    first = tickets.preview(actor, receipt, CASE)
    start = threading.Barrier(2)

    def send():
        with actor_context(actor):
            start.wait(timeout=5)
            return tickets.submit(actor, receipt, CASE, first["fingerprint"])

    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = [job.result() for job in [pool.submit(send), pool.submit(send)]]
    assert {item["status"] for item in replies} <= {"submitted", "receipt_unknown"}
    assert origin(story)["status"] == "verified" and len(creates(story.flow)) == 1
    with closing(sqlite3.connect(story.flow.db)) as db:
        assert db.execute("SELECT count(origin) FROM api_defect_origins").fetchone() == (1,)


def test_retry_cannot_replace_pending_original_even_when_ticket_text_did_not_change(story):
    story.flow.remote.alter = {"fields": []}
    first = story.call()[1]
    assert story.call("submit", fingerprint=first["fingerprint"])[1]["status"] == "receipt_unknown"
    calls = len(story.flow.remote.calls)
    changed = deepcopy(story.command["joint_api"])
    changed["api_scope"]["source_revision_id"] = "new-source"
    updated = tickets.preview(current_actor(), changed, CASE)
    assert updated["description"] == first["description"] and updated["fingerprint"] != first["fingerprint"]
    for draft in (first, updated):
        with pytest.raises(ValueError, match="defect_report_changed"):
            tickets.submit(current_actor(), changed, CASE, draft["fingerprint"])
    assert len(story.flow.remote.calls) == calls and len(creates(story.flow)) == 1
    story.flow.remote.alter = {}
    assert story.call("submit", fingerprint=first["fingerprint"])[1]["status"] == "submitted"
    assert origin(story)["origin"]["source_revision_id"] == "source-1"


def test_interrupted_local_confirmation_rolls_back_and_recovers_without_second_delivery(story):
    story.flow.remote.alter = {"fields": []}
    first = story.call()[1]
    assert story.call("submit", fingerprint=first["fingerprint"])[1]["status"] == "receipt_unknown"
    story.flow.remote.alter = {}
    with closing(sqlite3.connect(story.flow.db, isolation_level=None)) as db:
        db.execute("""CREATE TRIGGER interrupt_origin BEFORE UPDATE OF origin ON api_defect_origins
                   BEGIN SELECT RAISE(ABORT, 'simulated local failure'); END""")
        assert story.call("submit", fingerprint=first["fingerprint"])[1]["status"] == "unavailable"
        assert db.execute("SELECT verified_issue_id FROM api_defect_confirmations").fetchone() == (None,)
        assert origin(story)["status"] == "unverified"
        db.execute("DROP TRIGGER interrupt_origin")
    assert story.call("submit", fingerprint=first["fingerprint"])[1]["status"] == "submitted"
    assert origin(story)["status"] == "verified" and len(creates(story.flow)) == 1


def test_orphaned_historical_receipt_is_not_upgraded_from_new_request(story):
    first = confirm(story)
    with closing(sqlite3.connect(story.flow.db, isolation_level=None)) as db:
        db.execute("DROP TABLE api_defect_origins")
        db.execute("DELETE FROM api_defect_confirmations")
    assert story.call("submit", fingerprint=first["fingerprint"])[1]["status"] == "submitted"
    assert len(creates(story.flow)) == 1
    assert origin(story)["status"] == "unverified"
