import pytest

from task_server.services.requirement_agent_command import interpret, next_action


@pytest.mark.parametrize("intent,utterance", [
    ("run_tests", "帮我测一下多色线盒"),
    ("design_cases", "把多色线盒的需求输出一下测试用例"),
])
def test_interprets_command_with_model(intent, utterance):
    def model(command):
        assert command == utterance
        return {"intent": intent, "requirement": "多色线盒"}

    assert interpret(utterance, model=model) == (intent, "多色线盒")


def test_model_cannot_choose_a_stage_or_smuggle_a_requirement():
    with pytest.raises(ValueError):
        interpret("帮我测一下多色线盒", model=lambda _: {
            "intent": "run_tests", "requirement": "其他需求", "stage": "smoke",
        })


def test_live_stage_gates_execution():
    assert next_action("run_tests", "development") == "not_handed_off"
    assert next_action("run_tests", "smoke") == "prepare_and_run"
    assert next_action("run_tests", "unknown") == "stage_unverified"
    assert next_action("design_cases", "development") == "prepare_cases"


def test_reads_live_feishu_nodes_before_admitting_tests():
    from task_server.services.requirement_agent_command import inspect_requirement

    config = dict(project_key="proj", work_item_type_key="story", search_group={},
                  mode="development_design", current_node_ids=["dev"])

    def feishu(path, payload):
        item = {"id": 12, "name": "多色线盒检索优化", "project_key": "proj", "work_item_type_key": "story"}
        if path.endswith("/query"):
            assert payload["work_item_ids"] == [12]
            item["current_nodes"] = [{"id": "dev", "name": "开发"}]
        return {"data": [item]}

    result = inspect_requirement("帮我测多色线盒", [config], post=feishu, model=lambda _: {
        "intent": "run_tests", "requirement": "多色线盒",
    })
    assert result["status"] == "not_handed_off"
    assert result["nodes"] == ["开发"]


def test_completed_smoke_is_not_launched_again():
    from task_server.services.requirement_agent_command import inspect_requirement

    policy = {"p": {"3718": {"aliases": ["多色线盒"], "smoke_node_id": "smoke"}}}
    config = dict(project_key="p", work_item_type_key="story", app_id="app", mode="qa_build_smoke")

    def post(path, payload):
        assert path.endswith("/query")
        return {"data": [{"id": 3718, "project_key": "p", "work_item_type_key": "story",
                          "name": "多色线盒检索优化", "current_nodes": [{"id": "qa", "name": "QA"}],
                          "workflow_infos": {"workflow_nodes": [{"id": "smoke", "actual_finish_time": 42}]}}]}

    result = inspect_requirement("帮我测多色线盒", [config], post=post, policies=policy,
                                 model=lambda _: {"intent": "run_tests", "requirement": "多色线盒"})
    assert result["status"] == "smoke_already_completed"


@pytest.mark.parametrize("name", ["全局加载优化", "APP+Pad 全局加载优化"])
def test_registered_short_title_resolves_to_live_qa_without_resubmitting_smoke(name):
    from task_server.services.requirement_agent_command import inspect_requirement

    title = "APP+Pad 全局加载优化"
    config = dict(project_key="p", work_item_type_key="story", app_id="app",
                  mode="qa_build_smoke", current_node_ids=["standard-smoke"])
    policy = {"p": {"7169491764": {"aliases": [title]}}}

    def post(path, payload):
        assert path.endswith("/query")
        assert payload["work_item_ids"] == [7169491764]
        return {"data": [{"id": 7169491764, "project_key": "p", "work_item_type_key": "story",
                          "name": title, "current_nodes": [{"id": "qa", "name": "QA测试环境验证"}]}]}

    result = inspect_requirement(f"帮我测一下{name}，用最新的安卓包", [config],
                                 post=post, policies=policy,
                                 model=lambda _: {"intent": "run_tests", "requirement": name})
    assert result["requirement_id"] == 7169491764
    assert result["title"] == title
    assert result["nodes"] == ["QA测试环境验证"]
    assert result["status"] == "stage_ineligible"
    assert "QA" in result["reason"]


def test_plan_preview_returns_platforms_without_enqueuing(tmp_path, monkeypatch):
    import json
    from unittest.mock import Mock
    from task_server import requirement_design_http as http
    from task_server.services import requirement_agent_command, requirement_command_jobs, feishu_requirement_sync

    config = tmp_path / 'source.json'
    config.write_text(json.dumps([{'user_id': 'u'}]))
    policy = tmp_path / 'policy.json'
    policy.write_text(json.dumps({'project': {'7': {'required_platforms': ['android', 'ios']}}}))
    monkeypatch.setenv('MIDSCENE_FEISHU_REQUIREMENT_CONFIG', str(config))
    monkeypatch.setenv('MIDSCENE_REQUIREMENT_COMMAND_POLICY', str(policy))
    monkeypatch.setattr(feishu_requirement_sync, '_config', lambda _: None)
    monkeypatch.setattr(http, '_actor', lambda handler: ('u', 'tester'))
    monkeypatch.setattr(requirement_agent_command, 'inspect_requirement', lambda *a, **k: {
        'status': 'prepare_and_run', 'project': 'project', 'requirement_id': 7,
    })
    queue = Mock(return_value={'status': 'queued'})
    monkeypatch.setattr(requirement_command_jobs, 'enqueue', queue)
    handlers = {}

    def get(_):
        return lambda fn: fn

    def post(path):
        return lambda fn: handlers.setdefault(path, fn)

    http.register_routes(get, post)
    handler = Mock()
    handler._body.return_value = {'command': '帮我测试', 'preview': True}
    handlers[http.BASE + '/command'](handler, {})
    payload, code = handler._json.call_args.args
    assert code == 200 and payload['preview'] is True
    assert payload['platforms'] == ['android', 'ios']
    queue.assert_not_called()

    handler._body.return_value = {'command': '帮我测试'}
    handlers[http.BASE + '/command'](handler, {})
    queue.assert_called_once()


def test_specified_build_requires_literal_build_and_explicit_close_words():
    from task_server.services.requirement_agent_command import parse_command
    command = "用 Android Build 524 回归多色线盒，保留证据关闭缺陷 #7184762776"
    sample = dict(intent="regress_build", requirement="多色线盒", build="Build 524",
                  platform="Android", defect="7184762776")
    assert parse_command(command, model=lambda _: sample)[2] == {
        "sequence": 524, "platform": "android", "issue": 7184762776,
    }
    utterance = "用 Android Build 524 回归多色线盒，通过后关闭缺陷 #7184762776"
    assert parse_command(utterance, model=lambda _: dict(
        sample, requirement="回归多色线盒", platform="android", defect="#7184762776",
    )) == ("regress_build", "多色线盒", {"sequence": 524, "platform": "android", "issue": 7184762776})
    with pytest.raises(ValueError):
        parse_command(command, model=lambda _: dict(sample, build="Build 525"))
    with pytest.raises(ValueError):
        parse_command(command.replace("关闭", ""), model=lambda _: sample)
    with pytest.raises(ValueError):
        parse_command(command, model=lambda _: dict(intent="run_tests", requirement="多色线盒"))


def test_api_only_command_cannot_be_routed_to_ui_or_write_nodes():
    from task_server.services.requirement_agent_command import parse_command

    command = '只测得勋章送耗材方案的接口，生成并执行'
    with pytest.raises(ValueError, match='api_test_intent_required'):
        parse_command(command, model=lambda _: {'intent': 'design_cases', 'requirement': '得勋章送耗材方案'})
    assert parse_command(command, model=lambda _: {'intent': 'run_api_tests', 'requirement': '得勋章送耗材方案'}) == (
        'run_api_tests', '得勋章送耗材方案', None)


def test_api_command_uses_prd_version_before_mobile_handoff():
    from task_server.services.requirement_agent_command import inspect_requirement

    title = "得勋章送耗材方案"
    config = dict(project_key="p", app_id="app", work_item_type_key="story",
                  mode="development_design", current_node_ids=["dev"])
    policy = {"p": {"12": {"aliases": [title], "api_test": {"environment": "测试环境-腾讯云"}}}}

    def post(path, payload):
        assert path.endswith("/query")
        assert "planning_version" in payload["fields"]
        return {"data": [{"id": 12, "project_key": "p", "work_item_type_key": "story",
                          "name": title, "current_nodes": [{"id": "review", "name": "需求评审"}],
                          "fields": [{"field_key": "planning_version", "field_value": [24]}]}]}

    command = "在 QA 只测得勋章送耗材方案的接口，按 PRD 生成用例并执行"
    model = lambda _: {"intent": "run_api_tests", "requirement": title}
    result = inspect_requirement(command, [config], post=post, policies=policy, model=model)
    assert result["status"] == "prepare_api_tests"
    assert result["selection"] == {"planning_version_id": "24"}
    del policy["p"]["12"]["api_test"]
    assert inspect_requirement(command, [config], post=post, policies=policy, model=model)[
        "status"] == "api_scope_unconfigured"


def test_api_candidate_rejects_out_of_scope_or_mutating_requests():
    from types import SimpleNamespace
    from task_server.services.requirement_api_command import scoped_candidate

    path = "/print3d/api/v1/point/total"
    case = SimpleNamespace(
        project_id="home", origin="ai", request={"method": "GET", "path": path},
        dependencies=[], processing={},
    )
    assert scoped_candidate(case, "home", path)
    assert not scoped_candidate(case, "other", path)
    case.request["method"] = "POST"
    assert not scoped_candidate(case, "home", path)
    case.request["method"] = "GET"
    case.processing["setup_steps"] = [{"request": {"method": "POST"}}]
    assert not scoped_candidate(case, "home", path)


def test_prd_catalog_checks_fail_if_the_amount_is_zero_or_missing():
    from jsonschema import Draft202012Validator
    from task_server.services.requirement_api_command import business_assertions

    clauses = ['500积分兑换20-5元优惠券', '1000积分兑换39-10元优惠券', '2000积分兑换69-20元优惠券']
    rules = [Draft202012Validator(schema) for _, schema in business_assertions('coupon_tiers', clauses)]
    entries = [{'costPoints': x, 'thresholdAmount': y, 'faceValue': z, 'productType': 'coupon'}
               for x, y, z in [(2000, 69, 20), (500, 20, 5), (1000, 39, 10)]]
    response = {'data': {'records': entries}}
    assert all(rule.is_valid(response) for rule in rules)
    entries[0]['thresholdAmount'] = 0
    assert [rule.is_valid(response) for rule in rules] == [True, True, False]
    entries[0]['thresholdAmount'] = 69
    entries.append(dict(entries[0]))
    assert not rules[-1].is_valid(response)


def test_plain_workbench_command_reaches_real_request_builder(monkeypatch):
    import json
    from unittest.mock import MagicMock
    from task_server.services import requirement_design_model as design, requirement_agent_command as agent

    command = '帮我测一下 NPS+问卷调研（APP、Pad）'
    opener = MagicMock()
    response = opener.open.return_value.__enter__.return_value
    parsed = dict(intent='run_tests', requirement=command.split(' ')[1])
    response.read.return_value = json.dumps(dict(choices=[dict(finish_reason='stop',
        message=dict(content=json.dumps(parsed)))])).encode()
    monkeypatch.setattr(design.urllib.request, 'build_opener', lambda *_: opener)
    monkeypatch.setattr(design, 'dashscope_api_key', lambda: 'mock')
    monkeypatch.setattr(design, 'dashscope_base_url', lambda: 'https://dashscope.aliyuncs.com/compatible-mode/v1')
    assert agent.parse_command(command) == ('run_tests', parsed['requirement'], None)
    messages = json.loads(opener.open.call_args.args[0].data)['messages']
    assert messages[-1] == {'role':'user','content':[{'type':'text','text':command}]}


def test_explicit_run_can_identify_untagged_story_without_granting_execution():
    from task_server.services.requirement_agent_command import inspect_requirement
    config = dict(project_key='p', app_id='app', work_item_type_key='story', search_group={'scope':'mine'},
                  mode='qa_build_smoke', current_node_ids=['state_65'], title_contains='【APP】')
    title = 'NPS+问卷调研（APP、Pad）'
    records = [dict(id=7227905793, name=title, project_key='p', work_item_type_key='story',
                    current_nodes=[dict(id='state_65',name='测试冒烟')])]

    def post(path, payload):
        if path.endswith('/search/params'):
            assert payload['search_group'] == config['search_group']
        else:
            assert path.endswith('/query') and payload['work_item_ids'] == sorted(r['id'] for r in records)
        return {'data':records}

    def run(text, intent='run_tests', policies=None, parsed=None):
        return inspect_requirement('帮我测一下 '+text, [config], post=post, policies=policies or {'p':{}},
                                   model=lambda _:dict(intent=intent,requirement=parsed or text))

    result = run(title)
    assert result['status'] == 'command_story_policy_unconfigured'
    assert result['requirement_id'] == 7227905793 and result['nodes'] == ['测试冒烟']
    assert run('nps+问卷调研 (APP、PAD)')['requirement_id'] == 7227905793
    assert run(title,'design_cases')['status'] == 'requirement_not_found'
    assert run('NPS')['status'] == 'requirement_not_found'
    assert run(title, parsed='NPS+问卷调研(APP、Pad)')['requirement_id'] == 7227905793
    with pytest.raises(ValueError, match='unclear_requirement'):
        run(title, parsed='NPS问卷调研(APP、Pad)')
    mapped = {'p':{'7227905793':dict(smoke_node_id='state_65')}}
    assert run(title, policies=mapped)['status'] == 'command_title_outside_execution_scope'
    mapped['p']['7227905793']['aliases'] = [title]
    records[0]['fields'] = [dict(field_key='planning_version', field_value=[10])]
    assert run(title, policies=mapped)['status'] == 'prepare_and_run'
    records.append(dict(records[0],id=72))
    assert run(title)['status'] == 'ambiguous_requirement'
