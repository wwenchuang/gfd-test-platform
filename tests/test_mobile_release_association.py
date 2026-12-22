import json
import pytest

from task_server.services import mobile_release_association as association

CFG = dict(user_id='owner', app_id='phone', project_key='project')
RULE = dict(feature='拼图', version='2.0.5')
C2 = '切换人气图案预设并验证选中态变化及下一步状态'


@pytest.fixture
def records(tmp_path, monkeypatch):
    monkeypatch.setattr(association.requirement_design, '_root', lambda: tmp_path)
    story = dict(id=300, name='【APP】【PAD】工具-拼图', project_key='project', work_item_type_key='story',
                 fields=[dict(field_key='planning_version', field_value=[912])])
    calls = []
    def query(path, body):
        calls.append((path, body))
        assert path == '/open_api/project/work_item/story/query'
        assert body['work_item_ids'] == [300]
        return {'data': [story]}
    monkeypatch.setattr(association.project, 'project_post', query)
    def add(source, design, created, *, item='300', title='浮雕拼图一期 · App 浮雕拼图选图',
            case=C2, partial=False, owner='owner', platforms=('android', 'ios'), app='phone'):
        meta = dict(source_type='excerpt', title=title, app=app, version='source-v2',
                    requirement_ref=dict(source='workbench', app_id=app, requirement_id=item, revision='r'))
        c = dict(id='C2', title=case, plan={'kind':'ui','platforms':platforms},
                 scripts={p:dict(ready=True, revision='a'*64, yaml_content='tasks: []') for p in platforms})
        result = dict(checks=dict(draft_complete=True, partial=partial, cases_without_plan=[],
                                  uncovered_point_ids=[], unreferenced_source_ids=[]), cases=[dict(id='C1'), c])
        with association.requirement_design._db() as db:
            db.execute('INSERT OR IGNORE INTO sources VALUES (?,?,?,?)',(owner,source,json.dumps(meta),created))
            db.execute('INSERT INTO designs VALUES (?,?,?,?,?,?,?,?,?)',
                       (design, owner, source, design, 'completed', created,created,json.dumps(result),None))
    return add, story, calls


def test_latest_applicable_product_snapshot_and_original_case_are_resolved(records):
    add, _, calls = records
    add('old','old-c2',1)
    add('current','initial-c2',2)
    add('current','current-c2',3)
    add('newer-entry','entry',4,case='首页拼图双入口')
    add('partial','missing-points',5,partial=True)
    add('android-only','android',6,platforms=('android',))
    add('pad','pad-only',7,title='家用Pad浮雕拼图',item='901')
    add('other-owner','private',8,owner='other',item='902')
    add('other-app','other',9,app='other',item='903')
    result = association.resolve(CFG, 'ios', RULE)
    assert (result['requirement_id'],result['source_id'],result['design_id']) == ('300','current','current-c2')
    proof = result['proof']
    assert proof['match_basis'] == 'release_regression_rule'
    assert proof['release_version'] == '2.0.5' and proof['planning_version_ids'] == ['912']
    assert proof['match_case']['title'] == C2 and proof['platform'] == 'ios'
    assert len(proof['eligible_designs']) == 3
    assert len(calls) == 1
    json.dumps(result)


def test_ambiguous_requirements_stop_before_feishu_query(records):
    add, _, calls = records
    add('s1','d1',1)
    add('s2','d2',2,item='301')
    with pytest.raises(ValueError, match='ambiguous'):
        association.resolve(CFG,'android',RULE)
    assert not calls


@pytest.mark.parametrize('update', [dict(name='【PAD】工具-拼图'),dict(name='iPad App 拼图'),
                                   dict(name='【APP】工具-魔法积木'),
                                   dict(id=301),dict(project_key='other'),dict(work_item_type_key='bug'),
                                   dict(fields=[])])
def test_official_receipt_must_match_story_and_mobile_scope(records, update):
    add, story, _ = records
    add('s1','d1',1)
    story.update(update)
    with pytest.raises(ValueError):
        association.resolve(CFG,'ios',RULE)


def test_empty_platform_specific_script_selection_blocks(records):
    add, _, calls = records
    add('s1','d1',1,platforms=('ios',))
    with pytest.raises(ValueError, match='missing'):
        association.resolve(CFG,'android',RULE)
    assert not calls


def test_non_puzzle_release_uses_configured_smoke_case(records):
    add,story,_=records
    story['name']='APP+Pad 全局加载优化'
    add('source','design',1,title=story['name'],case='打印记录慢加载')
    rule=dict(feature='全局加载优化',version='2.0.6',design_smoke_case='C2')
    match=association.resolve(CFG,'android',rule)
    assert match['proof']['match_case']['title']=='打印记录慢加载'


def test_neutral_story_requires_matching_scoped_id_and_robot_note(records):
    add, story, _ = records
    story['name'] = '多色线盒检索优化'
    add('a', 'b', 1, title='【APP】多色线盒检索优化')
    rule = dict(feature='多色线盒', version='2.0.5', design_smoke_case='C2',
                story_id='300', notice_note='多色模型')
    result = association.resolve(CFG, 'android', rule, observed_note='多色模型')
    assert result['requirement_id'] == '300'
    for note in (None, '上架包'):
        with pytest.raises(ValueError):
            association.resolve(CFG, 'android', rule, observed_note=note)
    story['name'] = '仅 iPad 多色线盒检索优化'
    with pytest.raises(ValueError):
        association.resolve(CFG, 'android', rule, observed_note='多色模型')


def test_rolling_release_requires_the_planning_version_and_active_qa_node(records):
    add, story, calls = records
    add('source', 'design', 1)
    rule = dict(RULE, story_id='300', notice_note='拼图优化', planning_version_id='912',
                current_node_ids=['qa'], latest_notice={'platform': 'android', 'branch': 'mobile/release/2.0.5', 'min_build': 10})
    story['current_nodes'] = [{'id': 'dev'}]
    with pytest.raises(ValueError, match='release_story_not_in_qa'):
        association.resolve(CFG, 'android', rule, observed_note='拼图优化')
    story['current_nodes'] = [{'id': 'qa'}]
    with pytest.raises(ValueError, match='release_story_version_mismatch'):
        association.resolve(CFG, 'android', dict(rule, planning_version_id='913'), observed_note='拼图优化')
    matched = association.resolve(CFG, 'android', rule, observed_note='拼图优化')
    assert matched['requirement_id'] == '300'
    assert matched['proof']['current_node_ids'] == ['qa']
    assert 'current_nodes' in calls[-1][1]['fields']
