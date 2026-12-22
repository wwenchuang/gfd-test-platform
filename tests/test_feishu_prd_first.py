import pytest

from task_server.services import feishu_prd_first as pilot
from task_server.services.feishu_wiki_acceptance import DocumentImage, DocumentMaterial


def test_split_preserves_rules_and_keeps_ui_layout_images_out():
    result = pilot.split_prd(['规则\n奖励100积分\n首页弹窗\nabcd.png\n仅一次', '兑换记录\n展示成功券'],
                             ['首页弹窗', '兑换记录'])
    assert result == ['规则\n奖励100积分', '首页弹窗\n仅一次', '兑换记录\n展示成功券']


def test_temporary_write_is_read_back_and_restored():
    item = {'fields': [{'field_key': 'case_link', 'field_value': ''}]}
    writes = []

    def write(fields):
        writes.extend(fields)
        item['fields'] = fields

    assert pilot.rehearse_link({'case_link': ''}, 'case-url', lambda: item, write) == 'draft_writeback_restored'
    assert [field['field_value'] for field in writes] == ['case-url', '']


def test_never_clear_a_concurrent_value_or_an_existing_link():
    item = {'fields': [{'field_key': 'case_link', 'field_value': 'manual-url'}]}

    def unexpected(_):
        raise AssertionError('must not overwrite owner-authored data')

    fetch = lambda: item
    assert pilot.rehearse_link({'case_link': ''}, 'case-url', fetch, unexpected) == 'draft_writeback_conflict'
    assert pilot.rehearse_link({'case_link': 'manual-url'}, 'case-url', fetch, unexpected) == 'draft_writeback_conflict'


def test_temporary_link_readback_accepts_feishu_link_objects():
    item = {'fields': []}
    writes = []

    def write(fields):
        writes.extend(fields)
        link = fields[0]['field_value']
        item['fields'] = [{'field_key': 'case_link', 'field_value': {'link': link, 'text': link}}]

    assert pilot.rehearse_link({'case_link': ''}, 'case-url', lambda: item, write) == 'draft_writeback_restored'
    assert len(writes) == 2


def test_reviewed_exchange_runs_each_tier_instead_of_only_listing_badges():
    raw = [{'id': 'C4', 'title': '三档优惠券兑换', 'steps': ['显示 500、1000、2000'],
            'precondition': '登录 QA', 'scripts': {'android': {'ready': True}}}]
    expected = pilot.review_coupon_matrix(raw, [
        '500积分兑换20-5元优惠券\n1000积分兑换39-10元优惠券\n2000积分兑换69-20元优惠券'
    ])[0]
    assert all(token in expected['expected'] for token in ('满 20 减 5', '满 39 减 10', '满 69 减 20', '恰好'))
    assert all('每一档' in action for action in expected['steps'][1:])
    assert expected['scripts']['android']['ready'] is False
    assert raw[0]['scripts']['android']['ready'] is True


@pytest.mark.parametrize("finish_design_node, finish_review, change", [
    (False, False, None), (True, False, None), (True, True, None),
    (True, True, "generation"), (True, True, "sync"), (True, True, "figma"),
])
def test_waiting_draft_resumes_same_requirement_and_case_set_when_frame_arrives(
        monkeypatch, finish_design_node, finish_review, change):
    import json

    frame = 'https://www.figma.com/design/Mobile123/Medals?node-id=1-2'
    case_url = 'http://qa-agiletc.gongfudou.com/caseManager/1/3736/undefined/0'
    story = '7169677725'
    row = dict(owner='qa', story=story, result=json.dumps({'draft_writeback': 'draft_writeback_restored'}))
    cfg = dict(project_key='test', work_item_type_key='story', acceptance_field='wiki')
    case_binding = dict(case_id=3736)
    policy = dict(aliases=['勋章'], case_link_fields=['field_cases'], required_platforms=['android', 'ios'],
                  agiletc=case_binding, requirement_url='https://example.test/requirement',
                  prd_first=dict(figma_field='field_design', planning_version_id='206', focus='积分',
                                 allowed_nodes=['design_ready'], finish_design_node=finish_design_node))
    policy.update(design_node_id='design_ready', design_node_name='测试用例设计')
    if finish_review:
        policy['prd_first']['finish_review_node'] = 'review_ready'
    fields = {'planning_version': [206], 'field_cases': '', 'wiki': 'https://example.test/wiki/Medals'}
    writes, designs, syncs = [], [], []
    stage = ['design_ready']
    review = {'id': 'review_ready', 'name': '测试用例评审', 'owners': ['qa']}

    def read(config, actual_story, keys, headers):
        assert actual_story == story
        assert {'wiki', 'field_design', 'field_cases'}.issubset(keys)
        return dict(name='勋章', current_nodes=[{'id': stage[0], 'owners': ['qa']}],
                    workflow_infos={'workflow_nodes': [review]},
                    fields=[{'field_key': key, 'field_value': value} for key, value in fields.items()])

    def write(path, payload, *, headers):
        assert path == '/open_api/test/work_item/story/' + story
        assert set(payload) == {'update_fields'}
        for field in payload['update_fields']:
            writes.append(field['field_key'])
            fields[field['field_key']] = field['field_value']

    material = DocumentMaterial(['核对提示'], (DocumentImage('提示', b'initial'),) if change else ())

    def change_image():
        nonlocal material
        material = DocumentMaterial(material.clauses, (DocumentImage('提示', b'updated'),))

    def design(config, event, link):
        designs.append(link)
        assert config["prd_images"] == material.images
        if change == "generation":
            change_image()
        assert config['figma_files'] == ['Mobile123']
        assert config['figma_field'] == 'field_design'
        return dict(status='design_completed', source_id='fresh-snapshot', design_id='new-design')

    def sync(binding, requirement_url, actual_story, cases):
        syncs.append((binding['case_id'], requirement_url, actual_story, cases))
        if change == "sync":
            change_image()
        return case_url

    cases = [{'id': 'MT1', 'title': '新页面', 'precondition': '已登录', 'steps': ['验证提示'], 'expected': '提示可见'}]
    saved = dict(cases=cases, checks={'draft_complete': True},
                 coverage={'requirements': [{'source': 'P1', 'case_ids': ['MT1']}]})
    monkeypatch.setattr(pilot.project, 'project_headers', lambda: {'X-USER-KEY': 'qa'})
    monkeypatch.setattr(pilot.project, 'project_put_item', write)
    monkeypatch.setattr(pilot.design_materials.feishu_wiki_acceptance, 'read_wiki_material',
                        lambda _: material)
    monkeypatch.setattr(pilot.generation, '_prototype', lambda cfg,url: (
        dict(file_key='Mobile123',node_id='1:2',version='v2'), b'changed'))
    monkeypatch.setattr(pilot.knowledge_service, 'figma_api_json', lambda path, query: {
        'version': 'v2' if change == 'figma' and designs else 'verified',
        'document': {'type': 'DOCUMENT', 'children': [
            {'id': '1:2', 'type': 'FRAME', 'name': '勋章' if 'ids' in query else '另一条需求'},
        ]},
    })
    monkeypatch.setattr(pilot, '_item', lambda *a, **kw: (
        dict(source='feishu', requirement_id=story, revision='v1', app_id='3d', event_id='edit',
             title='勋章', acceptance_criteria=['打开新页面，核对提示。']), None))
    monkeypatch.setattr(pilot.generation, 'create_design', design)
    source = dict(title='勋章', requirement_ref=dict(source='feishu', app_id='3d', requirement_id=story, revision='v1'),
                  figma_refs=[dict(file_key='Mobile123', node_id='1:2', version='verified')],
                  prototypes=[dict(id='V1',sha256='a'*64)])
    monkeypatch.setattr(pilot.requirement_design, 'completed_design', lambda *a: (source, {'result': saved}))

    from task_server.services import requirement_command_jobs as jobs
    finished = []
    def finish_node(cfg, actual_story, name, node, fetch, headers):
        assert actual_story == story
        assert (name, node) in {('测试用例设计', 'design_ready'), ('测试用例评审', 'review_ready')}
        assert pilot._values(fetch(), ['field_cases']) == {'field_cases': case_url}
        if finish_review:
            if node == 'design_ready':
                stage[:] = ['review_ready']
            else:
                stage[:] = ['development']
                review['actual_finish_time'] = '2026-12-04T10:00:00Z'
        finished.append(node)
        return 'completed'

    monkeypatch.setattr(jobs, '_finish_node', finish_node)
    monkeypatch.setattr(pilot, 'persisted_outline', lambda case_id: (
        '勋章', [('测试工作台生成用例', [('新页面', [
            ('前置条件', [('已登录', [])]), ('执行步骤', [('验证提示', [])]), ('预期结果', [('提示可见', [])])
        ])])]))
    monkeypatch.setattr(pilot, 'sync_bound_case', sync)

    assert pilot.advance(row, cfg, policy, story_reader=read)['status'] == 'awaiting_design_confirmation'
    fields['field_design'] = 'https://www.figma.com/design/Mobile123/Medals'
    assert pilot.advance(row, cfg, policy, story_reader=read)['status'] == 'awaiting_design_confirmation'
    assert not writes and not designs and not syncs

    fields['field_design'] = frame
    result = pilot.advance(row, cfg, policy, story_reader=read)
    if change:
        assert result['status'] == 'design_inputs_changed'
        assert len(syncs) == int(change == 'sync')
        assert not finished and not writes
        return
    assert result['status'] == ('completed' if finish_design_node else 'figma_design_synced')
    assert finished == (['design_ready', 'review_ready'] if finish_review else ['design_ready'] if finish_design_node else [])
    if finish_review:
        assert result['review_node'] == 'completed'
        row['result'] = json.dumps({**result, 'status': 'design_node_pending'})
        stage[:] = ['review_ready']
        review.pop('actual_finish_time')
        monkeypatch.setattr(pilot, 'persisted_outline', lambda _: ('勋章', []))
        held = pilot.advance(row, cfg, policy, story_reader=read)
        assert held['status'] == 'case_review_blocked'
        assert held['reason'] == 'agiletc_review_content_unverified'
        assert finished == ['design_ready', 'review_ready', 'design_ready']
        with monkeypatch.context() as changed:
            changed.setattr(pilot.knowledge_service,'figma_api_json', lambda *a:
                            dict(version='v2',document=dict(id='1:2',type='FRAME',name='勋章')))
            stale = pilot.advance(row,cfg,policy,story_reader=read)
            assert stale['reason'] == 'design_inputs_changed'
            assert finished == ['design_ready', 'review_ready', 'design_ready']
    elif finish_design_node:
        # A previously synchronized command can finish the node from its saved receipt.
        legacy = {key: value for key, value in result.items() if key not in ('prd_review_revision', 'prd_image_count')}
        row['result'] = json.dumps({**legacy, 'status': 'design_node_pending', 'design_node_requested': True})
        assert pilot.advance(row, cfg, policy, story_reader=read)['design_node'] == 'completed'
        assert finished == ['design_ready', 'design_ready']
        new_material = DocumentMaterial(['核对提示'], (DocumentImage('新规则', b'new-image'),))
        with monkeypatch.context() as changed:
            changed.setattr(pilot.design_materials.feishu_wiki_acceptance, 'read_wiki_material', lambda _: new_material)
            assert pilot.advance(row, cfg, policy, story_reader=read)['reason'] == 'design_inputs_changed'
            assert finished == ['design_ready', 'design_ready']
        fields['field_cases'] = 'https://example.test/a-concurrent-replacement'
        assert pilot.advance(row, cfg, policy, story_reader=read)['reason'] == 'design_case_link_changed'
        fields['field_cases'] = case_url
        source['requirement_ref']['revision'] = 'older'
        assert pilot.advance(row, cfg, policy, story_reader=read)['reason'] == 'design_inputs_changed'
        assert finished == ['design_ready', 'design_ready']
    assert result['agiletc_url'] == case_url
    assert result['design']['source_id'] == 'fresh-snapshot'
    assert designs == [[frame]]
    assert syncs == [(3736, policy['requirement_url'], story, cases)]
    assert writes == ['field_cases']
    assert fields['field_cases'] == case_url


def test_approved_mobile_roster_supplies_missing_feishu_link_and_keeps_all_frames():
    urls = [f'https://www.figma.com/design/Mobile123/Medals?node-id=8-{i}' for i in range(1, 12)]
    rule = {'figma_frame_links': urls}
    assert pilot._selected_figma({}, 'field_design', rule, None) == urls
    assert pilot._selected_figma({}, 'field_design', rule, {'link': urls[0]}) == urls


def test_approved_roster_does_not_override_a_different_new_design():
    import pytest

    approved = 'https://www.figma.com/design/Mobile123/Medals?node-id=1-2'
    updated = 'https://www.figma.com/design/Other123/New?node-id=1-2'
    with pytest.raises(ValueError, match='figma_binding_changed'):
        pilot._selected_figma({}, 'field_design', {'figma_frame_links': [approved]}, updated)


def test_eleven_versioned_frames_reach_the_design_model(monkeypatch, tmp_path):
    from task_server.services import feishu_development_design as development, requirement_design_model as model
    fixture = [f'https://www.figma.com/design/Mobile123/Medals?node-id=8-{i}' for i in range(1, 12)]
    cfg = dict(user_id='u', figma_field='ui', figma_files=['Mobile123'])
    event = dict(title='勋章', app_id='app', revision='2', requirement_id='1',
                 source='feishu-project:project', event_id='1.release', acceptance_criteria=['显示积分。'])
    delivered = {}
    monkeypatch.setattr(development, '_prototype', lambda cfg, url: (
        dict(file_key='Mobile123', node_id=url.split('=')[1].replace('-', ':'), version='fixed'), b'image'))
    monkeypatch.setattr(development.requirement_design, '_store',
                        lambda owner, meta, images: delivered.update(meta=meta, images=images) or 'snapshot')
    assert development.store_source(cfg, event, fixture) == 'snapshot'
    assert [r['node_id'] for r in delivered['meta']['figma_refs']] == [f'8:{i}' for i in range(1,12)]
    monkeypatch.setattr(model, '_image', lambda directory, entry: ('hash', {'type':'image_url'}))
    content, manifest, _ = model._input(delivered['meta'], tmp_path)
    assert set(manifest) == {'P1',*(f'V{i}' for i in range(1,12))}
    assert sum(block['type']=='image_url' for block in content)==11


def test_mobile_coupon_scenarios_are_independent_and_traceable():
    from task_server.services import requirement_coverage

    clauses = [
        {"id": "P1", "text": "500积分兑换20-5元优惠券\n1000积分兑换39-10元优惠券\n2000积分兑换69-20元优惠券"},
        {"id": "P2", "text": "兑好礼\n点击取消弹窗消失，兑换成功后显示兑换成功弹窗，不能兑换显示积分不足"},
        {"id": "P3", "text": "积分明细\n展示积分使用明细"},
    ]
    source = {"clauses": clauses, "prototypes": [], "design_case_limit": 14, "expand_coupon_tiers": True}
    result = {"cases": [], "points": [], "checks": {"unreferenced_source_ids": ["P1", "P2", "P3"],
                                                       "uncovered_point_ids": [], "partial": True}}
    rows = requirement_coverage.inventory(source)
    requirement_coverage.attach(result, source, rows)
    requirement_coverage.expand_coupon_tiers(result, source)

    cases = result["cases"]
    assert len(cases) == 9 and len({case["id"] for case in cases}) == 9
    assert result["coverage"]["case_limit"] is None
    assert result["checks"]["unreferenced_source_ids"] == []
    for start, points, threshold, amount in ((0, 500, 20, 5), (3, 1000, 39, 10), (6, 2000, 69, 20)):
        insufficient, cancelled, confirmed = cases[start:start + 3]
        assert str(points - 1) in insufficient["precondition"] and "积分不足" in insufficient["expected"]
        assert "取消" in cancelled["title"] and "保持" in cancelled["expected"]
        assert all(term in confirmed["expected"] for term in (str(points), f"满 {threshold} 减 {amount}", "流水"))
        assert confirmed["source_refs"] == ["P1", "P2", "P3"]
        assert set(confirmed["scripts"]) == {"android", "ios"}
        assert not any(script["ready"] for script in confirmed["scripts"].values())


def test_points_rewards_and_task_switch_have_independent_prd_cases():
    from task_server.services import requirement_coverage

    source = {
        "clauses": [
            {"id": "P1", "text": "打印评价奖励+10\n打印失败耗材补偿+50\n一枚勋章+100积分"},
            {"id": "P3", "text": "创造积分页面\n限时任务板块：展示限时赢积分活动，活动上下线由后端控制\n"
             "日常任务板块：展示模型反馈有奖活动\n积分说明板块：展示积分规则"},
        ],
        "prototypes": [],
    }
    result = {"cases": [], "points": [], "checks": {"unreferenced_source_ids": ["P1", "P3"],
                                                     "uncovered_point_ids": [], "partial": True}}
    requirement_coverage.attach(result, source, requirement_coverage.inventory(source))
    requirement_coverage.expand_medal_points(result, source)
    assert len(result["cases"]) == 5
    assert [case["source_refs"] for case in result["cases"]] == [["P1"]] * 3 + [["P3"]] * 2
    assert all(f"+{delta}" in case["expected"] for case, delta in zip(result["cases"][:3], (10, 50, 100)))
    assert not result["checks"]["unreferenced_source_ids"]
    assert all(row["case_ids"] for row in result["coverage"]["requirements"])
    assert all(not case["scripts"]["ios"]["ready"] for case in result["cases"])


def test_formal_canvas_link_keeps_the_verified_child_frames():
    from task_server.services.feishu_prd_first import _selected_figma

    url = "https://www.figma.com/design/FixtureFile/Medals?node-id="
    frames = [url + "22-1", url + "22-2"]
    rule = {"figma_frame_links": frames, "figma_parent_link": url + "12-1"}
    assert _selected_figma({}, "field", rule, {"link": url + "12-1&t=share"}) == frames
    import pytest

    with pytest.raises(ValueError, match="figma_binding_changed"):
        _selected_figma({}, "field", rule, url + "12-2")


@pytest.mark.parametrize("embedded", [True, False])
def test_approved_shared_description_pins_source_and_writes_only_design_node(monkeypatch, embedded):
    import json
    from task_server.services import requirement_command_jobs as jobs

    identifier = "7179332301"
    title = "可编辑模型字体兜底"
    url = "http://qa-agiletc.gongfudou.com/caseManager/1/3742/undefined/0"
    description = "调研背景：生僻字缺失。\n处理方案：生成异常后用阿里巴巴普惠体重试。\n本次内容统一替换为普惠体。"
    fields = {"description": description, "wiki": "", "full_case_link": ""}
    if embedded:
        fields["wiki"] = "https://example.test/wiki/font"
        material = DocumentMaterial(["内嵌表格 · 保留原颜色"], (DocumentImage("兜底示例", b"original"),))
        monkeypatch.setattr(pilot.design_materials.feishu_wiki_acceptance, "read_wiki_material", lambda _:material)
    case = {"id": "C01", "title": "原字体缺字时整段换为普惠体", "source_refs": ["P1"], "steps": ["生成"], "expected": "成功"}
    row = {"owner": "qa", "story": identifier, "result": json.dumps({
        "status": "design_failed", "material_revision": "older-source",
        "design": {"status": "design_completed", "source_id": "old", "design_id": "old"},
    })}
    cfg = {"project_key": "project", "app_id": "com.kfb.model", "acceptance_field": "wiki"}
    policy = {"description_design": True, "aliases": [title], "design_node_id": "node", "design_node_name": "测试用例设计",
              "case_link_fields": ["full_case_link"], "agiletc": {"case_id": 3742}, "requirement_url": "https://example.test/story"}
    trace = []
    def fetch(configuration, story_id, keys, headers):
        assert story_id == identifier and "description" in keys
        return {"id": int(identifier), "name": title, "current_nodes": [{"id": "node"}],
                "fields": [{"field_key": key, "field_value": value} for key, value in fields.items()]}

    def generate(configuration, event, link):
        assert event["title"] == title and any("普惠体" in line for line in event["acceptance_criteria"])
        assert all("调研背景" not in line for line in event["acceptance_criteria"])
        assert "调研背景" in configuration["pilot_focus"]
        if embedded:
            assert material.clauses[0] in event["acceptance_criteria"]
            assert configuration["prd_images"] == material.images
        assert configuration["material_scope"] == "description_only"
        assert "figma_field" not in configuration and link is None
        trace.append("generate")
        return {"status": "design_completed", "source_id": "source", "design_id": "design"}

    def use_cases(bound, requirement, story_id, cases):
        assert bound["root_title"] == title and bound["case_id"] == 3742 and cases == [case]
        trace.append("sync")
        if trace.count("sync") == 1:
            raise ValueError("agiletc_persisted_readback_mismatch")
        return url

    def update(path, body, headers):
        assert body == {"update_fields": [{"field_key": "full_case_link", "field_value": url}]}
        fields["full_case_link"] = url
        trace.append("link")

    def finish(configuration, story_id, name, node, read, headers):
        assert name == "测试用例设计" and node == "node"
        assert pilot._values(read(), ["full_case_link"]) == {"full_case_link": url}
        trace.append("design_node")
        return "completed"

    monkeypatch.setattr(pilot.project, "project_headers", lambda: {})
    monkeypatch.setattr(pilot.project, "project_put_item", update)
    monkeypatch.setattr(pilot.generation, "create_design", generate)
    monkeypatch.setattr(pilot, "sync_bound_case", use_cases)
    monkeypatch.setattr(pilot.requirement_coverage, "review_gaps", lambda *_: [])
    monkeypatch.setattr(pilot.requirement_design, "completed_design", lambda *_: ({}, {"result": {"cases": [case]}}))
    monkeypatch.setattr(jobs, "_finish_node", finish)
    pending = pilot.advance_description(row, cfg, policy, story_reader=fetch)
    assert pending["status"] == "agiletc_design_persist_pending"
    assert pending["design"]["design_id"] == "design" and pending["case_count"] == 1
    assert trace == ["generate", "sync"] and fields["full_case_link"] == ""
    row["result"] = json.dumps(pending)
    result = pilot.advance_description(row, cfg, policy, story_reader=fetch)
    assert result["status"] == "completed"
    assert trace == ["generate", "sync", "sync", "link", "design_node"]
    assert result["agiletc_url"] == url and result["case_count"] == 1

    row["result"] = json.dumps(result)
    if embedded:
        material = DocumentMaterial(material.clauses, (DocumentImage("兜底示例", b"updated"),))
    else:
        fields["description"] += "\n修改后不再支持兜底。"
    assert pilot.advance_description(row, cfg, policy, story_reader=fetch)["status"] == "description_changed"
    assert trace == ["generate", "sync", "sync", "link", "design_node"]


@pytest.mark.parametrize('changed', ['precondition', 'steps', 'expected', 'truncated', 'duplicate', 'none'])
def test_resume_review_checks_exported_case_contents_not_just_titles(monkeypatch, changed):
    from task_server.services import requirement_command_jobs as jobs
    event = dict(title='分享', source='feishu', app_id='mobile', requirement_id='7', revision='r',
                 acceptance_criteria=['保存成功后出现提示'])
    source = dict(title='分享', figma_refs=[{'node_id': '1:2'}],
                  requirement_ref={key:event[key] for key in pilot.requirement_intake.IDS})
    policy = dict(design_node_name='测试用例设计', design_node_id='design', case_link_fields=['cases'],
                  agiletc={'case_id': 44}, prd_first={'finish_review_node':'review'})
    case = dict(id='C1', title='保存图片', precondition='有相册权限',
                steps=['点击去炫耀', '选择保存图片'], expected='提示保存成功')
    url = 'http://qa-agiletc.gongfudou.com/caseManager/1/44/undefined/0'
    children = [('前置条件', [('已取消权限' if changed=='precondition' else case['precondition'], [])]),
                ('执行步骤', [(step, []) for step in (['分享到微信'] if changed=='steps' else case['steps'])]),
                ('预期结果', [('提示失败' if changed=='expected' else case['expected'], [])])]
    branch = ('测试工作台生成用例', [(case['title'], [] if changed=='truncated' else children)])
    saved = ('分享', [('人工维护的原用例', []), branch] + ([branch] if changed=='duplicate' else []))
    calls = []
    monkeypatch.setattr(pilot, 'persisted_outline', lambda _:saved)
    monkeypatch.setattr(jobs, '_finish_node', lambda *a:'completed')
    def review(*args, **kwargs):
        calls.append('review')
        return {'status':'completed', 'review_node':'completed'}
    monkeypatch.setattr(jobs, '_finish_review_node', review)
    result = pilot._finish_synced_design({}, policy, event, source, {'agiletc_url':url},
                                         lambda:{}, {}, [case])
    assert calls == (['review'] if changed=='none' else [])
    assert result['status'] == ('completed' if changed=='none' else 'case_review_blocked')


@pytest.mark.parametrize('change', ['none', 'image', 'sheet', 'access'])
def test_pilot_prd_only_confirmation_pins_embedded_inputs(monkeypatch, change):
    import json
    row = dict(owner='owner',story='31',result='{}')
    cfg = dict(project_key='project',app_id='mobile',work_item_type_key='story',acceptance_field='wiki')
    policy = dict(aliases=['分享'], case_link_fields=['cases'], required_platforms=['android','ios'],
                  prd_first=dict(figma_field='figma',planning_version_id='52',focus='分享',allowed_nodes=['design']))
    item = dict(id=31,name='分享',current_nodes=[dict(id='design')],fields=[
        dict(field_key='planning_version',field_value=[52]),
        dict(field_key='wiki',field_value='https://tenant.feishu.cn/wiki/verified')])
    material = DocumentMaterial(['正文','表格 · 仅首次展示'], (DocumentImage('规则图', b'original'),))
    wiki = pilot.design_materials.feishu_wiki_acceptance
    monkeypatch.setattr(pilot.project, 'project_headers', lambda:{})
    monkeypatch.setattr(wiki, 'read_wiki_clauses', lambda _:['正文'])
    monkeypatch.setattr(wiki, 'read_wiki_material', lambda _:material)
    inputs = []
    def generate(scope, event, link):
        inputs.append((scope.get('prd_images'), event['acceptance_criteria'], link))
        return {'status':'design_busy'}
    monkeypatch.setattr(pilot.generation,'create_design',generate)
    def run():
        return pilot.advance(row, cfg, policy, story_reader=lambda *a:item)
    first = run()
    assert first['status'] == 'awaiting_design_confirmation'
    row['result'] = json.dumps({'prd_only_revision':first['confirmation_revision']})
    if change == 'sheet':
        material.clauses[1] = '表格 · 每次都展示'
    if change == 'image':
        material = DocumentMaterial(material.clauses, (DocumentImage('规则图', b'changed'),))
    if change == 'access':
        def denied(_):
            raise ValueError('prd_document_embedded_sheet_access_denied')
        monkeypatch.setattr(wiki,'read_wiki_material',denied)
    result = run()
    if change == 'none':
        assert inputs and inputs[0][0] == material.images and inputs[0][2] is None
        assert '仅首次展示' in ' '.join(inputs[0][1])
    elif change == 'access':
        assert result['status']=='awaiting_materials' and not inputs
    else:
        assert result['status']=='awaiting_design_confirmation' and not inputs
        assert first['confirmation_revision'] != result['confirmation_revision']
