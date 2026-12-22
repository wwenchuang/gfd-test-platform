"""Synthetic model receipts only. No use of live services or business data."""
import base64
from copy import deepcopy
from io import BytesIO
import json
import socket

from PIL import Image
import pytest

from task_server.services import requirement_clarification_proof as proof
from task_server.services import requirement_design_model as model


def image(color="white"):
    buf = BytesIO()
    Image.new("RGB", (32, 24), color).save(buf, format="PNG")
    return {"type": "image_url", "image_url": {"url": "data:image/png;base64,"+base64.b64encode(buf.getvalue()).decode()}}


def materials():
    clauses = [
        dict(id="P1", text="新版按当前版本协议发送握手指令。"),
        dict(id="P2", text="超过约定时间未收到回执时提示请求超时。"),
        dict(id="P3", text="【PRD 文档表格 · 校准 第 1 行】差值｜调整后数值减上次值｜按差值更新列表"),
        dict(id="P4", text="首次连接成功后保存记录。"),
    ]
    display = dict(field="步长", unit="mm", values=["1", "0.5", "0.2"])
    group = dict(positions=[dict(id="V1"), dict(id="V2")], checked_display=display)
    doc = dict(title="测试需求", clauses=clauses, operator_decisions=["最多三项包含初始条目。"],
               visual_consistency={"groups":[group]})
    rules = [dict(id=c["id"]+"-1", source=c["id"], text=c["text"]) for c in clauses]
    for key, txt in [
        ("V1-1","步长有 1、0.5、0.2 mm"),
        ("V2-1","步长有 1、0.5、0.02 mm，图中疑似 0.2"),
        ("V2-2","差值列展示调整后的差值"),
        ("V2-3","列表显示初始条目")]:
        rules.append(dict(id=key, source=key[:2], text=txt))
    questions = ["P1-1 未提供握手指令的协议定义，如何核实？", "P2-1 没写回执超时的具体时长。",
                 "V2-1 提取的步长和图示数字不同，显示值有误？", "V2-2 当前批次没有差值计算，如何验收？",
                 "P4-1 首次连接成功是否保存记录？", "V2-3 初始条目不存在时要隐藏整个列表吗？"]
    points, cases = [], []
    for i,(refs, setup, step, expect) in enumerate([
        (["P1"],"取得当前版本协议中的握手指令定义", "建立新版连接并抓取握手指令", "握手指令与当前版本协议一致"),
        (["P2"],"读取本版本配置的回执等待时间", "在约定时间前后分别模拟回执", "正常回执成功，超过约定时间未收到回执时提示请求超时"),
        (["V2"],"设备已连接", "检查步长一栏的选项", "步长选项依次为 1、0.5、0.2 mm"),
        (["P3"],"已知上次值和调整后数值", "在列表检查调整后的差值", "列表差值为调整后数值减上次值"),
        (["P4"],"新设备","完成首次连接并查看记录","首次连接成功后保存记录"),
        (["V2"],"初始条目存在","查看初始条目","列表显示初始条目"),
    ],1):
        points.append(dict(id="A"+str(i), refs=refs))
        cases.append(dict(id="C"+str(i), title=expect, point_ids=["A"+str(i)], precondition=setup, steps=[step], expected=expect))
    return doc, rules, dict(points=points, cases=cases, questions=questions)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def deny(*args, **kwargs):
        pytest.fail("unexpected external call")
    monkeypatch.setattr(socket.socket, "connect", deny)
    monkeypatch.setattr(model, "_call", deny)


def run(monkeypatch, *, scene=None, edit=None, calls=2, replay=False, image2=None, outage=False):
    doc, rules, draft = scene or materials()
    content = [dict(type="text",text=model._json(doc))]
    for i,pic in enumerate([image(),image2 or image()],1):
        content += [dict(type="text",text=model._json(dict(id=f"V{i}",kind="prd_image",caption="图示"))),pic]
    initial = deepcopy((content,rules,draft))
    seen = []
    def respond(engine,blocks,*,system_prompt):
        payload = json.loads(blocks[-1]["text"])
        seen.append((blocks, payload, system_prompt))
        k = len(seen)
        if outage and k==2:
            raise TimeoutError("never log private detail")
        assert "checked_display" not in str(payload) and not set(payload) & {"votes","previous","answers"}
        transcribe = ["步长","mm"] + (["1","0.5","0.2"] if k==1 else ["0.2","0.5","1"])
        choices = [
            ("prepare",["P1-1"],["P1.1"],"取得当前版本协议中的握手指令定义"),
            ("prepare",["P2-1"],["P2.1"],"读取本版本配置的回执等待时间"),
            ("display",["V2-1"],[],transcribe),
            ("cross",["V2-2","P3-1"],["P3.1"],"调整后数值减上次值"),
            ("answered",["P4-1"],["P4.1"],"首次连接成功后保存记录"),
            ("answered",["V2-3"],["P4.1"],"首次连接成功后保存记录")]
        reviews={}
        for i,(verdict,ids,refs,detail) in enumerate(choices,1):
            cid="C"+str(i)
            if cid not in payload["cases"] or "Q"+str(i) not in payload["questions"]:
                continue
            expected, = payload["cases"][cid]["expected"]
            reviews["Q"+str(i)] = [verdict,ids,refs,cid,1,expected,detail]
        if edit:edit(k,reviews)
        return {"reviews":reviews},{"id":"res"+str(k)},"same" if replay else "req"+str(k)
    monkeypatch.setattr(model,"_call",respond)
    result,log=proof.resolve("offline",content,rules,draft,max_calls=calls)
    assert (content,rules,draft)==initial
    assert {**result,"questions":draft["questions"]}==draft and result is not draft
    assert log["calls"]==len(seen)<=calls
    return result,log,seen


def test_receipts_are_replayable_and_no_business_assertion_changes(monkeypatch):
    result,log,seen = run(monkeypatch)
    assert result["questions"]==[materials()[2]["questions"][-1]]
    assert log["resolved"]==["Q3","Q4","Q5"] and log["pending"]==["Q6"]
    assert [row["id"] for row in log["preparation"]]==["Q1","Q2"]
    assert seen[0][2]!=seen[1][2] and len(seen)==2 and model._RUN_BUDGET.get() is None
    assert all(any(b["type"]=="image_url" for b in blocks) for blocks,*_ in seen)
    for item in log["questions"][:5]:
        one,two=item["votes"]
        assert one==two and one["steps"] and one["expected"] and one["rules"][0]["text"]
    assert log["questions"][3]["votes"][0]["evidence"][0]["quote"]==materials()[0]["clauses"][2]["text"]
    assert "base64" not in json.dumps(log)


@pytest.mark.parametrize("kind",["bad_ref","no_rule","unknown_rule","invalid_step","bad_case","different_result",
    "wrong_detail","extra","foreign","disagree","replayed","service_down","status_override","wrong_question","malformed"])
def test_no_acceptance_from_a_mistaken_or_non_independent_vote(monkeypatch,kind):
    def change(k,rows):
        if k==2:
            row=rows["Q5"]
            if kind=="bad_ref":row[2]=["P404"]
            if kind=="no_rule":row[1]=[]
            if kind=="unknown_rule":row[1]=["P4-99"]
            if kind=="invalid_step":row[4]=True
            if kind=="bad_case":row[3]="Z"
            if kind=="different_result":row[5]="E5"
            if kind=="wrong_detail":row[6]="杜撰的答案"
            if kind=="extra":row.append(True)
            if kind=="foreign":row[2]=["P3.1"]
            if kind=="disagree":rows["Q5"]=[]
            if kind=="status_override":rows["score"]=100
            if kind=="wrong_question":row[1]=["P1-1"]
            if kind=="malformed":row[2]=[{}]
    result,log,_=run(monkeypatch,edit=change,replay=kind=="replayed",outage=kind=="service_down")
    assert "Q5" in log["pending"] and "never log" not in str(log)


@pytest.mark.parametrize("kind",["no_double_read","swapped","no_image","wrong_order","wrong_unit","wrong_expected",
                                "only_one","different_title","other_source","contrary","unattached","future_behavior"])
def test_display_needs_original_matching_pixels_and_two_matching_transcriptions(monkeypatch,kind):
    scene=doc,rules,draft=materials()
    group=doc["visual_consistency"]["groups"][0]
    picture=None
    if kind=="no_double_read":group.pop("checked_display")
    if kind=="swapped":picture=image("black")
    if kind=="no_image":picture={"type":"image_url","image_url":{"url":"data:image/png;base64,AA=="}}
    if kind=="wrong_expected":draft["cases"][2]["expected"]="步长为 1、0.5、0.02 mm"
    if kind=="only_one":group["positions"].pop()
    if kind=="other_source":draft["points"][2]["refs"]=["P4"]
    if kind=="contrary":doc["clauses"].append(dict(id="P5",text="步长为 1、0.5、0.02 mm。"))
    if kind=="future_behavior":draft["questions"][2]="V2-1 选择步长后是否自动重连？"
    def edit(k,rows):
        if k==2 and "Q3" in rows:
            item=rows["Q3"]
            if kind=="wrong_order":item[6][2:]=["1","0.5","0.2"]
            if kind=="wrong_unit":item[6][1]="cm"
            if kind=="different_title":item[6][0]="其他参数"
            if kind=="unattached":item[1]=["V1-1"]
    _,log,_=run(monkeypatch,scene=scene,edit=edit,image2=picture)
    assert "Q3" in log["pending"]


@pytest.mark.parametrize("kind",["missing_preparation","unknown_setting","different_setup","made_up_seconds","outcome",
    "bad_cross","missing_other_rule","wrong_scope","wrong_quote","contradiction","compound","wrong_prediction"])
def test_false_preparation_and_cross_batch_guesses_remain_pending(monkeypatch,kind):
    scene=doc,rules,draft=materials()
    key="Q2"
    if kind=="missing_preparation":draft["cases"][1]["precondition"]="已登录"
    if kind=="unknown_setting":draft["questions"][1]="P2-1 超时后是否应自动重试？"
    if kind=="made_up_seconds":draft["cases"][1]["expected"]+="，超时时长为固定 8 秒"
    if kind=="outcome":draft["cases"][1]["expected"]="超过约定时间后回执直接标记为成功"
    if kind in {"bad_cross","missing_other_rule","wrong_scope","wrong_quote"}:key="Q4"
    if kind=="wrong_scope":draft["points"][3]["refs"]=["P1"]
    if kind in {"contradiction","compound","wrong_prediction"}:key="Q5"
    if kind=="contradiction":doc["clauses"].append(dict(id="P5",text="首次连接成功后不保存记录。"))
    if kind=="compound":draft["questions"][4]+="下次重启是否保留？"
    if kind=="wrong_prediction":draft["cases"][4]["expected"]="首次连接成功后不保存记录"
    def edit(k,rows):
        if kind=="different_setup":rows["Q2"][6]="已登录"
        if kind=="bad_cross":rows["Q4"][2]=["P1.1"]
        if kind=="missing_other_rule":rows["Q4"][1]=["V2-2"]
        if kind=="wrong_quote":rows["Q4"][6]="完全没有写到的条件"
    _,log,_=run(monkeypatch,scene=scene,edit=edit)
    assert key in log["pending"]


def test_budget_held_back_and_no_work(monkeypatch):
    assert not run(monkeypatch,calls=1)[2]
    token=model._RUN_BUDGET.set(dict(limit=5,used=4,confirmations=[]))
    try:
        assert not run(monkeypatch)[2]
    finally:model._RUN_BUDGET.reset(token)
    doc,rules,draft=materials()
    draft["questions"]=[]
    assert not run(monkeypatch,scene=(doc,rules,draft))[2]



def test_a_displayed_value_does_not_define_what_happens_after_tapping(monkeypatch):
    scene=doc,rules,draft=materials()
    draft["questions"][2]="V2-1 步长为 0.2 mm 时是否自动重连？"
    assert "Q3" in run(monkeypatch,scene=scene)[1]["pending"]


def test_only_verified_linked_text_can_extend_the_answer(monkeypatch):
    scene=doc,rules,draft=materials()
    def extend(k,rows):
        if k==2:
            rows["Q5"][6]="保存记录"
    _,log,_=run(monkeypatch,scene=scene,edit=extend)
    assert "Q5" in log["resolved"]
    first, second=log["questions"][4]["votes"]
    assert first["excerpt"]!=second["excerpt"] and first["evidence"]==second["evidence"]


def test_budget_is_preserved_on_invalid_scope(monkeypatch):
    scene=doc,rules,draft=materials()
    token=model._RUN_BUDGET.set(dict(limit=8,used=1,confirmations=[]))
    try:
        _,log,seen=run(monkeypatch,scene=scene)
        assert not seen and log["pending"]==["Q1","Q2","Q3","Q4","Q5","Q6"]
    finally:
        model._RUN_BUDGET.reset(token)
    with pytest.raises(ValueError):
        run(monkeypatch, calls=True)



@pytest.mark.parametrize('variation', ['ok','same_pixels','wrong_values','conflicting_cell','other_field',
                                        'missing_read','busy','incorrect_step','unit_missing','mixed'])
def test_display_uses_field_not_every_number_in_a_row(monkeypatch,variation):
    scene=doc,rules,draft=materials()
    header='【PRD 文档表格 · 参数 第 14 行】'
    doc['clauses'].append(dict(id='P5',text=header+'步长｜1、0.5、0.2 mm｜保留最近 20 条，每页 5 条'))
    draft['questions'][2]='V2-1 之前抄成0.02，图示第三项为0.2，是否以图片为准？'
    if variation=='wrong_values':doc['clauses'][-1]['text']=header+'步长｜1、0.5、0.02 mm｜每页 5 条'
    if variation=='conflicting_cell':doc['clauses'][-1]['text']=header+'步长｜1、0.5、0.2｜步长｜1、0.5、0.02'
    if variation=='other_field':doc['clauses'][-1]['text']=header+'频率｜1、0.5、0.02 Hz｜步长｜1、0.5、0.2 mm'
    if variation=='missing_read':doc['visual_consistency']['groups'][0].pop('checked_display')
    if variation=='busy':draft['questions'][2]='V2-1 选择 0.5 或 0.2 是否允许继续打印？'
    if variation=='incorrect_step':draft['cases'][2]['steps']=['点开无关的历史记录列表']
    if variation=='unit_missing':draft['cases'][2]['expected']='步长选项依次为 1、0.5、0.2'
    if variation=='mixed':draft['questions'][2]='V2-1 图上选项写成 0.02 和 0.2，是否会自动重连？'
    def change(k,rows):
        if variation=='same_pixels':rows['Q3'][1]=['V2-1','V1-1']
    _,log,_=run(monkeypatch,scene=scene,edit=change)
    assert ('Q3' in log['resolved'])==(variation in {'ok','same_pixels','other_field'})


@pytest.mark.parametrize('variation',['grounded','opposite','wrong_original','unbound','compound','wrong_reference',
                                      'wrong_scope','contradiction','unknown_rule','unrelated'])
def test_cross_batch_citation_explains_a_formula_without_making_ids_a_product_assertion(monkeypatch, variation):
    scene=doc,rules,draft=materials()
    expression='更新后-更新前'
    doc['clauses'][2]['text']='【PRD 文档表格 · 参数 第 4 行】差值｜'+expression+'｜保留两位小数'
    rules[2]['text']='差值为'+expression
    draft['questions'][3]='V2-2 涉及差值（更新后-更新前），未找到同批规则，需确认是否有遗漏的业务规则编号。'
    case=draft['cases'][3]
    case.update(precondition='当前值为 X，更新后数值为 Y',steps=['更新参数，核对列表差值'],expected='差值应为 (Y-X) mm')
    if variation=='opposite':case['expected']='差值应为 (X-Y) mm'
    if variation=='unbound':case['precondition']='参数更新前后均可见'
    if variation=='wrong_original':doc['clauses'][2]['text']='差值为更新前-更新后'
    if variation=='compound':draft['questions'][3]='V2-2 差值（更新后-更新前），是否有遗漏的规则编号及失败重试？'
    if variation=='wrong_scope':draft['points'][3]['refs']=['P2']
    if variation=='contradiction':doc['clauses'].append(dict(id='P6',text='差值为更新前-更新后'))
    if variation=='unrelated':rules[2]['text']='允许按时间筛选'
    def change(k,rows):
        rows['Q4'][6]='差值｜'+expression
        if variation=='unknown_rule':rows['Q4'][1][1]='P3-101'
        if variation=='wrong_reference':rows['Q4'][2]=['P1.1']
    _,log,_=run(monkeypatch,scene=scene,edit=change)
    assert ('Q4' in log['resolved'])==(variation=='grounded')


def test_keep_omitted_and_proof_rejected_are_distinct(monkeypatch):
    def change(k,rows):
        rows['Q2']=[]
        rows.pop('Q3')
        rows['Q4'][4]=99
    _,log,_=run(monkeypatch,edit=change)
    for item in log['attempts']:
        assert item['decisions']['Q2']['status']=='kept'
        assert item['decisions']['Q3']['status']=='omitted'
        assert item['decisions']['Q4']['status']=='rejected'
        assert item['decisions']['Q4']['step_valid'] is False
        assert item['decisions']['Q4']['rules']==['V2-2','P3-1']
        assert item['decisions']['Q5']['status']=='validated'
        assert len(item['reply_sha256'])==64


def test_table_heading_only_conflict_must_survive_and_neighbor_ordinal_must_not_count():
    values=['1','0.5','0.2']
    assert proof._field_agrees('【PRD 文档表格 · 步长 第 12 行】1、0.5、0.2', '步长', values)
    assert not proof._field_agrees('【PRD 文档表格 · 步长 第 12 行】1、0.5、0.02', '步长', values)


def test_same_picture_does_not_make_an_unrelated_rule_evidence(monkeypatch):
    scene=doc,rules,draft=materials()
    rules.append(dict(id='V1-5',source='V1',text='速度选项有 1、0.5、0.2'))
    def change(k,rows):
        rows['Q3'][1].append('V1-5')
    assert 'Q3' in run(monkeypatch,scene=scene,edit=change)[1]['pending']
