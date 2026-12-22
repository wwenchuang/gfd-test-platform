import json
import sqlite3

import pytest

from task_server.services import (
    feishu_wiki_acceptance, requirement_command_jobs as jobs, workbench_design_materials as materials,
)


def field(key, value):
    return {"field_key": key, "field_value": value}


def story(*fields):
    return {"id": 71, "name": "得勋章送耗材方案", "fields": [field("planning_version", [52]), *fields]}


@pytest.fixture
def config():
    return {"project_key": "project", "app_id": "app", "acceptance_field": "description",
            "figma_field": "design", "figma_files": ["Mobile"]}


def test_description_is_not_a_requirement_document_and_never_calls_the_model(config, monkeypatch):
    monkeypatch.setattr(feishu_wiki_acceptance, "read_wiki_clauses",
                        lambda _: pytest.fail("description-only must stop before document retrieval"))
    with pytest.raises(ValueError, match="prd_document_required"):
        materials.document(config, story(field("description", "首页弹窗展示")))


def test_authoritative_document_is_read_once_and_design_link_is_found_inside_it(config, monkeypatch):
    prd_url = "https://tenant.feishu.cn/wiki/Medal"
    design_url = "https://www.figma.com/design/Mobile/Medals?node-id=7-1"
    item = story(field("wiki", {"link": prd_url}), field("description", "背景描述"))
    calls = []

    def read(url):
        calls.append(url)
        return ["活动上线后显示奖励页。", "APP 设计稿 " + design_url]

    monkeypatch.setattr(feishu_wiki_acceptance, "read_wiki_clauses", read)
    monkeypatch.setattr(materials.knowledge_service, "figma_api_json", lambda path, query: {
        "document": {"type": "DOCUMENT", "children": [{"type": "CANVAS", "id": "1:1", "name": "V2.0.6",
            "children": [{"type": "FRAME", "id": "7:1", "name": "得勋章送耗材方案"}]}]},
    })
    prd = materials.document(config, item)
    picked = materials.discover_figma(config, item, prd, {})
    assert calls == [prd_url]
    assert picked.links == [design_url]
    assert picked.origin == "prd"
    moved = {**item, "fields": [field("planning_version", [53]), field("wiki", prd_url)]}
    replaced = story(field("wiki", "https://tenant.feishu.cn/wiki/Other"))
    assert materials.approval_revision(item, prd, config) != materials.approval_revision(moved, prd, config)
    assert materials.approval_revision(item, prd, config) != materials.approval_revision(replaced, prd, config)


def test_searches_authorized_figma_frames_and_rejects_an_old_version(config, monkeypatch):
    def frame(id_, kind, name, children=()):
        return dict(id=id_, type=kind, name=name, children=list(children))

    document = frame("0:0", "DOCUMENT", "app", [
        frame("1:1", "CANVAS", "V2.0.5", [frame("2:3", "FRAME", "得勋章送耗材")]),
        frame("1:2", "CANVAS", "V2.0.6", [frame("2:4", "FRAME", "得勋章送耗材")]),
    ])
    calls = []

    def figma(path, query):
        calls.append((path, query))
        return {"document": document}

    monkeypatch.setattr(materials.knowledge_service, "figma_api_json", figma)
    item = story()
    found = materials.discover_figma(config, item, ["进活动页"], {"figma_search_version": "V2.0.6"})
    assert found.links == ["https://www.figma.com/design/Mobile/?node-id=2-4"]
    assert found.origin == "search"
    assert calls == [("/files/Mobile", {"depth": 3})]
    waiting = materials.discover_figma(config, item, ["进活动页"], {})
    assert not waiting.links and waiting.reason == "figma_version_unverified"
    assert materials.discover_figma(config, {**item, "fields": []}, ["进活动页"], {}).reason == "figma_search_ambiguous"


def test_confirmation_is_owner_scoped_idempotent_and_bound_to_prd(tmp_path, monkeypatch):
    db_path = tmp_path / "commands.sqlite3"

    def db():
        connection = sqlite3.connect(db_path)
        connection.row_factory = sqlite3.Row
        return connection

    monkeypatch.setattr(jobs.designs, "_db", db)
    decision = dict(status="prepare_cases", project="project", app_id="app",
                    requirement_id=71, intent="design_cases", title="勋章")
    identifier = jobs.enqueue("owner", decision)["id"]
    revision = "a" * 64
    with db() as conn:
        conn.execute("UPDATE requirement_commands SET result=?, due=? WHERE id=?", (
            json.dumps(dict(status="awaiting_design_confirmation", confirmation_revision=revision, updated_at=100)),
            400, identifier))
    with pytest.raises(jobs.designs.Missing):
        jobs.confirm_prd_only("other", identifier, revision)
    with pytest.raises(ValueError):
        jobs.confirm_prd_only("owner", identifier, "b" * 64)
    receipt = jobs.confirm_prd_only("owner", identifier, revision)
    assert receipt["prd_only_revision"] == revision
    assert jobs.confirm_prd_only("owner", identifier, revision)["id"] == identifier
    with db() as conn:
        assert conn.execute("SELECT due FROM requirement_commands WHERE id=?", (identifier,)).fetchone()[0] == 0


def test_scoped_search_recovers_from_bad_authored_link_and_unavailable_file(config, monkeypatch):
    config["figma_files"] = ["Denied", "Mobile"]
    item = story(field("design", "https://www.figma.com/design/Mobile/Medals?node-id=0-1"))
    old = {"id": "0:1", "type": "FRAME", "name": "得勋章送耗材"}
    new = {"id": "0:2", "type": "FRAME", "name": "得勋章送耗材"}
    tree = {"type": "DOCUMENT", "children": [
        {"type": "CANVAS", "id": "1:1", "name": "V2.0.5", "children": [old]},
        {"type": "CANVAS", "id": "1:2", "name": "V2.0.6", "children": [new]},
    ]}
    seen = []

    def figma(path, query):
        seen.append((path, query))
        if path.endswith("/Denied"):
            raise ValueError("unavailable")
        return {"document": tree}

    monkeypatch.setattr(materials.knowledge_service, "figma_api_json", figma)
    found = materials.discover_figma(config, item, ["PRD 内容"], {"figma_search_version": "2.0.6"})
    assert found.links == ["https://www.figma.com/design/Mobile/?node-id=0-2"]
    assert ("/files/Denied", {"depth": 3}) in seen
    assert seen[0] == ("/files/Mobile", {"ids": "0:1"})


def test_identical_frame_links_deduplicate_by_file_and_node(config, monkeypatch):
    canvas = {"type": "CANVAS", "id": "1:1", "name": "当前版本", "children": [
        {"type": "SECTION", "id": "2:2", "name": "勋章", "children": [
            {"type": "FRAME", "id": "3:3", "name": "勋章入口"},
        ]},
    ]}
    monkeypatch.setattr(materials.knowledge_service, "figma_api_json", lambda *a: {
        "document": {"type": "DOCUMENT", "children": [canvas]},
    })
    prd = ["https://www.figma.com/design/Mobile/Title?node-id=2-2",
           "https://www.figma.com/design/Mobile/Title?node-id=3-3"]
    found = materials.discover_figma(config, story(), prd, {})
    assert len(found.links) == 1
    assert materials._reference(found.links[0]) == ("Mobile", "3:3")


def test_version_design_accepts_exact_linked_group_without_using_unrelated_canvas(config, monkeypatch):
    group = {"id":"7:1","type":"GROUP","name":"Group 123","children":[{"id":"7:2","type":"TEXT"}]}
    canvas = {"id":"1:1","type":"CANVAS","name":"V2.0.6-其他功能","children":[group]}
    tree = {"type":"DOCUMENT","children":[canvas]}
    monkeypatch.setattr(materials.knowledge_service, "figma_api_json", lambda *_: {"document":tree})
    link = "https://www.figma.com/design/Mobile/Selected?node-id=7-1"
    item = story(field("design", link))
    policy = {"figma_search_version":"2.0.6"}
    assert materials.discover_figma(config,item,["PRD"],policy,accept_linked_group=True).links == [link]
    canvas_link = "https://www.figma.com/design/Mobile/Selected?node-id=1-1"
    assert not materials.discover_figma(config,story(field("design",canvas_link)),["PRD"],policy,accept_linked_group=True).links


def test_refresh_includes_official_and_prd_designs_without_crossing_configured_scope(config, monkeypatch):
    config['figma_files'] = ['Mobile', 'Tablet']
    poster = 'https://www.figma.com/design/Mobile/share?node-id=2-1'
    app = 'https://www.figma.com/design/Mobile/share?node-id=2-2'
    pad = 'https://www.figma.com/design/Tablet/share?node-id=3-1'
    private = 'https://www.figma.com/design/Unapproved/share?node-id=4-1'
    item = story(field('design', poster))
    calls = []

    def figma(path, query):
        calls.append((path, query['ids']))
        return {'document': {'type':'DOCUMENT','children':[
            {'type':'FRAME', 'id':query['ids'], 'name':'分享入口'}]}}

    monkeypatch.setattr(materials.knowledge_service, 'figma_api_json', figma)
    selected = materials.discover_figma(config, item, [app, pad, private], {}, include_prd_links=True)
    assert selected.links == [poster, app, pad]
    assert selected.origin == 'feishu_and_prd'
    assert [item['reason'] for item in selected.unavailable] == ['figma_frame_out_of_scope']
    assert not any(path.endswith('Unapproved') for path, _ in calls)


def test_refresh_chooses_only_frames_in_prd_named_canvas_section(config, monkeypatch):
    def frame(identifier, name, x, y, width=375, height=812, children=()):
        return dict(id=identifier, type='FRAME', name=name, children=list(children),
                    absoluteBoundingBox=dict(x=x, y=y, width=width, height=height))

    unrelated = frame('9:1', '设备异常', 0, 1600, 3756, 100,
                      [dict(type='TEXT', characters='设备异常')])
    banner = frame('1:1', 'Frame 300', 0, 0, 3756, 100,
                   [dict(type='TEXT', characters='勋章分享')])
    frames = [unrelated, frame('9:2', '设备异常', 0, 1800), banner,
              frame('1:4', '保存成功', 950, 265), frame('1:2', '勋章详情', 0, 265),
              frame('1:3', '分享勋章', 475, 265)]
    canvas = dict(id='3:1', type='CANVAS', name='V2.0.8 汇总', children=frames)
    monkeypatch.setattr(materials.knowledge_service, 'figma_api_json',
                        lambda *_: {'document': dict(type='DOCUMENT', children=[canvas])})
    prd = ['勋章分享方案\nAPP：https://www.figma.com/design/Mobile/Requirements?node-id=3-1']
    item = dict(story(), name='展示优化、新增去炫耀')
    selected = materials.discover_figma(config, item, prd, {'figma_search_version': 'V2.0.8'},
                                        include_prd_links=True)
    assert [materials._reference(link)[1] for link in selected.links] == ['1:2', '1:3', '1:4']
    assert selected.unavailable == []
