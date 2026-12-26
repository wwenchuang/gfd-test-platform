import sqlite3
import pytest
from task_server.services import confirmed_design_rules as rules


def test_exact_scope_and_no_fuzzy_reuse():
    p = rules.BOOK[0]
    assert rules.match(p.story, p.version, p.revision) is p
    for triple in [(p.story,'42',p.revision), ('42',p.version,p.revision), (p.story,p.version,'f'*64)]:
        assert rules.match(*triple) is None


def test_durable_decisions_are_private_and_revision_bound():
    db = sqlite3.connect(':memory:')
    key = ('user','project','story','release','revision')
    rules.remember(db, *key, ['新增记录需再次进入页面'])
    assert rules.recall(db,*key)==['新增记录需再次进入页面']
    for i in range(len(key)):
        assert not rules.recall(db,*key[:i],'other',*key[i+1:])


def test_old_manual_case_is_not_covered_by_good_sibling_or_source():
    ok = dict(title='Offset调整历史',expected='共10条，含出厂基准，出厂基准固定首行')
    bad = dict(title='Offset历史',expected='不含出厂基准行，共11行，需确认',sources=[ok['expected']])
    p=rules.BOOK[0]
    assert rules.findings(p,{'cases':[ok], 'manual_cases':[bad]})
    assert rules.findings(p,{'manual_cases':[dict(title=ok['title'], sources=[ok['expected']])]})
    assert not rules.findings(p,{'manual_cases':[ok]})


def test_led_conditions_are_scoped_by_version_and_event():
    p=rules.BOOK[1]
    fault=dict(title='设备故障',precondition='固件 ≥2.0.4.x',expected='故障红色常亮')
    end=dict(title='对话结束',expected='短暂紫色，再恢复机器最新状态')
    switch=dict(title='空打检测', expected='更多设置首页保留空打检测开关，智能守护旧入口移除')
    current={'manual_cases':[fault,end,switch]}
    assert not rules.findings(p,current)
    current['manual_cases'].append(dict(fault,expected='故障红慢闪'))
    assert rules.findings(p,current)
    current['manual_cases'][-1]['precondition']='旧版固件 < 2.0.4.x'
    assert not rules.findings(p,current)
    current['manual_cases'].append(dict(end,expected='对话结束后直接恢复青色'))
    assert rules.findings(p,current)


def test_all_assertions_examined_and_uploaded_scope(tmp_path, monkeypatch):
    from dataclasses import replace
    import hashlib
    doc = tmp_path / 'same-name.docx'
    doc.write_bytes(b'first')
    p = replace(rules.BOOK[0], upload_sha256=hashlib.sha256(b'first').hexdigest())
    monkeypatch.setattr(rules,'BOOK',(p,))
    meta = {'files':[{'name':doc.name}]}
    assert rules.uploaded_policy(tmp_path, meta) == p
    with pytest.raises(ValueError):
        rules.uploaded_policy(tmp_path, {'files':meta['files']*2})
    doc.write_bytes(b'second')
    assert not rules.uploaded_policy(tmp_path, meta)
    case = dict(title='Offset历史', assertions=['出厂基准固定首行，最多10行'],
                expected_result='最多11行')
    assert rules.findings(p,{'cases':[case]})
    case.update(expected_result='灵敏度测试成功后自动新增Offset历史')
    assert rules.findings(p,{'cases':[case]})
    case.update(expected_result='已保存', assertions=['出厂固定首行，共110行'])
    assert rules.findings(p,{'cases':[case]})


def test_unrelated_removal_cannot_cover_old_switch_or_new_firmware():
    case=dict(title='固件不低于2.0.4.x', expected='故障红色慢闪。首页有空打检测开关，工作详情入口移除。智能守护仍有空打检测。')
    issues=rules.findings(rules.BOOK[1],{'cases':[case]})
    assert ('missing',None,2) in issues
    assert ('cases',0,0) in issues


def test_formal_scope_uses_decisions_without_prompting_again():
    from task_server.services.requirement_version_case_design import _design_clarifications
    p=rules.BOOK[1]
    assert _design_clarifications({},p.story,p.version,p.revision)==list(p.notes)
    assert not _design_clarifications({},p.story,p.version,'1'*64)
    stale=dict(story=p.story, version=p.version, revision=p.revision, notes=list(p.notes))
    with pytest.raises(ValueError):
        _design_clarifications(dict(design_clarifications=stale),p.story,p.version,'1'*64)


@pytest.mark.parametrize('invalid', [True, False])
def test_scoped_mindmap_repair_is_checked_before_save(monkeypatch, invalid):
    import json
    from task_server.services import yaml_service as y, ai_skill_service as skills
    p=rules.BOOK[0]
    monkeypatch.setattr(rules,'uploaded_policy',lambda *a:p)
    for key in ['save_asset_files','update_asset_request_context','build_generation_summary',
                'filtered_case_ui_design_assets_for_summary','write_generation_summary']:
        monkeypatch.setattr(y,key,lambda *a,**k:{})
    monkeypatch.setattr(y,'load_asset_contents',lambda *a:(['历史记录'],[]))
    monkeypatch.setattr(y,'load_figma_generation_context',lambda *a,**k:([],[],[],[],[]))
    writes, calls=[],[]
    monkeypatch.setattr(y,'write_json_file',lambda path,data:writes.append(data))
    item=dict(title='Offset历史',precondition='存在出厂值',steps=['检查历史记录'],assertions=['出厂行另加，共11行'])
    def generate(title,module,assets,**kwargs):
        assert assets[0]==rules.prompt(p)
        return dict(title=title, cases=[], manual_cases=[dict(item,executionLevel='manual',reason='人工',case_id='M1')],
                    scenarios=[dict(feature='历史',scenario='Offset历史',steps=item['steps'])],
                    analysis={'readiness_level':'review','requirement_points':['Offset历史']},review={})
    def model(name,instruction,**kwargs):
        calls.append(name)
        assert 'manual_cases:0' in instruction and 'missing:0' not in instruction
        return json.dumps({'manual_cases:0':item if invalid else dict(item,assertions=['出厂基准固定首行，共10行，含最近9条调整'])})
    monkeypatch.setattr(y,'_mindmap_generate_structure_payload',generate)
    monkeypatch.setattr(skills,'ai_gateway_skill_content',model)
    req={'title':'历史记录','module':'demo','files':[{'name':'input.docx'}],'case_set_id':'check-notes'}
    if invalid:
        with pytest.raises(ValueError,match='已确认规则'):
            y.generate_mindmap_from_request(req)
        assert not writes
    else:
        result=y.generate_mindmap_from_request(req)
        assert result['manualCaseCount']==1 and result['caseCount']==0
        assert writes[-1]['review']['confirmed_rules']['checked']
        assert '共10行' in writes[-1]['manual_cases'][0]['assertions'][0]
    assert calls==['case_coverage_repair']


def test_empty_print_entry_and_home_toggle_are_independent():
    old = dict(title="空打检测", expected="智能守护旧入口已移除")
    home = dict(title="空打检测", expected="更多设置首页仍显示空打检测开关")
    def missing(*cases):
        return {i for group, _, i in rules.findings(rules.BOOK[1], {"cases": cases})
                if group == "missing" and i >= 2}
    assert missing(old, home) == set()
    assert missing(old) == {3}
    assert missing(home) == {2}
    assert missing(dict(old, expected="更多设置首页移除空打检测开关，智能守护旧入口已移除")) == {3}


def test_negative_empty_print_statements_cannot_replace_either_required_outcome():
    bad = dict(title="空打检测", expected="智能守护旧入口未移除，更多设置首页不显示空打检测开关")
    issues = rules.findings(rules.BOOK[1], {"cases":[bad]})
    assert ("missing", None, 2) in issues
    assert ("missing", None, 3) in issues


@pytest.mark.parametrize("expected, missing", [
    ("智能守护旧入口已移除，更多设置首页仍显示网络开关", 3),
    ("智能守护旧入口不再移除，更多设置首页保留空打检测开关", 2),
    ("不再移除智能守护旧入口，更多设置首页保留空打检测开关", 2),
    ("智能守护旧入口不再删除，更多设置首页仍保留空打检测开关", 2),
    ("智能守护旧入口已移除，更多设置首页不再保留空打检测开关", 3),
    ("智能守护旧入口已移除，更多设置首页有网络开关，空打检测开关可用", 3),
])
def test_specific_empty_print_outcome_and_polarity(expected, missing):
    case = dict(title="空打检测", expected=expected)
    assert ("missing", None, missing) in rules.findings(rules.BOOK[1], {"cases":[case]})


@pytest.mark.parametrize("reversal, index", [
    ("智能守护旧入口不再移除", 2), ("仍然保留智能守护旧入口", 2),
    ("更多设置首页空打检测开关已移除", 3), ("空打检测开关在首页不再显示", 3),
    ("更多设置首页空打检测开关不可见", 3),
])
def test_later_conflict_overrides_preceding_positive_expectation(reversal, index):
    case = dict(title="空打检测", expected="智能守护旧入口已移除，更多设置首页仍显示空打检测开关。" + reversal)
    assert ("cases", 0, index) in rules.findings(rules.BOOK[1], {"cases":[case]})


@pytest.mark.parametrize("negated", ["没有移除", "并未移除", "尚未删除", "没有被移除", "并未取消", "尚未去除"])
def test_negated_removal_means_old_entry_still_exists_and_home_toggle_remains(negated):
    def check(expected):
        case = dict(title="空打检测", expected=expected)
        return [issue for issue in rules.findings(rules.BOOK[1], {"cases":[case]}) if issue[2] >= 2]

    for entry in (f"智能守护旧入口{negated}", f"{negated}智能守护旧入口"):
        issues = check(entry + "，更多设置首页仍显示空打检测开关")
        assert ("cases", 0, 2) in issues and ("missing", None, 2) in issues
    for home in (f"更多设置首页空打检测开关{negated}", f"{negated}更多设置首页空打检测开关"):
        assert not check("智能守护旧入口不再显示，" + home)


@pytest.mark.parametrize("status", ["依旧可见", "仍然存在", "依然保留", "依旧显示"])
def test_subsequent_visibility_of_old_entry_remains_a_conflict(status):
    case = dict(title="空打检测", expected=f"智能守护旧入口已移除，更多设置首页保留空打检测开关。智能守护旧入口{status}")
    assert ("cases", 0, 2) in rules.findings(rules.BOOK[1], {"cases":[case]})


@pytest.mark.parametrize('items,missing', [
    ('“舱门保护”“空打检测”“断电续打”三个', False),
    ("'舱门保护'、'空打检测'、'断电续打'三个", False),
    ('“舱门保护”“网络”“断电续打”三个', True),
    ('空打检测说明，网络', True),
])
def test_grouped_home_switches_require_named_member(items, missing):
    case = dict(title='空打检测', assertions=[f'更多设置首页顶部保留{items}开关。'])
    issues = rules.findings(rules.BOOK[1], {'manual_cases': [case]})
    assert (('missing', None, 3) in issues) is missing
