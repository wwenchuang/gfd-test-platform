import pytest
from task_server.services.ui_business_outcome import entry_blocker, daily_diagnosis, is_preflight_blocked

def failure(case, step, error):
    return dict(platform='ios',status='failed',result={'stdout':f'✘ {case} daily (task {step}/18)\n  error:\n    {error}\n'})

@pytest.mark.parametrize('case,step,kind,label',[
 ('D04',2,'update','升级'),('D48',2,'startup','启动'),('D53',2,'version','版本'),
 ('D12',3,'power','电量'),('D05',2,'battery','电量')])
def test_only_exact_entry_marker_blocks(case,step,kind,label):
    error='ZXB_ENTRY_BLOCKED '+kind
    assert label in entry_blocker(failure(case,step,error))
    assert not entry_blocker(failure(case,10,error))
    assert not entry_blocker(failure(case,step,'Assertion failed: '+error))
    assert not entry_blocker(failure(case,step,'waitFor timeout: 发布新版本啦弹窗'))
    bad=failure(case,step,error)
    bad['result']['business_executed']=True
    assert not entry_blocker(bad)

@pytest.mark.parametrize('case,step,error,label',[
 ('D29',10,'实拍画面已变化或过期','未点击'),
 ('D30',7,'ZXB_PAGE_ERROR D30 waitFor timeout: 尚不可用','加载失败'),
 ('D41',17,'ZXB_PAGE_LOADING D41 waitFor timeout: 未出现套娃','加载中'),
 ('D53',6,'ZXB_IOS banner','通知'),
 ('D53',6,'ZXB_IOS foreground','前台'),
 ('D53',6,'ZXB_IOS stale','过期'),
 ('D53',6,'ZXB_IOS unreadable','取图'),
 ('D53',7,'ZXB_VERSION_MISMATCH 2.0.8 expected 2.0.10','版本'),
 ('D45',5,'Task failed: 未找到文字完全匹配「邀请打印」','入口'),
 ('D60',6,'Incomplete planning response','模型'),
 ('D59',14,'waitFor timeout: 仍在播放','片尾')])
def test_business_failures_keep_raw_state(case,step,error,label):
    a=failure(case,step,error)
    assert not is_preflight_blocked(a)
    assert label in daily_diagnosis(a)
    assert a['status']=='failed'


def test_d41_current_journey_and_archived_failure_keep_distinct_reasons():
    now=failure('D41',18,'Assertion failed: 套娃详情收藏星标未选中')
    now['result']['stdout']='ZXB_DAILY_CHECK D41 aiAssert 可爱套娃详情的收藏星标为橙色实心（已收藏）\n'+now['result']['stdout']
    assert '收藏星标' in daily_diagnosis(now) and '用料' not in daily_diagnosis(now)
    old=failure('D41',18,'Assertion failed: 套娃预计用料57.8g')
    assert '旧基线' in daily_diagnosis(old)
    assert not is_preflight_blocked(old) and not is_preflight_blocked(now)


@pytest.mark.parametrize('platform,step',[('ios',8),('android',7)])
def test_wrong_current_machine_keeps_failure_and_explains_why(platform,step):
    row=failure('D46',step,'waitFor timeout: 当前设备显示为 EPONEPro，与 EP3-9888E0094F2A 不符')
    row['platform']=platform
    assert '指定打印机' in daily_diagnosis(row)
    assert row['status']=='failed' and not is_preflight_blocked(row)
    assert '指定打印机' not in daily_diagnosis(failure('D41',step,'waitFor timeout: EP3'))
    assert '指定打印机' not in daily_diagnosis(failure('D46',11,'waitFor timeout: 当前设备不是 EP3'))


def test_carousel_guard_after_business_is_not_a_launch_failure():
    row=failure('D04',9,'ZXB_ENTRY_BLOCKED startup')
    assert not is_preflight_blocked(row)
    assert '执行器' in daily_diagnosis(row)


def test_tell_miniapp_crash_from_model_protocol_error():
    xml = 'XML parse error: Missing required field: data-json'
    crash = 'waitFor timeout: 系统确认弹窗（提示“小程序意外退出，请稍候重试”）'
    for case, step, error, label in [('D16', 13, xml, '模型'), ('D14', 8, crash, '小程序')]:
        a = failure(case, step, error)
        assert label in daily_diagnosis(a)
        assert not is_preflight_blocked(a)
        assert a['status'] == 'failed'
    assert '模型' not in daily_diagnosis(failure('D16', 13, 'Assertion failed: ' + xml))
    assert '小程序' not in daily_diagnosis(failure('D41', 8, crash))
    assert '小程序' not in daily_diagnosis(failure('D14', 8, 'waitFor timeout: 未出现小程序意外退出'))


@pytest.mark.parametrize('case,step', [('D20', 2), ('D24', 3)])
def test_cli_failure_header_is_not_a_second_business_step(case, step):
    attempt = failure(case, step, 'ZXB_ENTRY_BLOCKED capture')
    name = '印章推荐文案快速替换.yaml' if case == 'D24' else 'uid_' + 'a'*32 + '_r4.yaml'
    attempt['result']['stdout'] = f'✘ {name} \n' + attempt['result']['stdout'] + 'Test run aborted\n'
    assert '截图' in entry_blocker(attempt)
    assert is_preflight_blocked(attempt)
    attempt['result']['stdout'] += '  ✘ D30 业务失败 (task 8/10)\n  error:\n    Assertion failed\n'
    assert not entry_blocker(attempt)


@pytest.mark.parametrize('platform,case,step,error,hint', [
    ('android','D45',6,'failed to locate element: \n截图中未找到邀请打印入口','邀请打印'),
    ('ios','D45',4,'failed to locate element: 未找到邀请打印','邀请打印'),
    ('android','D52',6,'waitFor timeout: 如下\n当前设备编号与 9888E0094F2A 不符\n没有模型相关问题','分类'),
    ('ios','D48',6,'waitFor timeout: 当前设备区域未显示 EP3','指定打印机'),
    ('android','D54',4,'Assertion failed: 当前打印机仍为 EP3-9888E0094F2A','指定打印机')])
def test_read_multi_line_context_only_at_prerequisite(platform,case,step,error,hint):
    a = failure(case,step,error)
    a['platform'] = platform
    assert hint in daily_diagnosis(a)
    assert not is_preflight_blocked(a)
    b = failure(case,step,'waitFor timeout: 未加载\nTest run aborted\n' + error)
    b['platform'] = platform
    assert hint not in daily_diagnosis(b)

@pytest.mark.parametrize('case,error,hint',[
    ('D45','ZXB_INVITE unavailable','未点击'),
    ('D62','ZXB_RECOMMEND mismatch','主模型标题'),
    ('D62','ZXB_RECOMMEND unreadable','完整读取'),
    ('D58','ZXB_RECENT mismatch','不一致'),
    ('D58','ZXB_RECENT unreadable','不完整'),
    ('D06','ZXB_PAGE_ERROR D06 waitFor timeout: 搜索','网络')])
def test_journey_evidence_cannot_override_product_result(case,error,hint):
    attempt = failure(case, 6, error)
    assert hint in daily_diagnosis(attempt)
    assert not is_preflight_blocked(attempt)
    assert not daily_diagnosis(failure('D01', 6, error))


@pytest.mark.parametrize('platform,case,step,error,hint', [
    ('ios','D14',8,'ZXB_WECHAT_ALERT blocked','小程序'),
    ('android','D29',12,'未点击目标播放器控件，2330ms/找到控件，已唤出一次','取图'),
    ('android','D29',12,'未点击目标播放器控件，1240ms/未匹配，未触摸','未匹配'),
    ('android','D46',7,'ZXB_UNCONFIRMED card','卡片'),
    ('android','D47',7,'ZXB_UNCONFIRMED current','编号'),
    ('android','D58',7,'ZXB_UNCONFIRMED return','返回')])
def test_scoped_daily_advice_preserves_failure(platform, case, step, error, hint):
    a = failure(case, step, error)
    a['platform'] = platform
    assert hint in daily_diagnosis(a)
    assert a['status'] == 'failed' and not is_preflight_blocked(a)
    a['platform'] = 'android' if platform == 'ios' else 'ios'
    assert not daily_diagnosis(a)
    a['platform'] = platform
    a['result']['stdout'] = a['result']['stdout'].replace(case, 'D01')
    assert not daily_diagnosis(a)


def d42_failure(platform, step, reason):
    total = 23 if platform == 'ios' else 24
    return dict(platform=platform, status='failed', result={'stdout': (
        '✘ 模型生成记录.yaml \n'
        f'  ✘ D42 创作记录搜索命中、无结果、清空与重新进入 (task {step}/{total})\n'
        f'  error:\n    ZXB_SEARCH {reason}\n')})


@pytest.mark.parametrize('platform,step', [('ios', 5), ('android', 6)])
def test_search_samples_block_only_before_search(platform, step):
    a = d42_failure(platform, step, 'sample')
    assert '对照' in entry_blocker(a) and is_preflight_blocked(a)
    assert a['status'] == 'failed' and not daily_diagnosis(a)
    original = a['result']['stdout']
    for log in (original.replace('D42', 'D41'), original.replace('创作记录搜索', '别的搜索'),
                original.replace('sample', 'sample other'), original + '✘ D07 other (task 5/12)\n',
                'ZXB_SEARCH_CHECK start\n' + original):
        a['result']['stdout'] = log
        assert not is_preflight_blocked(a)
    a['result']['stdout'] = original
    a['result']['business_executed'] = True
    assert not is_preflight_blocked(a)
    assert not is_preflight_blocked(d42_failure(platform, step + 1, 'sample'))


@pytest.mark.parametrize('platform,step,reason,hint', [
    ('android', 8, 'mismatch', '过滤'), ('ios', 8, 'no_results', '命中'),
    ('ios', 10, 'not_clear', '清空'), ('android', 12, 'lost_sample', '对照'),
    ('android', 18, 'lost_sample', '对照'), ('ios', 23, 'lost_sample', '对照'),
    ('ios', 7, 'order', '执行器')])
def test_search_assertions_stay_failed(platform, step, reason, hint):
    a = d42_failure(platform, step, reason)
    assert hint in daily_diagnosis(a)
    assert not is_preflight_blocked(a) and a['status'] == 'failed'
    assert not daily_diagnosis(d42_failure(platform, 3, reason))
    assert not daily_diagnosis(d42_failure(platform, step, reason + ' other'))
    a['result']['stdout'] = a['result']['stdout'].replace('D42', 'D41')
    assert not daily_diagnosis(a)
