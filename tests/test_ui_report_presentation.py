"""Release-approval reports use frozen business coverage, not action transcripts."""
from copy import deepcopy
from task_server.services import ui_report_presentation as presentation


def snapshot(status='passed'):
    return {'app_id':'com.kfb.model','app_name':'智小白3D','owner_display_name':'王文创',
        'created_ns':1791889000000000000,'started_ns':1791889020000000000,'finished_ns':1791889080000000000,
        'ui_batch_id':'uib_private_id','status':status,'selection':{},'artifacts':[],
        'attempts':[{'case_id':'case-internal','case_revision':'a'*64,'attempt_no':1,'job_id':'job-secret',
          'platform':'ios','device_id':'00008110-raw-udid','status':status,'started_ns':1791889020000000000,
          'finished_ns':1791889080000000000,'block_message':'','result':{},
          'metadata':{'task_name':'个人中心与首页导航','goal':'个人中心与首页之间切换','expected':'入口可打开，返回后首页正常显示'},
          'device_snapshot':{'label':'iPhone 13','ios_version':'26.6','app_versions':[{'version_name':'1.19.7','version_code':'70'}]},
          'steps':[{'label':'launch · com.kfb.3d','status':'passed'},{'label':'aiTap · 我的','status':'passed'}]}]}


def test_readonly_qa_receipt_is_scoped_to_attempt_and_does_not_change_outcome():
    data = snapshot('failed')
    data['selection']['runtime_environment'] = 'qa'
    attempt = data['attempts'][0]
    attempt['metadata'].update(qa_observe=True, qa_account_mask='138****4321')
    first = '只读核对当前安装版的接口、网页环境和登录状态'
    verified = '已只读核验 QA 接口、网页环境及登录状态'
    partial = 'iPhone 仅显示手机号前 3 后 2 位，已匹配并使用本次登录确认'
    full = '已核对指定账号显示的手机号首三位和末四位'
    def report(*lines):
        attempt['result']['stdout'] = '\n'.join(lines)
        return presentation.render_markdown(presentation.build_presentation(data))
    for account in (full, partial):
        text = report(first, '测试环境已开启，预发布已关闭', account, verified, '138****4321')
        assert verified in text and account in text and '138****4321' not in text
        assert presentation.build_presentation(data)['coverage'][0]['result'] == '未通过'
    for lines in ((verified,), (first, full), (first, verified, full), (first, full, partial, verified)):
        assert '未取得真机核验回执' in report(*lines)
    attempt['metadata'].pop('qa_account_mask')
    assert verified in report(first, verified)
    data['selection']['runtime_environment'] = 'production'
    assert verified not in report(first, verified)
    data['selection']['runtime_environment'] = 'qa'
    attempt['metadata'].pop('qa_observe')
    assert verified not in report(first, verified)
    data['selection']['qa_environment_check_only'] = True
    assert verified in report(first, verified)
    assert '未取得真机核验回执' in report('切换后已关闭并重启 App，回读环境为测试')


def test_qa_check_after_verified_overlay_matches_the_current_device_and_build():
    import json
    data = snapshot()
    attempt = data['attempts'][0]
    attempt['metadata']['design_case'] = 'overlay-smoke'
    data['selection'].update(runtime_environment='qa', qa_environment_check_only=True,
                             expected_build=dict(build_id='om_1', package='com.kfb.3d', version_name='1', version_code='2'))
    receipt = dict(verified=True, message_id='om_1', device=attempt['device_id'],
                   package='com.kfb.3d', version='1', code='2')
    first = '只读核对当前安装版的接口、网页环境和登录状态'
    done = '已只读核验 QA 接口、网页环境及登录状态'
    def report(prefix):
        attempt['result']['stdout'] = '\n'.join([prefix, first, done])
        return presentation.build_presentation(data)['coverage'][0]['environment']
    assert done in report('WORKBENCH_OVERLAY '+json.dumps(receipt))
    for bad in ('{', 'null', json.dumps(dict(receipt, message_id='other')),
                json.dumps(dict(receipt, device='other')), json.dumps(dict(receipt, verified=False))):
        assert done not in report('WORKBENCH_OVERLAY '+bad)
    attempt['metadata'].pop('design_case')
    assert done not in report('WORKBENCH_OVERLAY '+json.dumps(receipt))


def test_release_report_has_business_title_person_time_coverage_and_conclusion_without_steps():
    view=presentation.build_presentation(snapshot())
    text=presentation.render_markdown(view)
    for expected in ['智小白3D 发布测试报告','执行人：王文创','测试时间：','个人中心与首页之间切换','个人中心与首页导航','本次测试通过','1.19.7','70']:
        assert expected in text
    for internal in ['com.kfb','launch','aiTap','job-secret','case-internal','a'*64,'00008110','步骤','Bug','ID：']:
        assert internal not in text
    assert view['conclusion_status']=='passed'
    assert '1 条用例' in view['summary']


def test_not_started_does_not_claim_coverage_and_failure_is_not_passed():
    data=snapshot('cancelled');data['attempts'][0]['started_ns']=None
    view=presentation.build_presentation(data)
    assert view['conclusion_status']=='incomplete'
    assert view['coverage'][0]['result']=='未执行'
    assert view['executed_cases']==0
    assert '未完成' in presentation.render_markdown(view)
    failed=presentation.build_presentation(snapshot('failed'))
    assert failed['conclusion_status']=='failed'
    assert '未通过' in presentation.render_markdown(failed)


def test_repeated_failure_then_success_keeps_both_results_without_double_counting_cases():
    data=snapshot('passed');first=data['attempts'][0];first['status']='failed'
    second=deepcopy(first);second['status']='passed';second['attempt_no']=2;data['attempts'].append(second)
    view=presentation.build_presentation(data)
    assert view['case_count']==1 and view['attempt_count']==2
    assert view['conclusion_status']=='failed'
    assert [row['result'] for row in view['coverage']]==['未通过','通过']
    assert '第 2 次' in presentation.render_markdown(view)


def test_missing_metadata_is_explicit_not_fabricated_and_script_identifiers_are_not_title():
    data=snapshot();data['app_name']='com.kfb.model';data['attempts'][0]['metadata']={'task_name':'导航'}
    view=presentation.build_presentation(data)
    assert view['title']=='应用发布测试报告'
    assert view['coverage'][0]['scenario']=='导航（未填写独立场景说明）'
    assert view['coverage'][0]['expected']=='未填写'
    assert 'com.kfb.model' not in presentation.render_markdown(view)


def test_report_uses_literal_frozen_text_and_escapes_markdown_injection():
    data=snapshot();data['attempts'][0]['metadata']['goal']='<script>alert(1)</script> | [跳转](https://evil.test)\n# 假标题'
    text=presentation.render_markdown(presentation.build_presentation(data))
    assert '<script>' not in text and '[跳转]' not in text and '\n# 假标题' not in text


def test_running_or_unknown_outcome_is_not_release_pass():
    for status in ['running','interrupted','blocked','mystery']:
        assert presentation.build_presentation(snapshot(status))['conclusion_status']=='incomplete'


def test_test_versions_are_frozen_and_separate_for_each_platform():
    data=snapshot()
    android=deepcopy(data['attempts'][0]);android['platform']='android'
    android['device_snapshot']={'label':'OPPO Reno9','android_version':'15',
        'app_versions':[{'version_name':'2.0.0','version_code':'51'}]}
    data['attempts'].append(android)
    view=presentation.build_presentation(data)
    assert view['test_versions']==['苹果端 1.19.7（构建号 70）','安卓端 2.0.0（构建号 51）']
    text=presentation.render_markdown(view)
    assert '测试版本：苹果端 1.19.7（构建号 70）；安卓端 2.0.0（构建号 51）' in text
    assert text.index('测试版本：') < text.index('覆盖场景及结果')
    assert '1.19.7' in view['summary'] and '2.0.0' in view['summary']
    data['attempts'][0]['device_snapshot']['app_versions'][0]['version_name']='9.9.9'
    assert '9.9.9' not in presentation.render_markdown(view)


def test_unavailable_version_is_explicit_and_build_zero_is_preserved():
    data=snapshot();device=data['attempts'][0]['device_snapshot']
    device['app_versions']=[]
    assert presentation.build_presentation(data)['test_versions']==['苹果端 未获取']
    device['app_versions']=[{'version_code':0}]
    assert presentation.build_presentation(data)['test_versions']==['苹果端 未获取（构建号 0）']


def test_tested_app_versions_are_distinct_from_phone_os_versions():
    data=snapshot();android=deepcopy(data['attempts'][0]);android['platform']='android'
    android['device_snapshot']={'label':'OPPO Reno9','android_version':'15',
        'app_versions':[{'version_name':'2.0.0','version_code':'51'}]}
    data['attempts'].append(android)
    view=presentation.build_presentation(data);text=presentation.render_markdown(view)
    assert '测试版本：苹果端 1.19.7（构建号 70）；安卓端 2.0.0（构建号 51）' in text
    assert '苹果系统 26.6' in text and '安卓系统 15' in text
    assert [row['target_label'] for row in view['coverage']]==['苹果系统','安卓系统']
    assert '苹果端 1.19.7' in view['summary'] and '安卓端 2.0.0' in view['summary']
    assert '苹果系统 1.19.7' not in text and '安卓系统 2.0.0' not in text


def test_same_case_cross_platform_results_have_clear_target_in_all_export_rows():
    data=snapshot('failed')
    android=deepcopy(data['attempts'][0]);android['platform']='android';android['status']='passed'
    android['device_snapshot']={'label':'OPPO Reno9','android_version':'15',
        'app_versions':[{'version_name':'2.0.0','version_code':'51'}]}
    data['attempts'].append(android)
    view=presentation.build_presentation(data)
    rows=[line for line in presentation.render_markdown(view).splitlines() if line.startswith('| 个人中心')]
    assert len(rows)==2
    assert '苹果系统' in rows[0] and '未通过' in rows[0]
    assert '安卓系统' in rows[1] and '通过' in rows[1]
    assert all(line.count('|')==4 for line in rows)
    assert '苹果系统' in view['concerns'][0]


def test_same_platform_multiple_devices_or_versions_identify_the_frozen_target():
    data=snapshot();second=deepcopy(data['attempts'][0]);second['status']='failed'
    second['device_id']='another-private-udid'
    second['device_snapshot']={'label':'iPhone 15','ios_version':'26.6',
        'app_versions':[{'version_name':'1.20.0','version_code':'71'}]}
    data['attempts'].append(second)
    view=presentation.build_presentation(data)
    rows=[line for line in presentation.render_markdown(view).splitlines() if line.startswith('| 个人中心')]
    assert '苹果系统，设备 1' in rows[0] and '苹果系统，设备 2' in rows[1]
    assert all('应用版本' not in row and '构建号' not in row and '苹果 13' not in row and '苹果 15' not in row for row in rows)
    assert view['environments']==[
        '设备 1：苹果 13，苹果系统 26.6；应用版本 1.19.7（构建号 70）',
        '设备 2：苹果 15，苹果系统 26.6；应用版本 1.20.0（构建号 71）']
    assert '苹果系统，设备 2' in view['concerns'][0] and '1.20.0' not in view['concerns'][0]
    assert 'another-private-udid' not in '\n'.join(rows)
    second['device_snapshot']['app_versions'][0]['version_name']='9.9.9'
    assert '9.9.9' not in presentation.render_markdown(view)


def test_identical_phone_labels_use_frozen_target_order_and_keep_concerns_unambiguous():
    data=snapshot();first=data['attempts'][0];first['runner_id']='private-runner-a'
    second=deepcopy(first);second['runner_id']='private-runner-b';second['device_id']='private-phone-b';second['status']='failed'
    data['selection']['targets']=[{key:a[key] for key in ('platform','runner_id','device_id')} for a in (first,second)]
    # Attempt display order can differ from the frozen target selection order.
    retry=deepcopy(first);retry['attempt_no']=2
    data['attempts']=[second,first,retry]
    view=presentation.build_presentation(data)
    assert view['coverage'][0]['target_label']=='苹果系统，设备 2'
    assert view['coverage'][1]['target_label']=='苹果系统，设备 1'
    assert view['coverage'][1]['target_label']==view['coverage'][2]['target_label']
    assert '设备 2' in view['concerns'][0] and '未通过' in view['concerns'][0]
    assert set(view['environments'])=={
        '设备 1：苹果 13，苹果系统 26.6；应用版本 1.19.7（构建号 70）',
        '设备 2：苹果 13，苹果系统 26.6；应用版本 1.19.7（构建号 70）'}
    text=presentation.render_markdown(view)
    assert '设备 1' in text and '设备 2' in text
    for secret in ['private-runner-a','private-runner-b','private-phone-b','00008110-raw-udid']:
        assert secret not in text
    data['attempts']=[first,second,retry]
    assert presentation.build_presentation(data)['coverage'][1]['target_label']==view['coverage'][0]['target_label']


def test_repeated_attempt_on_one_frozen_phone_does_not_invent_another_device():
    data=snapshot();retry=deepcopy(data['attempts'][0]);retry['attempt_no']=2
    data['attempts'].append(retry)
    view=presentation.build_presentation(data)
    assert all(row['target_label']=='苹果系统' for row in view['coverage'])
    assert '设备 1' not in presentation.render_markdown(view)


def test_mobile_special_and_restore_never_issue_a_release_verdict():
    for phase, label in [('restore','环境恢复'),('smoke','专项冒烟'),('remaining','专项后续用例')]:
        data = snapshot()
        data['special_phase'] = phase
        view = presentation.build_presentation(data)
        assert label in view['title']
        assert '发布测试报告' not in view['title']
        assert '满足本次发布' not in presentation.render_markdown(view)
        assert '通过' in view['conclusion']
        assert '发布结论' in view['conclusion']
    assert '发布测试报告' in presentation.build_presentation(snapshot())['title']


def test_history_diagnosis_keeps_a_failure_and_does_not_expose_raw_evidence():
    data = snapshot('failed')
    data['attempts'][0]['result'] = dict(stderr='ZXB_EVIDENCE D44 membership')
    view = presentation.build_presentation(data)
    assert view['conclusion_status'] == 'failed'
    text = presentation.render_markdown(view)
    assert '核对本人归属' in text and 'ZXB_EVIDENCE' not in text


def test_favorite_journey_reports_effective_checks_only_with_matching_runner_receipt():
    data = snapshot()
    item = data['attempts'][0]
    item['metadata'].update(task_name='D41 收藏分类切换，核对套娃文件和返回位置',
                            expected='套娃.stl 预计用料63g')
    render = lambda: presentation.render_markdown(presentation.build_presentation(data))
    assert '63g' in render()
    item['result']['stdout'] = 'ZXB_DAILY_CHECK D41 aiAssert 可爱套娃详情的收藏星标为橙色实心（已收藏），打印分盘区域可见「套娃」分盘，页面没有加载失败提示'
    text = render()
    assert '63g' not in text and '已收藏' in text and '返回' in text
    assert 'ZXB_' not in text and '63g' in item['metadata']['expected']
    item['metadata']['task_name'] = 'D42 其他场景'
    assert '63g' in render()


def test_effective_expectations_match_case_app_and_exact_runner_receipt():
    for task, receipt, check in [
        ('D06 选择套装单球，核对构建板与三轴尺寸',
         'ZXB_DAILY_CHECK D06 aiAssert 构建板只有一个保龄球球体，没有球瓶。底部缩放为 100%，X、Y、Z 三轴尺寸清晰可读且均为正数，页面无加载错误', '正数'),
        ('D62 设备推荐首张模型文件与详情返回', 'ZXB_RECOMMEND captured', '分盘'),
        ('D58 当前设备最近打印进入全部记录后返回', 'ZXB_RECENT_CHECK captured', '首条'),
        ('D59 机器操作视频播放至结束，返回核对模型打印课程',
         'ZXB_DAILY_CHECK D59 aiAssert 教学片尾显示播放键，已播时长大于零，剩余为 0:00 或 -0:00，画面是智小白片尾，不能是暂停在中途', '播完'),
    ]:
        data = snapshot()
        item = data['attempts'][0]
        item['metadata'].update(task_name=task, expected='旧样本')
        def render():
            return presentation.render_markdown(presentation.build_presentation(data))
        for text in ['', receipt + ' suffix', 'prefix ' + receipt]:
            item['result']['stdout'] = text
            assert '旧样本' in render()
        item['result']['stdout'] = receipt
        assert '旧样本' not in render() and check in render()
        data['app_id'] = 'other'
        assert '旧样本' in render()
        data['app_id'] = 'com.kfb.model'
        item['metadata']['task_name'] = 'D41 收藏'
        assert '旧样本' in render()


def test_search_comparison_receipt_replaces_only_current_search_context():
    name = 'D42 创作记录搜索命中、无结果、清空与重新进入'
    start = ('ZXB_DAILY_CHECK D42 aiWaitFor 创作记录页面，搜索框显示搜索创作标题占位文字，列表同时有含「版」和不含「版」的记录'
             '。只核对应用顶部搜索框和记录列表，忽略输入法候选、剪贴板建议和键盘字符。网络错误或内容不可辨认均不通过。')
    data = snapshot('failed')
    item = data['attempts'][0]
    item['metadata'].update(task_name=name, expected='UI自动化硬币', goal='搜索 UI自动化硬币')
    for log in ('', 'prefix ' + start, start + ' suffix', 'ZXB_SEARCH_CHECK started'):
        item['result']['stdout'] = log
        assert 'UI自动化硬币' in presentation.render_markdown(presentation.build_presentation(data))
    item['result']['stdout'] = start + f'\n  ✘ {name} (task 5/23)\n  error:\n    ZXB_SEARCH sample\n'
    before = deepcopy(data)
    view = presentation.build_presentation(data)
    text = presentation.render_markdown(view)
    assert view['blocked_count'] == 1 and view['failed_count'] == view['executed_cases'] == 0
    assert view['conclusion_status'] == 'incomplete' and '数据受阻' in text
    assert 'UI自动化硬币' not in text and 'ZXB_' not in text and '对照' in text
    assert data == before
    item['result']['stdout'] = f'ZXB_SEARCH_CHECK start\n  ✘ {name} (task 7/23)\n  error:\n    ZXB_SEARCH mismatch\n'
    view = presentation.build_presentation(data)
    text = presentation.render_markdown(view)
    assert view['failed_count'] == 1 and view['conclusion_status'] == 'failed'
    assert '过滤' in text and 'UI自动化硬币' not in text and '9' in view['coverage'][0]['expected']
    data['app_id'] = 'other'
    assert 'UI自动化硬币' in presentation.render_markdown(presentation.build_presentation(data))
    data['app_id'] = 'com.kfb.model'
    item['metadata']['task_name'] = name + ' 其他场景'
    assert 'UI自动化硬币' in presentation.render_markdown(presentation.build_presentation(data))


def test_mobile_report_identifies_edition_from_each_frozen_package_without_exposing_it():
    for app, package, system, edition in [
        ('com.kfb.model', 'com.kfb.3d', 'ios', '手机版'),
        ('com.kfb.model', 'com.kfb.model', 'android', '手机版'),
        ('com.kfb.model.hd', 'com.kfb.3dhd', 'ios', 'HD 平板版'),
        ('com.kfb.model.hd', 'com.kfb.model.hd', 'android', 'HD 平板版'),
    ]:
        data = snapshot()
        data['app_id'] = app
        attempt = data['attempts'][0]
        attempt['platform'] = system
        attempt['device_snapshot'] = {'app_versions': [{'package': package, 'version_name': '2.1.0'}]}
        view = presentation.build_presentation(data)
        row, = view['coverage']
        assert row['ui_edition'] == edition and edition in row['target_label']
        assert edition in view['test_versions'][0] and edition in view['environments'][0]
        text = presentation.render_markdown(view)
        assert package not in text and '测试手机' not in text


def test_mobile_report_flags_wrong_app_and_device_pair_without_rewriting_execution():
    data = snapshot('failed')
    device = data['attempts'][0]['device_snapshot']
    device.update(model='iPad A16', app_versions=[dict(package='com.kfb.3d')])
    row, = presentation.build_presentation(data)['coverage']
    assert '端别待核' in row['target_label'] and row['result'] == '未通过'
