"""Read-only progress must not replace missing execution evidence with a green status."""
from contextlib import nullcontext

import pytest

from task_server.services import my_test_versions as versions, requirement_progress as progress
from task_server.services import business_line_service, requirement_intake


A, B, C = ("uib_" + char * 32 for char in "abc")
CONTEXT = dict(stage="qa", configured=True, version="v", required_platforms=["ios", "android"])
PACKAGES = {"app": {"android": "apk", "ios": "ipa"}, "other": {"ios": "other-ipa"}}
BUILD = dict(platform="ios", package="ipa", version_name="2.0.8", version_code="84", build_id="notice")


def command(*ids):
    return dict(app_id="app", planning_version_ids=["v"], builds=[BUILD], status="completed",
                smoke=[dict(batches=[dict(platform="ios", ui_batch_id=i) for i in ids])])


def release(smoke=A):
    scope = dict(platform="ios", package="ipa", version="2.0.8", code="84", message_id="notice",
                 requirement_id="s", proof=dict(project_key="p", planning_version_ids=["v"]))
    return scope, "passed", smoke, None, True


def load(monkeypatch, *, commands=None, rows=(), valid=True):
    def batch(actor, allowed, batch_id, platform, build):
        if valid and allowed == {"app"}:
            return dict(id=batch_id, status="passed", settled=True, archived=True)

    monkeypatch.setattr(versions, "_batch", batch)
    return versions._runs({"user_id": "me"}, rows, "p", set(PACKAGES), PACKAGES, "s", "v", commands or {})


@pytest.mark.parametrize("package", ["other-ipa", "apk"])
def test_same_project_app_or_platform_package_mismatch_is_excluded(monkeypatch, package):
    receipt = command(A)
    receipt["builds"] = [dict(BUILD, package=package)]
    row = release()
    row[0]["package"] = package
    result = load(monkeypatch, rows=[row], commands={"run_tests": receipt})
    assert not any(r["batches"] or r["status"] == "passed" for r in result)


def test_duplicate_build_is_not_allowed_to_hide_distinct_script_attempt(monkeypatch):
    runs = load(monkeypatch, rows=[release()], commands={"run_tests": command(A), "regress_build": command(B)})
    assert [r["batches"]["smoke"]["id"] for r in runs] == [A, B]
    assert progress.next_steps(CONTEXT, runs, None) == [dict(kind="verify_build")]


@pytest.mark.parametrize("conflict", ["ids", "context", "permission"])
def test_ambiguous_or_non_readable_batches_are_not_success(monkeypatch, conflict):
    cmd = command(A, B) if conflict == "ids" else command(A)
    if conflict == "context":
        cmd["smoke"][0]["build_context"] = {"build_id": "wrong"}
    row, = load(monkeypatch, commands={"run_tests": cmd}, valid=conflict != "permission")
    assert row["status"] == "unverified"
    assert row["unverified"] == ["smoke"]
    assert not row["batches"]
    assert progress.next_steps(CONTEXT, [row], None) == [dict(kind="verify_build")]


def outcome(platform, *phases, version="2.0.8"):
    return dict(platform=platform, version=version,
                batches={phase: dict(id=i, status="passed", settled=True, archived=True)
                         for i, phase in zip((A, B), phases)})


def test_unexecuted_platform_and_phase_are_individually_visible():
    rows = [outcome("ios", "smoke")]
    assert progress.next_steps(CONTEXT, rows, None) == [
        dict(kind="verify_coverage", platform="ios", phase="regression"),
        dict(kind="verify_coverage", platform="android", phase="smoke"),
        dict(kind="verify_coverage", platform="android", phase="regression"),
    ]
    assert progress.next_steps(dict(CONTEXT, stage="smoke", required_platforms=["ios"]), rows, None) == [
        dict(kind="review_smoke")]


def test_archive_and_execution_must_both_be_confirmed():
    rows = [outcome(p, "smoke", "regression") for p in CONTEXT["required_platforms"]]
    assert progress.next_steps(CONTEXT, rows, None) == [dict(kind="report_ready")]
    batch = rows[0]["batches"]["regression"]
    batch["archived"] = False
    assert progress.next_steps(CONTEXT, rows, None) == [
        dict(kind="awaiting_report", platform="ios", phase="regression", batch_id=B)]
    batch["settled"] = False
    assert progress.next_steps(CONTEXT, rows, None)[0]["kind"] == "check_execution"


def test_cannot_merge_two_different_mobile_versions():
    rows = [outcome("ios", "smoke", "regression"), outcome("android", "smoke", "regression", version="2.0.7")]
    assert progress.next_steps(CONTEXT, rows, None) == [dict(kind="verify_build")]


def test_lifecycle_version_scope_rejects_conflicting_nested_version():
    scope = dict(full_lifecycle=True, lifecycle_execution=command(A))
    assert versions._command_version(scope) == "v"
    assert versions._command_version(dict(scope, selection={"planning_version_id": "other"})) is False


def test_read_uses_only_versioned_full_lifecycle_report_and_configured_scope(monkeypatch):
    result = dict(progress=dict(stage="qa", configured=True, version="v"),
                  project="p", requirement_id="s", app_id="app")
    policy = dict(required_platforms=["ios"])
    receipt = dict(id="l", full_lifecycle=True, status="qa_completed", qa_report={"planning_version_id": "v"})
    source = {("p", "s"): {"v": {"design_cases": receipt}}}
    monkeypatch.setattr(progress, "require_ui_actor", lambda *args, **kw: {"user_id": "me"})
    monkeypatch.setattr(business_line_service, "configured_test_application", lambda _: {})
    monkeypatch.setattr(requirement_intake, "_db", lambda: nullcontext(None))
    monkeypatch.setattr(versions, "_receipts", lambda *args, **kwargs: ({}, source))
    monkeypatch.setattr(versions, "_release_rows", lambda _: [])

    def read():
        return progress.read({}, result, [], policy, preview_materials=lambda *_: [])

    assert read()["required_platforms"] == ["ios"]
    assert read()["next_steps"] == [dict(kind="qa_finished")]
    receipt.update(full_lifecycle=False)
    assert read()["report"] is None
    receipt.update(full_lifecycle=True, qa_report={"planning_version_id": "other"})
    assert read()["report"] is None


def test_explicit_scoped_packages_override_mappings_and_conflicting_rules_cannot_match():
    configs = [dict(project_key="p", app_id="app", qa_packages={"ios": "ipa"}),
               dict(project_key="other", app_id="app", qa_packages={"ios": "unrelated"})]
    lookup = lambda app: {"platform_mappings": {"ios": "old-ipa"}}
    assert versions.package_bindings(configs, "p", {"app"}, lookup=lookup) == {
        "app": {"ios": "ipa", "android": "app"}}
    configs.append(dict(project_key="p", app_id="app", qa_packages={"ios": "conflict"}))
    assert versions.package_bindings(configs, "p", {"app"}, lookup=lookup) == {"app": {"android": "app"}}


def test_unreadable_release_cannot_claim_status_from_stale_summary(monkeypatch):
    row, = load(monkeypatch, rows=[release()], valid=False)
    assert row["status"] == "unverified" and not row["batches"]


def test_non_required_platform_history_does_not_reopen_single_platform_work():
    rows = [outcome("ios", "smoke", "regression"), outcome("android", "smoke", version="old")]
    rows[1]["batches"]["smoke"]["status"] = "failed"
    assert progress.next_steps(dict(CONTEXT, required_platforms=["ios"]), rows, None) == [dict(kind="report_ready")]
