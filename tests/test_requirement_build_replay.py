import sqlite3

from task_server.services import feishu_build_plan, mobile_build_groups, mobile_release_replay, requirement_build_replay


def test_exact_run_requires_notice_and_fresh_overlay_scope(tmp_path, monkeypatch):
    path = tmp_path / "receipts.sqlite3"
    monkeypatch.setattr(mobile_build_groups, "DATABASE", path)
    cfg = dict(project_key="p", user_id="qa", app_id="app",
               generated_targets={"android": dict(device_id="phone", runner_id="runner")})
    build = dict(platform="android", package="app", build_id="om_message", environment="qa",
                 version_name="2.0.6", version_code="60")
    design = {"result": {"cases": [{"id": "C1", "scripts": {"android": {"ready": True, "revision": "a"*64,
                                      "yaml_content": "tasks: []"}}, "title": "检查列表", "expected": "可见"}]}}
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE mobile_build_notices(message_id,platform,version,code,build,url)")
        db.execute("CREATE TABLE mobile_notice_details(message_id,platform,edition)")
        db.execute("INSERT INTO mobile_build_notices VALUES(?,?,?,?,?,?)",
                   ("om_message", "android", "2.0.6", "60", "524", "https://www.pgyer.com/sample"))
        db.execute("INSERT INTO mobile_notice_details VALUES(?,?,?)", ("om_message", "android", "phone"))
    cached = {}
    monkeypatch.setattr(feishu_build_plan, "freeze_script_plan",
                        lambda owner, app, rev, create: cached.setdefault(rev, create(None)))

    def prepare(sequence):
        return requirement_build_replay.prepare(cfg, {"requirement_id": "7"}, "b"*64, design, build, sequence, ["9"])

    assert prepare(525)["status"] == "specified_build_download_unverified"
    prepared = prepare(524)
    assert prepared["status"] == "ready"
    revision, = cached
    entry, = cached[revision]["assets"].values()
    assert entry["design_case"] == "overlay-smoke"
    batch = {"owner_user_id": "qa", "selection": {"expected_build": build}}
    target = {"platform": "android", "device_id": "phone", "runner_id": "runner",
              "target_resolution": {"target_package": "app"}}
    assert mobile_release_replay.install_delivery(batch, target, {"metadata": entry})["release_install"]["build"] == "524"
