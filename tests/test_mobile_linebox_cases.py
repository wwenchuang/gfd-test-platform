import pytest
import yaml
from task_server.services import mobile_linebox_cases as box
from task_server.services.ui_case_compiler import compile_ui_case


@pytest.mark.parametrize('platform', ['android', 'ios'])
@pytest.mark.parametrize('cid', box.TITLES)
def test_linebox_generated_script_compiles_for_target(platform, cid):
    cases = [dict(id=cid,title=box.TITLES[cid])]
    box.attach(cases, platform)
    script = cases[0]['scripts'][platform]
    target = dict(ok=True, platform=platform, app_id='com.kfb.model',
        target_package='com.kfb.model' if platform=='android' else 'com.kfb.3d',
        platform_mappings={'android':'com.kfb.model','ios':'com.kfb.3d'},
        capabilities=dict(android_baseline=True,ui_execution_contract='ui-v1',
                          ui_actions=['launch','aiTap','aiInput','aiAssert','aiWaitFor','aiScroll']))
    result = compile_ui_case({'yaml_content':script['yaml_content']}, target)
    assert result['ok'] and script['ready']
    tasks = yaml.safe_load(result['yaml_content'])['tasks']
    assert all(t['flow'][0]['launch'] == target['target_package'] for t in tasks)
    assert len(tasks) == (2 if cid=='C6' else 1)
    assert not any('开始打印' in s.get('aiTap','') for t in tasks for s in t['flow'])


def test_gate_is_specific_to_evidence_and_case():
    facts = dict(bound=False,selected=False,current_name='QA设备',device_type='EP7',
                 samples={key:{'valid':True} for key in box.MODELS})
    assert box.assess('C4',facts) and not box.assess('C6',facts)
    facts['samples']['mono'] = dict(valid=False,name='样例',sn='123')
    assert '123' in box.assess('C6',facts)[0]
    cases = [dict(id='C6', title='另一项需求')]
    box.attach(cases, 'ios')
    assert 'scripts' not in cases[0]


def test_second_visit_needs_success_on_same_phone():
    snap = dict(snapshot_id='s', metadata=dict(source_id=box.SOURCE,design_case='C4'),source_yaml=box.compile_case('C4','ios')['yaml_content'])
    attempt=dict(snapshot_id='s',device_id='p',runner_id='r',attempt_no=1,status='passed',job_id='j')
    batch=dict(snapshots=[snap],case_attempts=[attempt])
    assert box.first_visit(batch,attempt)=='passed'
    assert box.first_visit(batch,dict(attempt,device_id='other'))=='missing'
    attempt['status']='failed'
    assert box.first_visit(batch,attempt)=='missing'


def test_missing_fixture_counts_as_not_executed_in_release_report():
    from task_server.services.ui_report_presentation import build_presentation
    row=dict(case_id='C4',status='failed',block_code='fixture_preflight',block_message='设备未绑定')
    view=build_presentation(dict(attempts=[row]))
    assert view['executed_cases']==view['failed_count']==0
    assert view['incomplete_count']==1 and view['coverage'][0]['result'].startswith('预检阻塞')


def test_first_visit_and_return_are_generated_even_if_editor_changes_suffix_and_id():
    generated=[dict(id='story-step-2',title='EP7无多色线盒单盘多色模型二次进入不弹提示验证')]
    box.attach(generated,'ios')
    source=generated[0]['scripts']['ios']['yaml_content']
    assert box.scope_case(dict(metadata=dict(source_id=box.SOURCE,design_case='story-step-2'),source_yaml=source))=='C5'


@pytest.mark.parametrize(('station', 'expected'), [
    ({'matlStationInfo': None}, '未返回线盒'),
    ({'matlStationInfo': {'slots': []}}, '已返回线盒信息'),
    ({}, '未上报'),
])
def test_real_devices_info_field_controls_first_visit(monkeypatch, station, expected):
    from types import SimpleNamespace
    from task_server.services import puzzle_preset_api
    from task_server.api_testing.executor import HttpExecutor
    device = dict(mac=box.RELEASE_PRINTER, selected=True, deviceType='EP7', sn='qa-device')
    sn, name, color, count = box.MODELS['one']
    model = dict(sn=sn, modelName=name, colorfulType=color, components=[dict(objLoadMode='ORIGINAL')] * count)
    fixtures = {'devices/list': [device], 'devices/info': {**device, **station}, 'model/detail': model}
    base = 'https://qa-print.wisebeginner3d.com/app'
    rt = SimpleNamespace(base_url_for=lambda _: base, headers={})
    monkeypatch.setattr(puzzle_preset_api, '_authorized_runtime', lambda *_: (None, rt))

    def read(self, method, url, *args, **kwargs):
        assert method == 'GET' and kwargs['authorized_base'] == base
        endpoint = url.split('/v1/')[1].partition('?')[0]
        return SimpleNamespace(status_code=200, json_body={'code': 0, 'data': fixtures[endpoint]})

    monkeypatch.setattr(HttpExecutor, '_request', read)
    facts = box.read_fixtures('qa', ['C4'], box.RELEASE_PRINTER)
    assert facts['station_status'] == expected
    assert bool(box.assess('C4', facts)) == (expected != '未返回线盒')


def test_release_requires_current_distinct_business_scenarios_after_regeneration():
    from task_server.services.mobile_multicolor_filters import reviewed_linebox_plan
    smoke = dict(id='C1', title='推荐页模型筛选')
    cases = [dict(id='generated-'+k, title=v) for k,v in box.TITLES.items()]
    plan = reviewed_linebox_plan([smoke, *reversed(cases)], 'ios', box.RELEASE_PRINTER)
    assert [item['id'] for item in plan] == ['C1', 'generated-C4', 'generated-C5', 'generated-C6']
    with pytest.raises(ValueError, match='缺少.*单盘多色模型二次进入'):
        reviewed_linebox_plan([smoke, cases[0], *cases[2:]], 'ios', box.RELEASE_PRINTER)
    with pytest.raises(ValueError, match='生成重复'):
        reviewed_linebox_plan([smoke, *cases, dict(cases[0], id='duplicate')], 'ios', box.RELEASE_PRINTER)


def test_server_preflight_survives_runner_result_and_appears_in_report(tmp_path):
    from tests.test_ui_execution_store import prepared
    from task_server.services.ui_execution_store import UiExecutionStore
    from task_server.services.ui_report_presentation import build_presentation
    store = UiExecutionStore(tmp_path / 'ui.sqlite3')
    batch = store.create_batch(prepared())
    attempt = batch['case_attempts'][0]
    facts = dict(current_name='本轮 EP7', station_status='未返回线盒',
                 samples={'one': dict(name='多色方块', components=1)})
    assert store.reserve_attempt(attempt['attempt_id'], fixture_preflight=facts)
    job = attempt['dispatch_key']
    store.link_job(job, job)
    token = store.claim_attempt(job)
    store.record_attempt_event(job, 1, dict(type='result', status='passed', execution_stopped=True,
                                           runner_id='r1', device_id='d1', ui_claim_token=token))
    completed = store.get_batch(batch['ui_batch_id'])['case_attempts'][0]
    assert completed['result']['fixture_preflight'] == facts
    view = build_presentation({'attempts': [completed]})
    assert '多色方块（1 个组件）' in view['coverage'][0]['scenario']


@pytest.mark.parametrize('platform', ['android', 'ios'])
def test_first_hint_checks_offer_then_closes_without_opening_store(platform):
    source = box.compile_case('C4', platform)['yaml_content']
    flow = yaml.safe_load(source)['tasks'][0]['flow']
    hint = next(i for i, action in enumerate(flow) if '去看看' in action.get('aiAssert', ''))
    taps = [action['aiTap'] for action in flow[hint + 1:] if 'aiTap' in action]
    assert len(taps) == 1 and '关闭叉号' in taps[0]
    assert '去看看' not in taps[0] and '前往商城' not in taps[0]
    assert '画布中可见模型' in flow[-1]['aiAssert']



def test_december_scope_excludes_old_layout_but_preserves_first_hint_and_history():
    source = dict(id=box.SOURCE, requirement_ref=dict(requirement_id=box.STORY),
                  clauses=[dict(id='P4'), dict(id='P7')])
    assert [c['id'] for c in box.reviewed_source(source)['clauses']] == ['P4']
    assert len(source['clauses']) == 2
    assert box.reviewed_source(dict(source, id='other'))['clauses'] == source['clauses']
    result = dict(points=[dict(id='x', refs=['P4']),dict(id='y', refs=['P7'])],
                  cases=[dict(id='new',title=box.TITLES['C4'],point_ids=['x']),
                         dict(id='old',title=box.RETIRED_TITLE,point_ids=['y'])])
    box.apply_reviewed_design(result)
    assert [c['id'] for c in result['cases']] == ['new']
    legacy = dict(snapshot_id='old',metadata=dict(source_id=box.SOURCE),
                  source_yaml='线盒验收预检及验证 · '+box.RETIRED_TITLE)
    result = box.preflight(dict(snapshots=[legacy],case_attempts=[dict(snapshot_id='old',status='queued')]))
    assert result['C7'][0] == [box.SCOPE_NOTE]
