"""Offline proof checks for questions remaining after a focused re-design."""
from copy import deepcopy
import json
import socket

import pytest

from task_server.services import requirement_design_model as model
from task_server.services import requirement_question_review as qr


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def reject(*args, **kwargs):
        pytest.fail("unexpected external call")
    monkeypatch.setattr(socket.socket, "connect", reject)
    monkeypatch.setattr(model, "_call", reject)


QUESTION = "请确认历史记录最多 10 行是否包含出厂值？"
ACTIVATION = "请确认首次激活成功是否写入记录？"
TIMER = "响应超时未提供具体秒数，超时阈值是多少秒？"


def inputs():
    clauses = [
        dict(id="P1", text="历史记录最多显示 10 行，首行展示出厂值。"),
        dict(id="P2", text="首次激活成功后写入记录。"),
        dict(id="P3", text="响应超时按协议配置的超时阈值判断，超时则显示请求失败。"),
    ]
    doc = dict(title="设备管理", clauses=clauses,
               operator_decisions=["历史记录最多显示 10 行，包含首行出厂值。"])
    rules = [dict(id=item["id"]+"-1", source=item["id"], text=item["text"]) for item in clauses]
    cases = [
        dict(id="C1", point_ids=["A1"], title="历史记录", precondition="已产生多次调整",
             steps=["打开历史记录，核对首行和总行数"], expected="历史记录最多展示 10 行，包含首行出厂值。"),
        dict(id="C2", point_ids=["A2"], title="首次激活", precondition="设备从未激活",
             steps=["完成首次激活，检查新增记录"], expected="首次激活成功后写入记录。"),
        dict(id="C3", point_ids=["A3"], title="响应超时", precondition="读取本版本协议配置的超时阈值 T",
             steps=["分别模拟响应超时阈值前和超过阈值后的请求"], expected="未超时正常响应，响应超时显示请求失败。"),
    ]
    draft = dict(points=[dict(id="A"+str(i), refs=["P"+str(i)]) for i in range(1, 4)],
                 cases=cases, questions=[QUESTION, ACTIVATION, TIMER])
    return doc, rules, draft


def run(monkeypatch, *, material=None, edit=None, budget=2, fail=False, replay=False, missing=False):
    doc, rules, draft = material or inputs()
    content = [dict(type="text", text=model._json(doc))]
    original = deepcopy([content, rules, draft])
    calls = []

    def reply(engine, blocks, *, system_prompt):
        assert model._RUN_BUDGET.get() and engine == "offline" and len(blocks) == 1
        payload = json.loads(blocks[0]["text"])
        assert not set(payload).intersection({"first", "answers", "opinions", "reviews", "previous"})
        calls.append((payload, system_prompt))
        turn = len(calls)
        if fail and turn == 2:
            raise TimeoutError("sensitive telemetry")
        rows = {}
        for q in payload["questions"]:
            n = int(q[1:])
            if n > 3:
                n = 1
            cid = "C"+str(n)
            if cid in payload["cases"]:
                eid, = payload["cases"][cid]["expected"]
                rows[q] = ["prepare" if n == 3 else "answered",
                           ("D1" if n == 1 else f"P{n}.1"), cid, 1, eid]
        if edit:
            edit(turn, rows)
        req = None if missing else "same" if replay else "call"+str(turn)
        return {"reviews": rows}, {"id": "response"+str(turn)}, req

    monkeypatch.setattr(model, "_call", reply)
    result, log = qr.verify_open_questions("offline", content, rules, draft, max_calls=budget)
    assert [content, rules, draft] == original
    assert result is not draft and {**result, "questions": draft["questions"]} == draft
    assert log["calls"] == len(calls) <= budget
    return result["questions"], log, calls


def test_two_separate_readings_bind_original_and_real_case(monkeypatch):
    pending, log, calls = run(monkeypatch)
    assert pending == []
    assert log["resolved"] == ["Q1", "Q2"] and log["pending"] == []
    assert log["preparation"][0]["question"] == TIMER
    assert "本版本协议配置" in log["preparation"][0]["precondition"]
    assert len(calls) == 2 and calls[0][1] != calls[1][1]
    assert set(calls[0][0]["cases"]["C1"]["expected"]).isdisjoint(calls[1][0]["cases"]["C1"]["expected"])
    for entry in log["questions"]:
        a, b = entry["votes"]
        assert a == b and a["evidence"]["quote"] and a["expected"] and a["step"]
    assert log["questions"][0]["votes"][0]["evidence"]["id"] == "D1"
    assert log["questions"][1]["votes"][0]["case"] == "C2"
    assert model._RUN_BUDGET.get() is None


@pytest.mark.parametrize("change", ["wrong_question", "bad_source", "bad_case", "missing_case", "bad_step",
    "bool_step", "extra", "keep", "opposite", "different_kind", "reused_answer", "invented_answer", "source_rule",
    "malformed", "missing_vote", "outage", "missing_request", "replay"])
def test_invalid_or_disagreeing_second_proof_leaves_open(monkeypatch, change):
    def edit(n, rows):
        if n == 2:
            if change == "wrong_question":rows["Q5"] = rows.pop("Q1")
            if change == "bad_source":rows["Q1"][1] = "P99.2"
            if change == "bad_case":rows["Q1"][2] = "C2"
            if change == "missing_case":rows["Q1"][2] = "C77"
            if change == "bad_step":rows["Q1"][3] = 2
            if change == "bool_step":rows["Q1"][3] = True
            if change == "extra":rows["Q1"].append(True)
            if change == "keep":rows["Q1"] = []
            if change == "opposite":rows["Q1"][1] = "P1.1"
            if change == "different_kind":rows["Q1"][0] = "prepare"
            if change == "reused_answer":rows["Q1"][4] = "E1"
            if change == "invented_answer":rows["Q1"][4] = "同意"
            if change == "source_rule":rows["Q1"][1] = "P1-1"
            if change == "malformed":rows["Q1"][0] = {}
            if change == "missing_vote":del rows["Q1"]
    pending, log, _ = run(monkeypatch, edit=edit, fail=change == "outage", replay=change == "replay",
                          missing=change == "missing_request")
    assert QUESTION in pending and "Q1" in log["pending"]
    assert "sensitive telemetry" not in str(log)
    if change in ("extra", "bad_source", "bad_case", "malformed", "different_kind"):
        assert log["resolved"] == ["Q2"]


@pytest.mark.parametrize("change", ["visual", "compound", "compound_condition", "opposing", "missing_product",
    "unknown_parameter", "opposite_case", "wrong_number", "wrong_point", "bad_step", "bad_result", "wrong_claim",
    "unresolved_expected", "unknown_step", "wrong_trigger", "unreferenced", "mismatched_operator", "unknown_timing"])
def test_votes_never_replace_missing_or_conflicting_evidence(monkeypatch, change):
    doc, rules, draft = parts = inputs()
    questions, cases = draft["questions"], draft["cases"]
    target = 0
    if change == "visual":questions[0] = QUESTION + "Figma 颜色未确认。"
    if change == "compound":questions[0] = QUESTION + "删除后能否恢复？"
    if change == "compound_condition":questions[0] = "请确认历史记录是否包含出厂值以及删除后是否允许恢复"
    if change == "opposing":doc["operator_decisions"].append("历史记录最多显示 10 行，不包含首行出厂值。")
    if change == "missing_product":questions[0] = "请确认历史记录删除后是否还能恢复？"
    if change == "unknown_parameter":questions[0] = "请确认历史记录具体保存多少天？"
    if change == "opposite_case":cases[0]["expected"] = "历史记录最多展示 10 行，不包含首行出厂值。"
    if change == "wrong_number":cases[0]["expected"] = "历史记录最多展示 11 行，包含首行出厂值。"
    if change == "wrong_point":draft["points"][0]["refs"] = ["P2"]
    if change == "bad_step":cases[0]["steps"] = ["点击其他页面的分享按钮"]
    if change == "bad_result":cases[0]["expected"] = "符合预期"
    if change == "wrong_claim":cases[0]["expected"] = "历史记录页面能打开。"
    if change == "unresolved_expected":cases[0]["expected"] += "具体是否包含出厂值待确认。"
    if change == "unknown_step":cases[0]["steps"] = []
    if change == "unreferenced":cases[0]["point_ids"] = ["A404"]
    if change == "mismatched_operator":doc["operator_decisions"] = ["每个账户可管理 10 台设备。"]
    if change == "unknown_timing":questions[0] = "历史记录包含出厂值的响应时间是多少秒？"
    if change == "wrong_trigger":
        target = 1
        cases[1]["expected"] = "首次激活失败后写入记录。"
    pending, log, _ = run(monkeypatch, material=parts)
    assert questions[target] in pending


@pytest.mark.parametrize("change", ["no_source", "no_current_config", "concrete_guess", "partial", "changed_result",
                                    "other_detail", "missing_threshold", "untested", "vague", "mixed"])
def test_preparation_is_not_a_way_to_discard_unspecified_business_behavior(monkeypatch, change):
    doc, rules, draft = parts = inputs()
    c = draft["cases"][2]
    if change == "no_source":doc["clauses"][2]["text"] = "响应超时显示请求失败。"
    if change == "no_current_config":c["precondition"] = "收到正常报文"
    if change == "concrete_guess":c["steps"][0] += "，固定为 60 秒"
    if change == "partial":c["steps"][0] = "等待响应超时"
    if change == "changed_result":c["expected"] = "响应超时自动重试"
    if change == "other_detail":draft["questions"][2] = "响应超时的错误码是多少？"
    if change == "missing_threshold":c["precondition"] = "当前版本已经配置"
    if change == "untested":c["steps"][0] = "检查协议配置"
    if change == "vague":c["expected"] = "响应超时结果符合预期"
    if change == "mixed":draft["questions"][2] = "响应超时是多少秒？未响应后是否自动重试？"
    pending, log, _ = run(monkeypatch, material=parts)
    assert draft["questions"][2] in pending and not log["preparation"]


def test_budget_and_no_questions(monkeypatch):
    for n in [0, 1]:
        assert run(monkeypatch, budget=n)[2] == []
    token = model._RUN_BUDGET.set(dict(limit=8, used=7))
    try:
        assert run(monkeypatch)[2] == []
        assert model._RUN_BUDGET.get()["used"] == 7
    finally:
        model._RUN_BUDGET.reset(token)
    doc, rules, draft = parts = inputs()
    draft["questions"] = []
    assert run(monkeypatch, material=parts)[2] == []



@pytest.mark.parametrize('wording', [
    "请确认历史记录是否包含出厂值和其他字段？",
    "请确认历史记录是否包含出厂值及创建时间？",
    "历史记录需要删除权限，请确认默认策略。",
    "请确认历史记录默认显示字段。",
    "请确认历史记录包含出厂值，另外是否保留更新时间。",
    "请确认历史记录是否包含出厂值，需注意图片中展示内容。",
    "请确认历史记录是否包含出厂值？其他字段待定",
    "请确认历史记录是否包含出厂值，是否必须二次确认",
])
def test_partial_answer_for_different_scope_cannot_close_question(monkeypatch, wording):
    doc, rules, draft = parts = inputs()
    draft["questions"][0] = wording
    assert wording in run(monkeypatch, material=parts)[0]


def test_mismatched_trusted_criteria_and_budget_never_spend(monkeypatch):
    token = model._RUN_BUDGET.set(dict(limit=8, used=1, targeted=True, confirmations=[]))
    try:
        pending, log, calls = run(monkeypatch)
        assert pending == [QUESTION, ACTIVATION, TIMER] and not calls and log["error"] == "invalid_material"
    finally:
        model._RUN_BUDGET.reset(token)
    with pytest.raises(ValueError):
        run(monkeypatch, budget=True)


def test_changed_number_or_conflicting_original_still_blocks(monkeypatch):
    doc, rules, draft = parts = inputs()
    draft["cases"][0]["expected"] += "表格实际展示 15 行。"
    assert QUESTION in run(monkeypatch, material=parts)[0]
    doc, rules, draft = parts = inputs()
    doc["clauses"].append(dict(id="P4", text="所有历史记录最多展示 15 行，包含首行出厂值。"))
    assert QUESTION in run(monkeypatch, material=parts)[0]
    doc, rules, draft = parts = inputs()
    doc["clauses"].append(dict(id="P4", text="首次激活成功后不写入记录。"))
    assert ACTIVATION in run(monkeypatch, material=parts)[0]
