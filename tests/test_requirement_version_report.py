import pytest

from task_server.services import requirement_version_report as version_reports


VERSION = '7179594649'
KIND = '63837faeded0c922f1798e37'
LINK = f'https://project.feishu.cn/y99fwz/{KIND}/detail/{VERSION}'
CONFIG = {'project_key': 'project', 'work_item_type_key': 'story', 'app_id': 'com.kfb.model',
          'search_group': {'search_params': [{'param_key': 'owner'}]}}


def test_version_command_routing_leaves_story_commands_alone():
    assert version_reports.command_reference('生成 QA 报告 ' + LINK) == {'id': VERSION, 'kind': KIND, 'slug': 'y99fwz'}
    assert version_reports.command_reference('生成智小白 2.0.6 的版本测试报告，包含所有需求和缺陷')['number'] == '2.0.6'
    assert version_reports.command_reference('生成版本 7179594649 的测试报告') == {'id': VERSION}
    assert version_reports.command_reference('给这条需求出 QA 报告 https://project.feishu.cn/y99fwz/story/detail/7164507881') is None
    with pytest.raises(ValueError, match='一个版本'):
        version_reports.command_reference(f'生成 QA 报告 {LINK} {LINK[:-1]}0')


def field(key, value):
    return {'field_key': key, 'field_value': value}


def item(id, kind, name, fields=(), **extra):
    return dict(id=id, work_item_type_key=kind, project_key='project', simple_name='y99fwz',
                name=name, fields=list(fields), **extra)


@pytest.mark.parametrize('exclusion', ['', '，剔除需求 ep7', '，排除 不存在'])
def test_reads_entire_version_and_summarizes_acceptance_and_cases(exclusion):
    link = 'http://qa-agiletc.gongfudou.com/caseManager/1/3718/undefined/0'
    stories = [item(i, 'story', 'ep7 设备状态优化' if i == 7 else f'需求 {i}',
                    [field('planning_version', [int(VERSION)]), field('field_cases', {'link': link}),
                     field('description', '验证搜索结果的过滤与排序。')] if i == 1 else
                    [field('planning_version', [int(VERSION)])],
                    current_nodes=[{'name':'生产验收'}] if i == 1 else []) for i in range(1, 8)]
    defect_field = 'discovery_version'
    defects = [item(9, 'issue', '旧构建回归缺陷', [field(defect_field, [int(VERSION)])],
                    work_item_status={'state_key': 'OPEN'}),
               item(10, 'issue', '已关闭缺陷', [field(defect_field, [int(VERSION)]),
                    field('_field_linked_story', 7), field('severity', {'label':'一般'}),
                    field('priority', {'label':'P0'})], sub_stage='closed')]
    calls = []

    def post(path, payload):
        calls.append((path, payload))
        if path.endswith(f'/{KIND}/query'):
            return {'data': [item(VERSION, KIND, '智小白3D-V2.0.6')]}
        if path.endswith('/field/all'):
            if payload['work_item_type_key'] == 'issue':
                pytest.fail('标准缺陷无需读取无权限的字段目录')
            return {'data': [{'field_key':'field_cases','field_name':'全量用例'}]}
        criteria = payload['search_group']['search_params']
        key = 'planning_version' if '/story/' in path else defect_field
        assert criteria == [{'param_key':key, 'operator':'HAS ANY OF', 'value':[int(VERSION)]}]
        if '/story/' in path:
            assert payload['expand'] == {'need_workflow': True}
        rows = stories if '/story/' in path else defects
        return {'data': rows, 'pagination': {'total': len(rows)}}

    reference = version_reports.command_reference('生成版本测试报告 ' + LINK + exclusion)
    report = version_reports.collect(reference, [CONFIG],
                                     post=post, headers={'X-USER-KEY':'u'}, policies={},
                                     defect_kind=lambda _: 'issue',
                                     read_cases=lambda _: (('根',[('搜索', [('测试步骤',[('点击',[])]),('预期结果',[('呈现',[])])])]), 'digest'))
    if '不存在' in exclusion:
        assert report['status'] == 'version_report_exclusion_unresolved'
        assert 'version_report' not in report
        return
    assert report['status'] == 'version_report_ready'
    report = report['version_report']
    if exclusion:
        assert [row['title'] for row in report['excluded_requirements']] == ['ep7 设备状态优化']
        assert len(report['requirements']) == 6
        assert report['defects']['count'] == 1
        assert [bug['id'] for bug in report['defects']['items']] == ['9']
        assert 'ep7' not in ' '.join(report['conclusion']['pending'])
        return
    assert len(report['requirements']) == 7
    assert report['requirements'][-1]['title'] == 'ep7 设备状态优化'
    first = report['requirements'][0]
    assert first['acceptance'] == {'stage':'验收中','testing_complete':True}
    assert first['cases'] == {'status':'ready','count':1}
    assert first['summary'] == '验证搜索结果的过滤与排序。'
    assert 'runs' not in first and 'url' not in first
    assert report['case_count'] == 1
    assert report['conclusion']['title'] == '测试结论待确认'
    assert report['requirements'][6]['cases']['status'] == 'missing'
    assert report['defects']['count'] == 2
    assert report['defects']['status'] == 'ready'
    assert report['defects']['states'] == {'处理中': 1, '已关闭': 1}
    assert report['defects']['items'][1] == dict(id='10', title='已关闭缺陷', state='已关闭',
                                                 priority='P0', severity='一般')
    assert any(path.endswith('/issue/search/params') for path, _ in calls)


def test_partial_pagination_and_wrong_slug_never_claim_full_counts():
    with pytest.raises(version_reports.project.ProjectUnavailable, match='version_report_page'):
        list(version_reports._version_rows(lambda *_: {'data':[], 'pagination':{'total':7}}, CONFIG, VERSION, 'planning_version', []))
    result = version_reports.collect({'id': VERSION, 'kind': KIND, 'slug': 'outside'}, [CONFIG],
        post=lambda *_: {'data':[item(VERSION, KIND, '同名版本')]}, headers={'X-USER-KEY':'u'}, policies={},
        defect_kind=lambda _: pytest.fail('错误空间不读缺陷'), read_cases=lambda _: pytest.fail('错误空间不读用例'))
    assert result['status'] == 'version_report_not_found'


def test_version_execution_keeps_latest_build_and_reports_evidence_gaps():
    from task_server.services.requirement_version_execution import summarize

    batches = {}

    def release(story, platform, version, build, smoke, regression, *, project='project'):
        package = 'com.kfb.model' if platform == 'android' else 'com.kfb.3d'
        scope = dict(requirement_id=story, package=package, platform=platform, version=version, code=str(build),
                     build=str(build), message_id='notice-' + str(build),
                     proof=dict(project_key=project, planning_version_ids=[VERSION]))
        ids = []
        for status in (smoke, regression):
            if status is None:
                ids.append(None)
                continue
            identifier = f'uib_{len(batches):032x}'
            batches[identifier] = dict(
                app_id='com.kfb.model', owner_user_id='owner', status='failed' if status == 'blocked' else status,
                selection={'expected_build': dict(package=package, version_name=version, version_code=str(build),
                                                 build_id=scope['message_id'], environment='qa')},
                created_ns=build, finished_ns=1_000_000, execution_settled=True, report_status='ready', report_revision='a'*64,
                case_attempts=[dict(platform=platform, job_id='test', status='failed' if status == 'blocked' else status,
                                    block_code='fixture_preflight' if status == 'blocked' else '')])
            ids.append(identifier)
        return scope, 'finished', *ids, True

    exact_old = release('7', 'android', '2.0.6', 523, 'passed', 'passed')
    exact_latest = release('7', 'android', '2.0.6', 528, 'passed', None)
    older_ios = release('7', 'ios', '2.0.4', 235, 'passed', 'blocked')
    wrong_project = release('7', 'ios', '2.0.6', 80, 'passed', 'passed', project='other')
    excluded = release('9', 'ios', '2.0.6', 81, 'passed', 'passed')
    unverified = release('8', 'ios', '2.0.6', 82, 'passed', None)
    batches[unverified[2]]['selection']['expected_build']['version_code'] = 'unrelated'
    retried = batches[exact_latest[2]]
    retried['status'] = 'failed'
    retried['case_attempts'].insert(0, dict(retried['case_attempts'][0], attempt_no=1, status='failed'))
    retried['case_attempts'][1]['attempt_no'] = 2
    for attempt in retried['case_attempts']:
        attempt['case_id'] = 'same-case'
    command_run = dict(
        builds=[dict(platform='android', package='com.kfb.model', version_name='2.0.6', version_code='528',
                     build_id='notice-528')],
        smoke=[{'batches': [dict(platform='android', ui_batch_id=exact_latest[2])]}])
    result = summarize(
        'owner', 'project', VERSION, '2.0.6', ['7', '8'],
        {'com.kfb.model': dict(android='com.kfb.model', ios='com.kfb.3d')},
        [exact_latest, exact_old, older_ios, wrong_project, excluded, unverified],
        [('7', 'com.kfb.model', command_run)], batches.get)
    android = result['summary']['android']
    assert android['smoke']['case_counts']['passed'] == android['smoke']['verified'] == 1
    assert android['smoke']['failed_batches'] == 1
    assert android['smoke']['missing'] == 1
    assert android['regression']['verified'] == 0 and android['regression']['missing'] == 2
    assert result['coverage']['7']['android']['references'][0]['phases']['regression']['id'] == exact_old[3]
    assert result['summary']['ios']['smoke']['unverified'] == 1
    assert result['summary']['ios']['smoke']['verified'] == 0
    assert result['coverage']['7']['ios']['references'][0]['phases']['regression']['case_counts']['blocked'] == 1
    assert result['coverage']['8']['ios']['phases']['smoke'] == {'status': 'unverified'}

    requirements = [dict(id=story, title=story, acceptance=dict(stage='验收完成', testing_complete=True),
                         cases=dict(status='ready', count=1)) for story in ('7', '8')]
    defects = dict(status='ready', count=0)
    conclusion = version_reports._conclusion(requirements, defects, execution=result)
    assert conclusion['verdict'] == '待确认'
    assert '目标版本有 1 个批次终态为失败。' in conclusion['pending']
    assert '有 7 处缺少可核验的目标版本批次' in ' '.join(conclusion['pending'])


def test_version_preview_and_submit_bypass_single_requirement_jobs(monkeypatch, tmp_path):
    from unittest.mock import Mock

    from task_server import requirement_design_http as http
    from task_server.services import feishu_requirement_sync, requirement_agent_command, requirement_command_jobs

    config = tmp_path / 'source.json'
    config.write_text('[{"user_id":"u"}]')
    monkeypatch.setenv('MIDSCENE_FEISHU_REQUIREMENT_CONFIG', str(config))
    monkeypatch.delenv('MIDSCENE_REQUIREMENT_COMMAND_POLICY', raising=False)
    monkeypatch.setattr(feishu_requirement_sync, '_config', lambda _: None)
    monkeypatch.setattr(http, '_actor', lambda _: ('u', 'tester'))
    monkeypatch.setattr(requirement_agent_command, 'inspect_requirement', Mock(side_effect=AssertionError))
    monkeypatch.setattr(requirement_command_jobs, 'enqueue', Mock(side_effect=AssertionError))
    read = Mock(return_value={'status': 'version_report_ready', 'version_report': {'id': VERSION}})
    monkeypatch.setattr(version_reports, 'read', read)
    export = Mock(return_value={'filename':'draft.docx','base64':'file'})
    monkeypatch.setattr(version_reports, 'word_export', export)
    handlers = {}
    http.register_routes(lambda _: lambda fn: fn, lambda path: lambda fn: handlers.setdefault(path, fn))
    for preview in (True, False):
        handler = Mock()
        handler._body.return_value = {'command': f'生成 QA 报告 {LINK}', 'preview': preview}
        handlers[http.BASE + '/command'](handler, {})
        payload, code = handler._json.call_args.args
        assert code == 200 and payload['preview'] is preview
        assert payload['version_report'] == {'id': VERSION}
        assert ('report_document' in payload) is (not preview)
    assert read.call_count == 2
    export.assert_called_once_with({'id': VERSION})


def test_platform_design_requires_same_source_and_revision():
    ref = {'requirement_id':'7', 'source':'feishu-project:project', 'app_id':'com.kfb.model', 'revision':'r1'}
    source = {'id':'a'*64, 'requirement_ref':ref}
    proof = {'requirement_id':'7','source_origin':ref['source'],'source_revision':'r1',
             'source_id':source['id'],'design_id':'b'*32}
    run = {'id':'c'*32,'result':{'cases':[{'title':'加载超时','precondition':'打开应用',
                                                   'steps':['进入首页'],'expected':'显示加载反馈'}]}}
    result = version_reports._verified_platform_cases(source,run,proof,ref['app_id'])
    assert result['status'] == 'platform_design'
    assert result['items'][0]['steps'] == ['进入首页']
    assert result['design_id'] == 'c'*32 and result['reference_design_id'] == 'b'*32
    assert not version_reports._verified_platform_cases(source,run,dict(proof,source_revision='old'),ref['app_id'])


def test_word_export_leads_with_conclusion_and_omits_detailed_evidence():
    from base64 import b64decode
    from io import BytesIO
    from zipfile import ZipFile

    report = dict(id=VERSION, title='智小白3D-V2.0.6', checked_at=1796892000000, url=LINK, evidence_status='ready',
                  requirements=[dict(title='加载优化', url=LINK,
                    acceptance=dict(stage='验收中',testing_complete=True),
                    cases=dict(status='platform_design',count=1,items=[dict(name='加载超时',scenario=[],steps=['打开首页'],expected=['显示加载反馈'])]),
                    runs=[dict(platform='android',build=528,batches={'regression':{'status':'failed'}})])],
                  case_count=1, defects=dict(status='ready', count=1, states={'待验证':1},
                               items=[dict(id='7',title='加载异常',state='待验证',severity='一般')]))
    report['conclusion'] = version_reports._conclusion(report['requirements'], report['defects'])
    document = version_reports.word_export(report)
    assert document['filename'].endswith('.docx')
    with ZipFile(BytesIO(b64decode(document['base64']))) as archive:
        assert archive.testzip() is None
        body = archive.read('word/document.xml').decode()
    for required in ('智小白3D-V2.0.6', '待确认', '测试完成，验收推进中', '加载优化', '已归档用例 1 条', '待验证 1 条', '加载异常'):
        assert required in body
    assert body.index('测试结论') < body.index('测试范围')
    for unwanted in (LINK, '加载超时', '打开首页', '显示加载反馈', '未通过', '528'):
        assert unwanted not in body


def test_acceptance_uses_verified_workflow_and_keeps_pending_stages_separate():
    current = {'current_nodes': [{'name':'产品生产验收'}]}
    validation_done = {'workflow_infos': {'workflow_nodes': [
        {'name':'qa 测试环境验证','actual_finish_time':1}]}}
    server = {'current_nodes':[{'name':'结束'}], 'workflow_infos': {'workflow_nodes': [
        {'name':'业务Server测试','actual_finish_time':1}, {'name':'业务Server上线','actual_finish_time':2}]}}
    assert version_reports._acceptance(current) == {'stage':'验收中','testing_complete':True}
    assert version_reports._acceptance({**validation_done, 'current_nodes':[{'name':'QA测试环境验证'}]}) == {
        'stage':'测试中','testing_complete':False}
    assert version_reports._acceptance(server) == {'stage':'服务端已上线','testing_complete':True}
    assert version_reports._acceptance({'current_nodes':[{'name':'需求评审'}]})['testing_complete'] is False


def test_exclusions_resolve_exact_before_prefix_and_fail_on_ambiguity():
    rows = {
        '1234567': {'title': 'EP7 设备状态优化'},
        '1234568': {'title': 'EP7 设备配网'},
        '1234569': {'title': 'EP70 设备状态优化'},
    }
    reference = version_reports.command_reference(
        '生成智小白3D 2.0.6版本测试报告，不纳入本轮测试「EP7 设备状态优化」、1234568')
    assert reference['number'] == '2.0.6'
    assert reference['exclude'] == ['EP7 设备状态优化', '1234568']
    assert version_reports._excluded_stories(rows, reference['exclude']) == {'1234567', '1234568'}
    assert version_reports._excluded_stories(rows, ['EP7']) is None
    assert version_reports._excluded_stories(rows, ['EP70']) == {'1234569'}


def test_coverage_uses_business_topics_without_copying_case_metadata():
    cases = {'items': [
        {'name': 'TC-001 [P0] 捏捏乐首页双入口可见性校验 [P0] flow:entry', 'steps': ['点击首页']},
        {'name': 'TC-002 [P1] 验证笔帽样式选择与选中态反馈 [P1] flag=冒烟'},
    ]}
    assert version_reports._coverage('', cases) == '主要覆盖捏捏乐首页双入口可见性、笔帽样式选择与选中态反馈。'


def test_test_verdict_distinguishes_completed_stage_from_open_defects():
    row = {'title':'搜索优化', 'acceptance':{'stage':'验收中','testing_complete':True},
           'cases':{'status':'ready','count':1}}
    defects = {'status':'ready','count':2,'states':{'已关闭':1,'处理中':1}}
    verdict = version_reports._conclusion([row], defects)
    assert verdict['verdict'] == '待确认'
    assert any('1 条缺陷尚未关闭' in line for line in verdict['pending'])
    requested = version_reports._conclusion([row], defects, requested='通过')
    assert requested['manual_verdict'] == '通过' and requested['verdict'] == '待确认'
    row['acceptance'] = {'stage':'测试中','testing_complete':False}
    assert version_reports._conclusion([row], defects, requested='通过')['verdict'] == '待确认'


def test_explicit_verdict_and_exclusion_can_be_requested_together():
    reference = version_reports.command_reference(
        '生成智小白3D 2.0.6 版本测试报告，剔除 EP7，测试结论：✅通过')
    assert reference['number'] == '2.0.6' and reference['exclude'] == ['EP7'] and reference['verdict'] == '通过'


def test_text_report_matches_home_and_shared_and_preserves_scope(monkeypatch):
    shared_id = '7179594650'
    other_id = '7179594651'
    rows = [dict(id=VERSION, title='智小白3D-V2.0.6', link=LINK),
            dict(id=shared_id, title='智小白3D共享-V2.0.6', link=LINK.replace(VERSION, shared_id)),
            dict(id=other_id, title='其他产品-V2.0.6', link=LINK.replace(VERSION, other_id))]
    monkeypatch.setattr(version_reports.versions, 'collect', lambda *args: {'versions':rows})

    def post(path, payload):
        assert path.endswith('/query')
        identifier = str(payload['work_item_ids'][0])
        name = next(row['title'] for row in rows if row['id'] == identifier)
        return {'data':[item(identifier, KIND, name)]}

    def resolve(command):
        return version_reports._release(version_reports.command_reference(command),
                                        [CONFIG], post, {'X-USER-KEY':'user'}, {})

    home, reason = resolve('生成家用智小白3D 2.0.6 版本测试报告')
    assert reason is None and home[0]['id'] == VERSION
    shared, reason = resolve('生成智小白3D 2.0.6 共享版本测试报告')
    assert reason is None and shared[0]['id'] == shared_id
    exact, reason = resolve('生成智小白3D-V2.0.6版本测试报告')
    assert reason is None and exact[0]['id'] == VERSION
    result, reason = resolve('生成2.0.6版本测试报告，剔除EP7，测试结论：通过')
    assert reason == 'version_report_ambiguous' and len(result) == 3
    assert all(row['command'].endswith('，剔除需求 EP7，测试结论：通过') for row in result)
