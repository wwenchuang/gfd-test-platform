"""Regression tests against platform entrypoints. No external model, account or device."""
import copy
import hashlib
from http.client import IncompleteRead
import json
import pytest

from task_server.services import feishu_development_design as generation
from task_server.services import feishu_prd_first as pilot, feishu_wiki_acceptance as wiki
from task_server.services import requirement_coverage as coverage, requirement_design_model as model
from task_server.services.week1_probe import FIXTURE


def tabular(kind="内嵌电子表格"):
    rows = wiki._table_clauses([["条件", "预期"], ["发放失败", "不扣除积分"]], kind + " · 兑换")
    return "【飞书需求文档】" + rows[0]


def source(path, photo=False, text=None):
    result = dict(title="兑换", app="app", version="3", prototypes=[],
                  clauses=[dict(id="P1",text=text or tabular())])
    if photo:
        png = FIXTURE.read_bytes()
        (path/"card.png").write_bytes(png)
        result["prototypes"] = [dict(id="V1",file="card.png",kind="prd_image",
                                     caption="兑换示例",sha256=hashlib.sha256(png).hexdigest())]
    return result


def draft(refs=("P1",), expected="兑换未完成时，账户余额与操作前一致"):
    return dict(points=[dict(id="T1",title="失败时应保留积分",expected="保持余额",refs=list(refs))],
                cases=[dict(id="C1",point_ids=["T1"],title="发放失败",precondition="测试账号已有积分",
                            steps=["记录账户余额，模拟兑换服务拒绝并刷新余额"],expected=expected,
                            plan=dict(kind="manual",platforms=["unknown"],evidence="前后余额",prerequisites=[]))],
                questions=[])


def inventory(photo=False):
    rules = [dict(id="P1",kind="text",rules=["发放失败不扣除积分"])]
    if photo:
        rules.append(dict(id="V1",kind="ui",rules=["入口可见"]))
    return dict(sources=rules)


def reply(monkeypatch, *answers):
    calls = []
    def fake(name, content, **kwargs):
        calls.append(content)
        value = answers[len(calls)-1]
        if isinstance(value, BaseException):
            raise value
        return copy.deepcopy(value), {}, "test"
    monkeypatch.setattr(model, "_call", fake)
    monkeypatch.setattr(model, "dashscope_text_model", lambda:"offline")
    monkeypatch.setattr(model, "dashscope_vl_model", lambda:"offline")
    return calls


def blockers(result):
    return [g for g in coverage.review_gaps(result) if g['code'] in pilot.QUALITY_GAPS]


@pytest.mark.parametrize('kind', ["文档表格", "内嵌电子表格"])
def test_table_without_image_uses_same_rule_level_audit(monkeypatch, tmp_path, kind):
    calls = reply(monkeypatch, inventory(), draft(), dict(coverage={"P1-1":["C1"]},unsupported={}))
    result = model.generate(source(tmp_path,text=tabular(kind)),tmp_path)
    assert len(calls)==3 and "case_limit" not in str(calls[1])
    assert result["evidence"]["embedded_prd_audit"]["completed"]
    assert not blockers(result)  # 合法改述，无逐字匹配要求。


def test_pilot_does_not_merge_multiple_rows_before_the_inventory():
    lines = [tabular(),tabular().replace("第 2 行","第 3 行").replace("发放失败","取消")]
    assert pilot.split_prd(lines,())==lines


def test_text_document_mentioning_a_table_is_not_treated_as_an_extracted_row(monkeypatch,tmp_path):
    calls = reply(monkeypatch,draft())
    result = model.generate(source(tmp_path,text="兑换说明可见文档表格，发放失败不扣积分。"),tmp_path)
    assert len(calls)==1 and "embedded_prd_audit" not in result["evidence"]


def test_model_cannot_confirm_placeholder_expected_by_echoing_ids(monkeypatch,tmp_path):
    calls = reply(monkeypatch,inventory(True),draft(("P1","V1"),"符合预期。"),
                  dict(coverage={"P1-1":["C1"],"V1-1":["C1"]},unsupported={}), TimeoutError())
    result = model.generate(source(tmp_path,photo=True),tmp_path)
    assert blockers(result) and result["checks"]["partial"]
    assert len(calls)<=4


def test_wrong_source_in_batch_cannot_claim_another_batch(monkeypatch):
    rules = [dict(id="P1-1",source="P1",kind="text",domain="app",text="条件"),
             dict(id="V1-1",source="V1",kind="operations",domain="operations",text="复核")]
    content = [dict(type="text",text=json.dumps(dict(title="t",app="a",version="v",clauses=[])))]
    reply(monkeypatch,draft(["V1"]),draft(["P1"]))
    with pytest.raises(ValueError,match="invalid_refs"):
        model._generate_embedded_prd("offline",content,"",rules)


def test_repair_must_keep_material_questions(monkeypatch,tmp_path):
    initial = draft(("P1","V1"))
    supplemental = draft(("V1",),"兑换入口可见")
    supplemental["cases"][0].update(title="兑换入口",steps=["打开积分页"])
    reply(monkeypatch,inventory(True),initial,dict(coverage={"P1-1":["C1"],"V1-1":[]},unsupported={}),
          supplemental,dict(coverage={"P1-1":["C1"],"V1-1":["RepairC1"]},unsupported={}))
    record = dict(source(tmp_path,photo=True),design_evidence_notes=["待确认发放失败后的原路退款范围"])
    result = model.generate(record,tmp_path)
    assert result["evidence"]["repairs"][-1]["accepted"]
    assert result["questions"] == record["design_evidence_notes"]
    assert any(g["code"]=="expectations_unresolved" for g in coverage.review_gaps(result))


@pytest.mark.parametrize("broken",[TimeoutError("PRIVATE"),{"coverage":{"P1-1":["C1"]}},
                                    {"coverage":{"P1-1":["C1"]},"unsupported":{}}])
def test_audit_outage_or_incomplete_mapping_preserves_draft_and_blocks_approval(monkeypatch,tmp_path,broken):
    reply(monkeypatch,inventory(True),draft(["P1","V1"]),broken)
    result = model.generate(source(tmp_path,photo=True),tmp_path)
    assert len(result["cases"])==1 and result["checks"]["partial"] and blockers(result)
    assert result["evidence"]["embedded_prd_audit"]["completed"] is False
    assert "PRIVATE" not in json.dumps(result["evidence"])


@pytest.mark.parametrize("bad",[{"case_ids":["ghost"]},{"case_ids":["C1"],"source":"V2"}])
def test_readback_rejects_unrelated_ids_even_when_saved_flags_look_complete(bad):
    case = dict(draft()["cases"][0],source_refs=["P1"])
    result = dict(checks=dict(draft_complete=True),cases=[case],
                  coverage=dict(requirements=[dict({"source":"P1","subject":"目标规则"},**bad)]))
    assert blockers(result)


def test_malformed_inventory_produces_a_stable_error(monkeypatch):
    data = inventory()
    data["sources"][0]["kind"] = ["text"]
    reply(monkeypatch,data)
    with pytest.raises(ValueError,match="incomplete_prd_inventory"):
        model._inventory_embedded_prd("offline",[],{"P1":{"kind":"clause"}})


def test_normal_audit_cannot_approve_data_without_steps(monkeypatch,tmp_path):
    bad = draft()
    bad["cases"][0].pop("steps")
    reply(monkeypatch,inventory(),bad)
    with pytest.raises(ValueError,match="invalid_steps"):
        model.generate(source(tmp_path),tmp_path)


def test_audit_backoff_uses_a_new_request_without_overwriting_original(monkeypatch,tmp_path):
    store = generation.requirement_design
    monkeypatch.setattr(store,"_root",lambda:tmp_path/"design")
    monkeypatch.setattr(store,"authorized",lambda *_:True)
    monkeypatch.setattr(store,"acquire_heavy_workload_slot",lambda *a,**k:True)
    monkeypatch.setattr(store,"release_heavy_workload_slot",lambda *_:None)
    from task_server.services import delivery_knowledge,ui_case_draft_service
    monkeypatch.setattr(delivery_knowledge,"references",lambda *_:[])
    monkeypatch.setattr(ui_case_draft_service,"_top3_examples",lambda *_:[])
    calls = reply(monkeypatch,inventory(),draft(),TimeoutError("PRIVATE"),inventory(),draft(),
                  dict(coverage={"P1-1":["C1"]},unsupported={}))
    cfg = dict(user_id="qa",username="tester")
    event = dict(source="feishu-project:test",app_id="app",requirement_id="12",revision="3",
                 title="兑换",acceptance_criteria=[tabular()])
    first=generation.create_design(cfg,event,None)
    assert first["status"]!="design_completed"
    assert generation.create_design(cfg,event,None)["design_id"]==first["design_id"]
    with store._db() as db:
        original=db.execute("SELECT request,result FROM designs WHERE id=?",(first["design_id"],)).fetchone()
        assert original["request"] == generation.design_request(first["source_id"],embedded_review=True)
        assert json.loads(original["result"])["checks"]["partial"]
        # submit_build uses this lookup directly. A private partial draft must not substitute for a reviewed run.
        assert generation.last_design(db,"qa",first["source_id"]) is None
        db.execute("UPDATE designs SET finished=1 WHERE id=?",(first["design_id"],))
    second=generation.create_design(cfg,event,None)
    assert second["status"]=="design_completed" and first["design_id"]!=second["design_id"]
    assert second["source_id"]==first["source_id"] and len(calls)==6
    assert generation.create_design(cfg,event,None)["design_id"]==second["design_id"]
    with store._db() as db:
        assert generation.last_design(db,"qa",second["source_id"])["id"]==second["design_id"]
        assert db.execute("SELECT result FROM designs WHERE id=?",(first["design_id"],)).fetchone()[0]==original["result"]


def test_multiple_generated_batches_are_not_limited_by_an_unrelated_point_count():
    merged=draft()
    for i in range(1,53):
        merged=model._merge_scoped_drafts(merged,draft(),f"B{i}")
    assert len(model._validated_draft(merged,{"P1":{}},limit=None)["points"])==53


def test_identical_approval_flags_cannot_override_a_failed_audit():
    result = dict(cases=[dict(id="C1",source_refs=["P1"])],
                  checks=dict(draft_complete=True,partial=False),
                  coverage=dict(requirements=[dict(source="P1",subject="规则",case_ids=["C1"])]),
                  evidence=dict(embedded_prd_audit=dict(completed=False,rule_count=1)))
    assert blockers(result)


@pytest.mark.parametrize("omit",["P1","V1"])
def test_omitted_material_is_not_counted_as_a_reference(monkeypatch,tmp_path,omit):
    extraction=inventory(True)
    extraction["sources"]=[s for s in extraction["sources"] if s["id"]!=omit]
    calls = reply(monkeypatch,extraction)
    with pytest.raises(ValueError,match="incomplete_prd_inventory"):
        model.generate(source(tmp_path,photo=True),tmp_path)
    assert len(calls)==1


def test_pilot_can_sync_nine_concrete_cases_but_not_an_incomplete_audit(monkeypatch):
    from task_server.services import workbench_design_materials as materials
    cfg=dict(work_item_type_key="story",project_key="test",app_id="app",acceptance_field="wiki")
    rule=dict(figma_field="link",planning_version_id="2",allowed_nodes=["design"],focus="逐项核对")
    policy=dict(aliases=["兑换"],prd_first=rule,agiletc={"case_id":1},required_platforms=[],
                case_link_fields=["cases"],requirement_url="https://example.invalid/story/1")
    link="https://example.invalid/cases"
    item=dict(name="兑换",fields=[dict(field_key="planning_version",field_value=[2]),
                               dict(field_key="cases",field_value=link)],current_nodes=[{"id":"design"}])
    row=dict(owner="qa",story="1",result=json.dumps({"prd_only_revision":"approved"}))
    monkeypatch.setattr(pilot.project,"project_headers",lambda:{})
    monkeypatch.setattr(materials,"document_material",lambda *_:wiki.DocumentMaterial([tabular()],()))
    monkeypatch.setattr(materials,"approval_revision",lambda *a,**k:"approved")
    monkeypatch.setattr(materials,"discover_figma",lambda *a,**k:materials.FigmaDesign(reason="not_found"))
    monkeypatch.setattr(materials,"current_inputs_match",lambda *a,**k:True)
    monkeypatch.setattr(materials,"verify_bound_frames",lambda *a,**k:None)
    monkeypatch.setattr(generation,"create_design",lambda *_:dict(status="design_completed",source_id="s",design_id="d"))
    saved=dict(cases=[dict(draft()["cases"][0],id=f"C{i}",source_refs=["P1"],
                           expected=f"第 {i} 档兑换失败后不扣除积分") for i in range(1,10)],
               checks=dict(draft_complete=True),
               coverage=dict(requirements=[dict(source="P1",subject="核对各档",case_ids=["C1"],audit_rule="P1-1")]),
               evidence=dict(embedded_prd_audit=dict(completed=True,rule_count=1)))
    monkeypatch.setattr(pilot.requirement_design,"completed_design",lambda *_:({},{"result":saved}))
    syncs=[]
    monkeypatch.setattr(pilot,"sync_bound_case",lambda *args:syncs.append(len(args[-1])) or link)
    assert pilot.advance(row,cfg,policy,story_reader=lambda *_:item)["status"]=="prd_only_design_synced"
    saved["evidence"]["embedded_prd_audit"]["completed"]=False
    assert pilot.advance(row,cfg,policy,story_reader=lambda *_:item)["status"]=="prd_design_coverage_pending"
    assert syncs==[9]


@pytest.mark.parametrize("error,code",[
    (TimeoutError("PRIVATE"),"model_timeout"),
    (IncompleteRead(b"PRIVATE"),"model_request_failed"),
])
def test_partial_http_response_and_timeout_are_safe_model_errors(monkeypatch,error,code):
    from unittest.mock import MagicMock
    transport=MagicMock()
    response=transport.open.return_value.__enter__.return_value
    response.read.side_effect=error
    monkeypatch.setattr(model.urllib.request,"build_opener",lambda *_:transport)
    monkeypatch.setattr(model,"dashscope_api_key",lambda:"stub")
    monkeypatch.setattr(model,"dashscope_base_url",lambda:"https://dashscope.aliyuncs.com/compatible-mode/v1")
    with pytest.raises(ValueError,match="^"+code+"$"):
        model._call("offline",[])


def test_old_receipts_remain_readable_for_pinned_builds(monkeypatch,tmp_path):
    store=generation.requirement_design
    monkeypatch.setattr(store,"_root",lambda:tmp_path/"store")
    sid="a"*64
    key=hashlib.sha256(f'development-design/{sid}/requirement-design.zh.v20/embedded-prd-coverage-review-8'.encode()).hexdigest()[:32]
    with store._db() as db:
        db.execute("INSERT INTO designs (id,owner,source,request,status,created,result) VALUES (?,?,?,?,?,?,?)",
                   ("old","qa",sid,key,"completed",1,json.dumps({"cases":[{"id":"C1"}]})))
        assert generation.last_design(db,"qa",sid)["id"]=="old"
        assert generation.last_design(db,"qa",sid,embedded_review=True) is None


def test_old_plain_text_linkage_is_supported_but_wrongly_typed_new_refs_are_not():
    result=dict(cases=[dict(id="C1")],checks=dict(draft_complete=True),
                coverage=dict(requirements=[dict(source="P1",case_ids=["C1"])]))
    assert not blockers(result)
    result["cases"][0]["source_refs"]="P10"
    assert blockers(result)


def test_pending_expectations_never_finish_a_pilot_review(monkeypatch):
    from task_server.services import requirement_command_jobs as jobs, requirement_intake as intake
    finished=[]
    monkeypatch.setattr(jobs,"_finish_node",lambda *_:finished.append("design") or "completed")
    monkeypatch.setattr(jobs,"_finish_review_node",lambda *a,**k:finished.append("review") or dict(status="completed"))
    monkeypatch.setattr(pilot,"_persisted_cases_match",lambda *_:True)
    event=dict(source="feishu-project:test",app_id="app",requirement_id="12",revision="3",
               title="兑换",acceptance_criteria=[tabular()])
    source=dict(title=event["title"],requirement_ref={k:event[k] for k in intake.IDS},figma_refs=[{}])
    policy=dict(design_node_name="测试用例设计",design_node_id="d",agiletc=dict(case_id=123),
                case_link_fields=["c"],prd_first=dict(finish_review_node="r"))
    result=dict(agiletc_url="https://example.invalid/case/123/undefined/0",
                review_gaps=[dict(code="expectations_unresolved",count=1)])
    status=pilot._finish_synced_design({},policy,event,source,result,lambda:{},{},draft()["cases"])
    assert "review" not in finished and status["status"]=="case_review_blocked"


def test_table_path_preserves_mobile_navigation_and_separates_operations(monkeypatch,tmp_path):
    from task_server.services import ui_case_draft_service, requirement_scripts
    monkeypatch.setattr(ui_case_draft_service,"_top3_examples",lambda *_:["approved-style"])
    observed=[]
    listing=inventory()
    listing["sources"][0]["operations_rules"]=["人工核对余额"]
    data=[listing,draft(),draft(),dict(coverage={"P1-1":["C1"],"P1-2":["OpsC1"]},unsupported={})]
    def fake_call(name,content,system_prompt):
        observed.append((str(content),system_prompt))
        return data[len(observed)-1],{},"test"
    monkeypatch.setattr(model,"_call",fake_call)
    monkeypatch.setattr(model,"dashscope_text_model",lambda:"offline")
    result=model.generate(dict(source(tmp_path),requirement_ref={"requirement_id":"17"}),tmp_path)
    assert len(observed)==4 and not blockers(result)
    assert requirement_scripts.INSTRUCTIONS in observed[1][1] and "approved-style" in observed[1][0]
    for content,prompt in (observed[0],observed[2],observed[3]):
        assert "approved-style" not in content and requirement_scripts.INSTRUCTIONS not in prompt
