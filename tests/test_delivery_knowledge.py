"""Exercise evidence ingestion and reuse using local command, source and design records."""
import json
import time

import pytest

from task_server.services import requirement_command_jobs as jobs, requirement_design as design


@pytest.fixture
def receipt(monkeypatch, tmp_path):
    monkeypatch.setattr(design, "_root", lambda: tmp_path)
    now = int(time.time())
    source = dict(title="分享活动作品", app="demo.app", version="rev", prototypes=[],
                  requirement_ref=dict(source="feishu-project:demo", app_id="demo.app", requirement_id="71", revision="rev"),
                  clauses=[dict(id="P1", text="保存图片成功后显示保存成功提示")])
    sid = design._store("me", source, {})
    draft = dict(cases=[dict(id="C1", title="保存图片", expected="显示保存成功提示", source_refs=["P1"]),
                        dict(id="C2", title="保密", expected="token=PRIVATE_VALUE", source_refs=["P1"])],
                 checks={"draft_complete": True}, coverage={"requirements": [{"source":"P1", "case_ids":["C1"]}]})
    approval = dict(status="completed", title=source["title"], design_node="completed", review_node="completed",
                    material_revision="rev", planning_version_ids=["80"], updated_at=now,
                    design=dict(status="design_completed", source_id=sid, design_id="d"*32),
                    agiletc_url="http://qa-agiletc.gongfudou.com/caseManager/1/44/undefined/0")
    with design._db() as db:
        jobs._schema(db)
        db.execute("INSERT INTO designs VALUES (?,?,?,?,?,?,?,?,?)",
                   ("d"*32, "me", sid, "req", "completed", now, now, json.dumps(draft), None))
        db.execute("INSERT INTO requirement_commands VALUES (?,?,?,?,?,?,?)",
                   ("a"*64, "me", json.dumps(["demo", "demo.app"]), "71", "design_cases",
                    json.dumps(approval), jobs.TERMINAL_DUE))
    return approval


def test_real_command_evidence_is_private_idempotent_and_withdrawable(receipt):
    from task_server.services import delivery_knowledge as knowledge
    for _ in range(2):
        knowledge.capture_command("me", "a"*64)
    page = knowledge.list_items("me", ["demo.app"])
    assert page["total"] == 1
    item, = page["items"]
    assert item["version_id"] == "80" and item["kind"] == "design"
    assert "显示保存成功提示" in item["summary"] and "PRIVATE" not in str(item)
    assert knowledge.list_items("other", ["demo.app"])["total"] == 0
    assert knowledge.list_items("me", ["other.app"])["total"] == 0
    with pytest.raises(design.Missing):
        knowledge.withdraw("other", ["demo.app"], item["id"])
    knowledge.withdraw("me", ["demo.app"], item["id"])
    assert knowledge.retry("me", ["demo.app"])["added"] == 0
    assert not knowledge.list_items("me", ["demo.app"])["items"]


def _update(value):
    with design._db() as db:
        db.execute("UPDATE requirement_commands SET result=? WHERE id=?", (json.dumps(value), "a"*64))


@pytest.mark.parametrize("broken", ["unreviewed", "cross_version", "wrong_app", "missing_source",
                                     "outdated_receipt", "partial", "other_owner", "expiry"])
def test_defensive_indexing_skips_invalid_sources(receipt, broken):
    from task_server.services import delivery_knowledge as knowledge
    if broken == "unreviewed":
        receipt["review_node"] = "pending"
    if broken == "cross_version":
        receipt["planning_version_ids"] = ["81", "82"]
    if broken == "outdated_receipt":
        receipt["material_revision"] = "stale"
    if broken == "expiry":
        receipt["updated_at"] -= knowledge.TTL + 1
    _update(receipt)
    with design._db() as db:
        if broken == "wrong_app":
            db.execute("UPDATE requirement_commands SET config_key=?", (json.dumps(["demo","other.app"]),))
        if broken == "other_owner":
            db.execute("UPDATE designs SET owner='someone-else'")
        if broken == "missing_source":
            db.execute("DELETE FROM sources")
        if broken == "partial":
            draft = json.loads(db.execute("SELECT result FROM designs").fetchone()[0])
            draft["checks"]["partial"] = True
            db.execute("UPDATE designs SET result=?", (json.dumps(draft),))
    assert knowledge.retry("me", ["demo.app", "other.app"])["added"] == 0


def test_expiry_and_missing_original_suppress_generation_and_retrieval(receipt, monkeypatch):
    from task_server.services import delivery_knowledge as knowledge
    knowledge.capture_command("me", "a"*64)
    now = receipt["updated_at"]
    monkeypatch.setattr(knowledge.time, "time", lambda: now + knowledge.TTL + 1)
    assert not knowledge.search("me", "demo.app", "保存图片")
    assert knowledge.list_items("me", ["demo.app"], status="expired")["total"] == 1
    monkeypatch.setattr(knowledge.time, "time", lambda: now)
    with design._db() as db:
        db.execute("DELETE FROM sources")
    page = knowledge.list_items("me", ["demo.app"])
    assert not page["items"] and page["unavailable_count"] == 1


def test_retry_cursor_progresses_then_resets_without_dupes(receipt):
    from task_server.services import delivery_knowledge as knowledge
    with design._db() as db:
        for index in range(40):
            db.execute("INSERT INTO requirement_commands VALUES(?,?,?,?,?,?,?)",
                       (f"{index:064x}","me", json.dumps(["demo","demo.app"]),"72","design_cases",
                        json.dumps({"status":"awaiting_materials"}), 0))
    first = knowledge.retry("me", ["demo.app"])
    assert first["scanned"] == 40 and first["added"] == 0 and first["has_more"]
    assert knowledge.retry("other", ["demo.app"])["scanned"] == 0
    second = knowledge.retry("me", ["demo.app"])
    assert second["scanned"] == second["added"] == 1 and not second["has_more"]
    assert knowledge.retry("me", ["demo.app"])["has_more"]
    assert knowledge.retry("me", ["demo.app"])["added"] == 0


@pytest.mark.parametrize("busy", [False, True])
def test_command_commit_precedes_index_even_if_index_is_busy(receipt, monkeypatch, tmp_path, busy):
    from task_server.services import delivery_knowledge as knowledge
    for key, contents in (("MIDSCENE_REQUIREMENT_COMMAND_POLICY", {"demo":{"71":{"present": True}}}),
                          ("MIDSCENE_FEISHU_REQUIREMENT_CONFIG", {"project_key":"demo","app_id":"demo.app","user_id":"me"})):
        path = tmp_path / key
        path.write_text(json.dumps(contents))
        monkeypatch.setenv(key, str(path))
    monkeypatch.setattr(jobs, "_config", lambda _: None)
    monkeypatch.setattr(jobs, "advance", lambda *_:dict(receipt))
    with design._db() as db:
        db.execute("UPDATE requirement_commands SET result='{}', due=0")
    if busy:
        def broken(*args):
            raise RuntimeError("simulated index outage")
        monkeypatch.setattr(knowledge, "capture_command", broken)
    jobs.tick()
    assert jobs.read("me", "a"*64)["status"] == "completed"
    assert knowledge.list_items("me", ["demo.app"])["total"] == int(not busy)
    assert knowledge.retry("me", ["demo.app"])["added"] == int(busy)


def _qa_receipt(receipt):
    def passed(char):
        return dict(id="uib_"+char*32, status="passed", settled=True, archived=True, finished_ms=17000,
                    passed=2, total=2, devices=["PRIVATE_DEVICE"], executed_titles=["PRIVATE_RAW"])
    return dict(status="qa_completed", feishu_finished_at=1724000000000, feishu_report_submitted=True,
                title=receipt["title"], updated_at=receipt["updated_at"], qa_report={
                    "accepted":True, "requirement_id":"71", "planning_version_id":"80",
                    "platforms":[dict(platform="android", smoke=passed("a"), regression=passed("b"))]})


@pytest.mark.parametrize("error", [None, "archive", "same_batch", "unconfirmed", "failed"])
def test_qa_index_requires_fully_observed_accepted_phases(receipt, error):
    from task_server.services import delivery_knowledge as knowledge
    qa = _qa_receipt(receipt)
    phases = qa["qa_report"]["platforms"][0]
    if error == "archive":
        phases["regression"]["archived"] = False
    if error == "same_batch":
        phases["regression"] = phases["smoke"]
    if error == "unconfirmed":
        qa.pop("feishu_finished_at")
    if error == "failed":
        phases["smoke"]["status"] = "failed"
    _update(qa)
    with design._db() as db:
        db.execute("UPDATE requirement_commands SET intent='qa_report'")
    assert knowledge.capture_command("me", "a"*64) == int(error is None)
    items = knowledge.list_items("me", ["demo.app"])["items"]
    if not error:
        assert items[0]["kind"] == "qa" and "回归 2 条通过" in items[0]["summary"]
        assert "PRIVATE" not in json.dumps(items)


def test_retest_only_indexes_after_feishu_receipt_and_drops_missing_archive(receipt, tmp_path, monkeypatch):
    import sqlite3
    from task_server.services import delivery_knowledge as knowledge, requirement_defect_retest as retest
    from task_server.services import ui_batch_report_service as reports
    batch = "uib_" + "b"*32
    ui = tmp_path / "ui.sqlite"
    monkeypatch.setenv("TASK_UI_EXECUTION_DB", str(ui))
    with sqlite3.connect(ui) as db:
        db.execute("CREATE TABLE batches(ui_batch_id,owner_user_id,app_id)")
        db.execute("CREATE TABLE ui_report_snapshots(ui_batch_id,report_revision,status,snapshot_json)")
        db.execute("INSERT INTO batches VALUES(?,?,?)", (batch,"me","demo.app"))
        db.execute("INSERT INTO ui_report_snapshots VALUES(?,?,?,NULL)", (batch,"c"*64,"ready"))
    report = dict(ui_batch_id=batch, status="ready", report_revision="c"*64,
                  snapshot=dict(ui_batch_id=batch, owner_user_id="me", app_id="demo.app",
                                artifacts=[dict(attempt_id="attempt",kind="png")],
                                attempts=[dict(attempt_id="attempt",status="passed",platform="android",
                                               metadata={"case_name":"活动作品分享"}, expectations=["显示保存成功提示"],
                                               result={"stdout":"PRIVATE_LOG"})]))
    import hashlib
    frozen = json.dumps(report["snapshot"])
    report["report_revision"] = hashlib.sha256(frozen.encode()).hexdigest()
    with sqlite3.connect(ui) as db:
        db.execute("UPDATE ui_report_snapshots SET snapshot_json=?, report_revision=?", (frozen, report["report_revision"]))
    monkeypatch.setattr(reports, "get_ui_batch_report", lambda *_:report)
    state = ["RESOLVED"]
    monkeypatch.setattr(retest, "_state", lambda *_:state[0])
    monkeypatch.setattr(retest, "_keep_evidence", lambda *_: 14)
    monkeypatch.setattr(retest.project, "project_post", lambda *a, **kw:None)
    def run():
        return retest.finish({}, dict(user_id="me",project_key="demo",app_id="demo.app"),
                             {"work_item_type_key":"issue"}, "71",
                             {"defect_close":dict(from_state="RESOLVED",closed_state="CLOSED",transition_id=1)},
                             17, batch, dict(attempt_id="attempt",device_id="PRIVATE_DEVICE"), "s1",
                             "android 2.0.6 Build 12", {})
    assert run()["status"] == "defect_close_unverified"
    assert knowledge.list_items("me", ["demo.app"])["total"] == 0
    monkeypatch.setattr(retest.project, "project_post", lambda *a, **kw:state.__setitem__(0, "CLOSED"))
    verified = run()
    assert verified["status"] == "defect_closed"
    item, = knowledge.list_items("me", ["demo.app"])["items"]
    assert item["source_url"].endswith("&ui_attempt=attempt&report_revision="+report["report_revision"])
    assert item["kind"] == "retest" and "显示保存成功提示" in item["summary"] and "PRIVATE" not in str(item)
    with sqlite3.connect(ui) as db:
        db.execute("UPDATE ui_report_snapshots SET snapshot_json=?", (json.dumps(report["snapshot"]),))
    with design._db() as db:
        db.execute("DELETE FROM delivery_knowledge")
        db.execute("UPDATE requirement_commands SET intent='regress_build'")
    saved = dict(verified, builds=[dict(platform="android", version_name="2.0.6")],
                 build_sequence=12, updated_at=receipt["updated_at"])
    _update({k:v for k,v in saved.items() if k != "verified_retest_attempt"})
    assert knowledge.retry("me", ["demo.app"])["added"] == 0
    _update(saved)
    assert knowledge.retry("me", ["demo.app"])["added"] == 1
    assert knowledge.list_items("me", ["demo.app"])["items"][0]["id"] == item["id"]
    with sqlite3.connect(ui) as db:
        db.execute("UPDATE ui_report_snapshots SET snapshot_json=?", (frozen + ' ',))
    assert knowledge.list_items("me", ["demo.app"])["unavailable_count"] == 1
    with sqlite3.connect(ui) as db:
        db.execute("DELETE FROM ui_report_snapshots")
    assert not knowledge.search("me", "demo.app", "活动作品分享")


def test_generation_uses_only_overlap_and_never_adds_a_material_source(receipt, tmp_path, monkeypatch):
    import os
    from task_server.services import delivery_knowledge as knowledge, requirement_design_model as model
    from task_server.services import requirement_scripts
    knowledge.capture_command("me", "a"*64)
    ref = dict(source="feishu-project:demo", app_id="demo.app", requirement_id="72", revision="rev2")
    source = dict(title="新版分享", app="demo.app", version="rev2", material_scope="description_only",
                  requirement_ref=ref, clauses=[dict(id="P1",text="显示保存成功提示")], prototypes=[])
    assert not knowledge.references("me", dict(source, requirement_ref=dict(ref,source="feishu-project:foreign")))
    assert not knowledge.references("me", dict(source, clauses=[dict(id="P1",text="展示作品封面")]))
    assert not knowledge.references("other", source)
    sid = design._store("me", source, {})
    with design._db() as db:
        db.execute("INSERT INTO designs VALUES (?,?,?,?,?,?,?,?,?)",
                   ("e"*32, "me", sid, "req2", "running", time.time(), None, None, None))
    sent = []
    def generate(model_name, content, *, system_prompt):
        sent.append((content,system_prompt))
        return dict(points=[dict(id="T1",title="成功",expected="提示",refs=["P1"])],
                    cases=[dict(id="C1",title="保存",precondition="有权限",steps=["保存"],expected="成功",
                                point_ids=["T1"],plan=dict(kind="ui",platforms=["web"], evidence="提示",prerequisites=["授权"]))],
                    questions=[]), {}, "id"
    monkeypatch.setattr(model, "_call", generate)
    monkeypatch.setattr(model, "dashscope_text_model", lambda:"test")
    monkeypatch.setattr(design, "authorized", lambda *_:True)
    monkeypatch.setattr(design, "release_heavy_workload_slot", lambda *_:None)
    monkeypatch.setattr(requirement_scripts, "recover_passed_smoke", lambda *_:None)
    design._generate("me","user",sid,"e"*32,os.open(os.devnull, os.O_RDONLY))
    _, completed = design.completed_design("me", sid, "e"*32)
    evidence = completed["result"]["evidence"]
    assert set(evidence["source_manifest"]) == {"P1"}
    assert evidence["delivery_references"][0]["version_id"] == "80"
    assert "review_reminders" in str(sent) and "PRIVATE" not in str(sent)
    assert "分享活动作品" not in str(sent) and "保存图片" not in str(sent)
    assert "agiletc_url" not in str(sent) and "历史" in sent[0][1]


def test_privileged_management_rechecks_scope_and_old_search_still_works_for_viewers(receipt, monkeypatch):
    from unittest.mock import Mock
    from task_server import delivery_knowledge_http as http, practice_knowledge_http as practice
    from task_server.services.operation_attribution import actor_context
    from task_server.services import delivery_knowledge as knowledge
    actor = dict(kind="user", username="person", user_id="me")
    profile = dict(user_id="me", status="active", permissions=["ui.view","platform.configure"], scope={"ui_apps":"*"})
    routes = {}
    def register(path):
        return lambda handler: routes.setdefault(path, handler)
    http.register_routes(register, register)
    practice.register_routes(register, register)
    apps = lambda:[dict(package="demo.app", name="示例应用")]
    monkeypatch.setattr(practice, "PRIMARY_APP_PACKAGE", "demo.app")
    monkeypatch.setattr(practice, "configured_test_applications", apps)
    monkeypatch.setattr(practice, "_search", lambda *a, **kw:dict(status="unknown"))
    monkeypatch.setattr(http.business_line_service, "configured_test_applications", apps)
    monkeypatch.setattr(design.identity, "get_access_profile", lambda _:profile)
    def request(path, body=None, **qs):
        handler = Mock()
        handler._body.return_value = body
        with actor_context(actor):
            routes[path](handler,qs)
        return handler._json.call_args.args
    assert request(http.BASE, page_size="51")[1] == 400
    assert request(http.BASE, owner="someone")[1] == 400
    assert request(http.BASE, app_id="another")[1] == 403
    assert request(http.BASE+"/retry", {"app_id":"another"})[1] == 403
    assert request(http.BASE+"/retry", {"owner":"other"})[1] == 400
    assert request(http.BASE+"/retry", {})[0]["added"] == 1
    response, code = request(http.BASE, page="1", page_size="1", q="保存")
    assert code == 200 and response["total"] == 1 and response["items"][0]["app_id"] == "demo.app"
    identifier = response["items"][0]["id"]
    assert not request(http.BASE, page="2", page_size="1")[0]["items"]
    query = dict(app_id="demo.app",question="保存图片",method="keyword")
    answer = request(practice.BASE+"/search", query)[0]
    assert answer["deliveries"][0]["id"] == identifier and answer["result"]["status"] == "unknown"
    profile.update(permissions=["ui.view"], scope={"ui_apps":["demo.app"]})
    assert request(http.BASE)[1] == 403
    assert request(http.BASE+"/withdraw", {"id":identifier})[1] == 403
    assert request(practice.BASE+"/search", query)[0]["deliveries"] == []
    profile.update(permissions=["ui.view","platform.configure"], scope={"ui_apps":"*"})
    assert request(http.BASE+"/withdraw", {"id":identifier})[0]["status"] == "withdrawn"
    item, = knowledge.list_items("me", ["demo.app"],status="withdrawn")["items"]
    assert not item["summary"] and not item["source_url"]
    assert request(practice.BASE+"/search", query)[0]["deliveries"] == []


def test_reminders_stay_in_their_own_embedded_rule_group(monkeypatch):
    from task_server.services import requirement_design_model as model
    rules = [dict(id="P1-1",source="P1",kind="text",domain="app",text="选择保存图片后显示保存成功提示"),
             dict(id="P1-2",source="P1",kind="text",domain="operations",text="后台查看运营记录")]
    content = [dict(type="text",text=json.dumps(dict(title="分享",app="demo.app",version="v3",
                                                   clauses=[dict(id="P1",text="显示保存成功提示，后台查看运营记录")]))) ]
    requests = []
    def call(_model, blocks, **kwargs):
        requests.append(json.loads(blocks[-1]["text"]))
        return dict(points=[dict(id="T1",refs=["P1"])],
                    cases=[dict(id="C1",point_ids=["T1"])], questions=[]), {}, "id"
    monkeypatch.setattr(model,"_call",call)
    history = [dict(source="P1",excerpt="显示保存成功提示")]
    model._generate_embedded_prd("offline",content,"test",rules,history=history)
    assert requests[0]["review_reminders"] == history and "review_reminders" not in requests[1]
    assert requests[0]["allowed_source_ids"] == requests[1]["allowed_source_ids"] == ["P1"]


def test_equivalent_receipts_do_not_duplicate_or_revive_withdrawn_summaries(receipt):
    from task_server.services import delivery_knowledge as knowledge
    with design._db() as db:
        db.execute("""INSERT INTO requirement_commands SELECT ?,owner,config_key,story,intent,result,due
                      FROM requirement_commands""",("b"*64,))
    assert knowledge.retry("me",["demo.app"])["added"] == 1
    item, = knowledge.list_items("me",["demo.app"])["items"]
    knowledge.withdraw("me",["demo.app"],item["id"])
    assert knowledge.retry("me",["demo.app"])["added"] == 0


def test_filtered_retry_does_not_count_other_apps_and_caps_retention(receipt, monkeypatch):
    from task_server.services import delivery_knowledge as knowledge
    monkeypatch.setattr(knowledge, "MAX_CARDS", 2)
    with design._db() as db:
        for index in range(3):
            qa = _qa_receipt(receipt)
            qa["updated_at"] -= 100-index
            qa["qa_report"]["planning_version_id"] = str(81+index)
            db.execute("INSERT INTO requirement_commands VALUES(?,?,?,?,?,?,?)",
                       (f"{index:064x}","me",json.dumps(["demo","demo.app"]),"71","qa_report",json.dumps(qa),0))
    assert knowledge.retry("me",["other.app"])["scanned"] == 0
    knowledge.retry("me",["demo.app"])
    rows = knowledge.list_items("me",["demo.app"])["items"]
    assert [item["version_id"] for item in rows] == ["80","83"]
    assert knowledge.retry("me",["demo.app"])["added"] == 0


@pytest.mark.parametrize("change", ["coverage", "status", "source", "expectation"])
def test_changed_design_evidence_stops_being_reused(receipt, change):
    from task_server.services import delivery_knowledge as knowledge
    assert knowledge.retry("me", ["demo.app"])["added"] == 1
    assert knowledge.search("me", "demo.app", "保存图片")
    if change == "status":
        receipt["status"] = "design_inputs_changed"
        _update(receipt)
    else:
        with design._db() as db:
            if change == "source":
                meta = json.loads(db.execute("SELECT meta FROM sources").fetchone()[0])
                meta["requirement_ref"]["revision"] = "changed"
                db.execute("UPDATE sources SET meta=?", (json.dumps(meta),))
            else:
                draft = json.loads(db.execute("SELECT result FROM designs").fetchone()[0])
                if change == "coverage":
                    draft["checks"]["partial"] = True
                else:
                    draft["cases"][0]["expected"] = "已移除成功弹窗"
                db.execute("UPDATE designs SET result=?", (json.dumps(draft),))
    assert not knowledge.search("me", "demo.app", "保存图片")
    assert knowledge.list_items("me", ["demo.app"])["unavailable_count"] == 1


@pytest.mark.parametrize('change', ['none','other-platform','skipped','other-version','other-build','duplicate','wrong-device'])
def test_retest_backfill_requires_consistent_evidence_even_with_a_valid_archive(receipt, monkeypatch, tmp_path, change):
    import hashlib
    import sqlite3
    from task_server.services import delivery_knowledge as knowledge
    from task_server.services import requirement_design as design
    bid = "uib_" + "b"*32
    build = dict(platform="android",version_name="2.0.6",version_code="80",build_id="mobile-12")
    attempt = dict(attempt_id="try-2", job_id="job", platform="android", status="passed",
                   result={"business_executed":True}, device_snapshot={"app_versions":[dict(build)]})
    snap = dict(ui_batch_id=bid,owner_user_id="me",app_id="demo.app",selection={"expected_build":dict(build)},
                attempts=[attempt],artifacts=[dict(attempt_id="try-2",kind="png")])
    if change == 'other-platform':
        attempt["platform"] = "ios"
    elif change == 'skipped':
        attempt["result"]["business_executed"] = False
    elif change == 'other-version':
        snap["selection"]["expected_build"]["version_name"] = "2.0.8"
    elif change == 'other-build':
        snap["selection"]["expected_build"]["build_id"] = "mobile-13"
    elif change == 'duplicate':
        snap["attempts"].append(dict(attempt, status="failed"))
    elif change == 'wrong-device':
        attempt["device_snapshot"]["app_versions"][0]["version_code"] = "79"
    raw = json.dumps(snap)
    proof = hashlib.sha256(raw.encode()).hexdigest()
    path = tmp_path/"ui.sqlite"
    monkeypatch.setenv("TASK_UI_EXECUTION_DB",str(path))
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE batches(ui_batch_id,owner_user_id,app_id)")
        db.execute("CREATE TABLE ui_report_snapshots(ui_batch_id,report_revision,status,snapshot_json)")
        db.execute("INSERT INTO batches VALUES(?,?,?)",(bid,"me","demo.app"))
        db.execute("INSERT INTO ui_report_snapshots VALUES(?,?,?,?)",(bid,proof,"ready",raw))
    replay = dict(status="defect_closed",verified_retest_attempt="try-2",issue_id=17,retest_batch=bid,
                  report_revision=proof,build_sequence=12,builds=[build],updated_at=receipt["updated_at"])
    with design._db() as db:
        db.execute("UPDATE requirement_commands SET intent='regress_build',result=?",(json.dumps(replay),))
    result = knowledge.retry("me", ["demo.app"])
    assert result["failed"] == 0
    assert result["added"] == int(change=='none')
    assert knowledge.list_items("me", ["demo.app"])["total"] == int(change=='none')


def test_current_owner_only_live_advice_never_persists_or_scores(receipt, monkeypatch):
    from task_server.services import delivery_knowledge as knowledge, business_line_service
    from task_server.services.operation_attribution import actor_context
    knowledge.capture_command("me", "a"*64)
    actor = dict(kind="user", username="person", user_id="me")
    profile = dict(user_id="me", status="active", permissions=["ui.view", "platform.configure"], scope={"ui_apps":"*"})
    monkeypatch.setattr(design.identity, "get_access_profile", lambda _:profile)
    monkeypatch.setattr(business_line_service, "configured_test_applications", lambda:[dict(package="demo.app", name="Demo")])
    source = dict(title="保存图片", app="demo.app", version="rev2", prototypes=[], confirmed_source_ids=["P2"],
                  requirement_ref=dict(source="feishu-project:demo", app_id="demo.app", requirement_id="72", revision="rev2"),
                  clauses=[dict(id="P1", text="保存图片"), dict(id="P2", text="【补充确认】不显示保存成功提示")])
    sid = design._store("me", source, {})
    value = dict(status="completed", material_revision="rev2", planning_version_ids=["81"],
                 design=dict(source_id=sid), design_sync_coverage={"matched": 0})
    with design._db() as db:
        db.execute("INSERT INTO requirement_commands VALUES (?,?,?,?,?,?,?)",
                   ("b"*64, "me", json.dumps(["demo","demo.app"]), "72", "design_cases",
                    json.dumps(value), jobs.TERMINAL_DUE))
    def read():
        with actor_context(actor):
            return jobs.read("me","b"*64)
    result = read()
    advice = result["design_experience"]
    assert advice["confirmed"] == [dict(source="P2", text="不显示保存成功提示")]
    hit, = advice["suggestions"]
    assert hit["story_id"] == "71" and "跨版本" in hit["applicability"]
    assert "PRIVATE" not in str(result) and result["design_sync_coverage"] == {"matched": 0}
    assert advice["conflicts"][0]["source"] == "P2" and "71" in advice["conflicts"][0]["historical_source"]
    with design._db() as db:
        assert "design_experience" not in db.execute("SELECT result FROM requirement_commands WHERE story='72'").fetchone()[0]
    with design._db() as db:
        db.execute("UPDATE requirement_commands SET result=? WHERE story='72'",
                   (json.dumps(dict(value, status="design_inputs_changed", design_experience=advice)),))
    assert "design_experience" not in read()
    with design._db() as db:
        db.execute("UPDATE requirement_commands SET result=? WHERE story='72'", (json.dumps(value),))
    profile["status"] = "disabled"
    assert "design_experience" not in read()
    profile["status"] = "active"
    item, = knowledge.list_items("me", ["demo.app"])["items"]
    knowledge.withdraw("me", ["demo.app"], item["id"])
    assert read()["design_experience"] == dict(confirmed=advice["confirmed"], suggestions=[], conflicts=[])
    with design._db() as db:
        db.execute("DELETE FROM sources WHERE id=?", (sid,))
    assert "design_experience" not in read()


def test_model_firmware_and_version_disambiguate_business_matches():
    from task_server.services import delivery_knowledge as knowledge
    question = "EP ONE 固件2.0.4 空打检测开关"
    def score(title, version="81"):
        return knowledge._relevance(knowledge._signals(question), dict(title=title, summary="空打检测开关", version=version), "81")
    assert score(question) > score(question, "80")
    assert score(question) > score("EP ONE 固件2.0.3 空打检测开关")
    assert score(question) > score("AD5X 固件2.0.4 空打检测开关")
    assert not knowledge._relevance(knowledge._signals(question), dict(title="EP ONE 固件2.0.4", summary="头像上传", version="81"), "81")


def test_negated_history_never_supplies_generation_fragment(receipt):
    from task_server.services import delivery_knowledge as knowledge
    knowledge.capture_command("me", "a"*64)
    ref = dict(source="feishu-project:demo", app_id="demo.app", requirement_id="72", revision="rev2")
    source = dict(title="新版分享", app="demo.app", requirement_ref=ref,
                  clauses=[dict(id="P1", text="不再显示保存成功提示")])
    assert not knowledge.references("me", source)
    assert knowledge._contradicts("红色常亮", "新固件故障 → 红色慢闪")
    assert knowledge._contradicts("智能守护旧入口移除", "空打检测 → 保留智能守护旧入口")
    assert not knowledge._contradicts("智能守护旧入口移除", "空打检测 → 首页保留空打检测开关")


def test_different_firmware_only_supplies_advisory_context(receipt):
    from task_server.services import delivery_knowledge as knowledge
    ref = dict(source="feishu-project:demo", app_id="demo.app", requirement_id="72", revision="rev2")
    source = dict(app="demo.app", requirement_ref=ref, title="EP ONE 固件2.0.3 新版分享",
                  clauses=[dict(id="P1", text="显示保存成功提示")])
    with design._db() as db:
        draft = json.loads(db.execute("SELECT result FROM designs").fetchone()[0])
        draft["cases"][0]["title"] = "EP ONE 固件2.0.3 保存图片"
        db.execute("UPDATE designs SET result=?", (json.dumps(draft),))
    knowledge.capture_command("me", "a"*64)
    assert knowledge.references("me", source)
    assert not knowledge.references("me", dict(source, title="EP ONE 固件2.0.4 新版分享"))


@pytest.mark.parametrize("tail, supplement", [
    ("不再显示保存成功提示", False), ("禁止再次显示保存成功提示", False),
    ("显示保存成功提示是否可行？", False), ("固件2.0.5 不再显示保存成功提示", False),
    ("不再显示保存成功提示", True), ("是否显示保存成功提示待确认", True),
    ("固件2.0.5", True),
])
def test_long_prd_checks_full_matching_clause_and_all_confirmations(receipt, tail, supplement):
    from task_server.services import delivery_knowledge as knowledge
    knowledge.capture_command("me", "a"*64)
    ref = dict(source="feishu-project:demo", app_id="demo.app", requirement_id="72", revision="rev2")
    source = dict(app="demo.app", requirement_ref=ref, title="分享活动作品",
                  clauses=[dict(id="P1", text="材料"*2100), dict(id="P2", text=tail)])
    if supplement:
        source["clauses"][1]["text"] = "显示保存成功提示"
        source["clauses"].append(dict(id="P3", text="【补充确认】"+tail))
        source["confirmed_source_ids"] = ["P3"]
    assert not knowledge.references("me", source)


@pytest.mark.parametrize("other", [
    "新固件故障时红色慢闪", "适用机型 EP ONE", "适用固件 2.0.4.x", "适用新固件",
])
def test_ordinary_clause_elsewhere_can_invalidate_a_literal_match(other):
    from task_server.services import delivery_knowledge as knowledge
    rule = "故障时红色常亮"
    hit = dict(title="灯语", summary="故障提示 → " + rule)
    source = dict(title="固件灯语", clauses=[dict(id="P1", text=rule), dict(id="P2", text="材料"*2100)])
    assert knowledge._safe_clause(source, hit, rule, []) == source["clauses"][0]
    source["clauses"].append(dict(id="P3", text=other))
    assert not knowledge._safe_clause(source, hit, rule, [])


def test_model_and_firmware_in_separate_paragraphs_must_match_the_origin(receipt):
    from task_server.services import delivery_knowledge as knowledge
    with design._db() as db:
        draft = json.loads(db.execute("SELECT result FROM designs").fetchone()[0])
        draft["cases"][0]["title"] = "EP ONE 固件2.0.3 保存图片"
        db.execute("UPDATE designs SET result=?", (json.dumps(draft),))
    knowledge.capture_command("me", "a"*64)
    ref = dict(source="feishu-project:demo", app_id="demo.app", requirement_id="72", revision="rev2")
    source = dict(app="demo.app", requirement_ref=ref, title="新版分享",
                  clauses=[dict(id="P1", text="EP ONE"), dict(id="P2", text="固件2.0.3"),
                           dict(id="P3", text="显示保存成功提示")])
    assert knowledge.references("me", source)
    for text in ("机型 AD5X", "固件 2.0.5"):
        source["clauses"].append(dict(id="P4", text=text))
        assert not knowledge.references("me", source)
        source["clauses"].pop()
