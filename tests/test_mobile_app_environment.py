import unittest
from unittest.mock import Mock, patch
import xml.etree.ElementTree as ET

import mobile_app_environment as env
from task_server.services import ui_batch_dispatch, mobile_build_retest


def ios(qa,pre):
    root=ET.Element('app')
    for y,title,state in [(0,'测试环境',qa),(55,'预发版环境',pre)]:
        ET.SubElement(root,'label',label=title,x='10',y=str(y),width='90',height='30')
        ET.SubElement(root,'switch',type='XCUIElementTypeSwitch',value=state,x='250',y=str(y),
                      width='50',height='30')
    return root


class MobileEnvironment(unittest.TestCase):
    def test_ios_home_requires_checking_the_profile_for_guest_login(self):
        def page(label):
            root = ET.Element('app')
            ET.SubElement(root, 'node', type='XCUIElementTypeButton', label=label,
                          x='10', y='12', width='40', height='20', visible='true')
            return root
        phone = Mock(platform='ios')
        phone.source.side_effect = [page('我的'), page('去登录'), page('设置')]
        with patch.object(env.time, 'sleep'):
            env.confirm_signed_in_after_restart(phone, 'h5_pre')
        self.assertEqual(phone.tap.call_count, 2)

    def test_ios_navigation_waits_for_transitions_after_tapping_settings(self):
        def button(label):
            root = ET.Element('app')
            ET.SubElement(root, 'node', type='XCUIElementTypeButton', label=label,
                          x='10', y='10', width='44', height='30', visible='true')
            return root
        phone = Mock(platform='ios')
        panel = ios('1','0')
        phone.source.side_effect = [button('我的'), button('设置'), ET.Element('app'), panel]
        with patch.object(env.time, 'sleep'):
            self.assertIs(env.open_panel(phone), panel)
        self.assertEqual(phone.tap.call_count, 2)

    def test_ios_unknown_initial_screen_restarts_once_then_verifies_environment(self):
        phone = Mock(platform='ios')
        panel = ios('1','0')
        phone.source.side_effect = [ET.Element('app') for _ in range(3)] + [panel, panel]
        with patch.object(env, 'leave_settings'), patch.object(env, 'confirm_signed_in_after_restart'), \
                patch.object(env.time, 'sleep'):
            progress = []
            env.verify(phone, 'qa', progress.append)
        self.assertEqual(phone.restart.call_count, 2)
        self.assertIn('回读环境为测试', progress[-1])

    def test_ios_unknown_screen_after_restart_stays_blocked(self):
        phone = Mock(platform='ios')
        phone.source.return_value = ET.Element('app')
        with patch.object(env.time, 'sleep'), self.assertRaisesRegex(env.EnvironmentBlocked, '未显示'):
            env.verify(phone, 'qa', lambda msg: None)
        phone.restart.assert_called_once()
        phone.tap.assert_not_called()

    def test_ios_distinguishes_app_and_h5_switches(self):
        for q,p,want in [('0','0','production'),('1','0','qa'),('0','1','h5_pre'),('1','1','h5_pre')]:
            self.assertEqual(env.read_environment(ios(q,p),'ios')[0],want)

    def test_restart_and_readback_required_after_change(self):
        phone=Mock(platform='ios')
        with patch.object(env,'open_panel',side_effect=[ios('1','0'),ios('0','0'),ios('0','1'),ios('0','1')]), patch.object(env, 'leave_settings'), patch.object(env, 'confirm_signed_in_after_restart'), patch.object(env.time,'sleep'):
            env.verify(phone,'h5_pre',lambda msg:None)
        phone.restart.assert_called_once()
        self.assertEqual([env.center(c.args[0]) for c in phone.click_element.call_args_list], [(275,15), (275,70)])
        with patch.object(env,'open_panel',side_effect=[ios('0','1')]+[ios('1','1')]*6), patch.object(env, 'leave_settings'), patch.object(env, 'confirm_signed_in_after_restart'), patch.object(env.time,'sleep'):
            with self.assertRaisesRegex(env.EnvironmentBlocked,'App 测试开关'):
                env.verify(phone,'h5_pre',lambda msg:None)
        with patch.object(env,'open_panel',side_effect=[ios('0','0'),ios('0','1')]+[ios('0','0')]*6), patch.object(env, 'leave_settings'), patch.object(env, 'confirm_signed_in_after_restart'), patch.object(env.time,'sleep'):
            with self.assertRaisesRegex(env.EnvironmentBlocked,'重启后'):
                env.verify(phone,'h5_pre',lambda msg:None)

    def test_account_credential_is_exclusive_to_declared_backend_and_not_retried(self):
        root = ET.Element('app')
        ET.SubElement(root, 'node', text='获取验证码', bounds='[0,0][100,30]')
        phone = Mock(platform='android')
        phone.source.return_value = root
        with patch.object(env, 'sign_in_test_account') as signin, patch.object(env.time, 'sleep'):
            with self.assertRaises(env.EnvironmentBlocked):
                env.confirm_signed_in_after_restart(phone, 'qa')
            signin.assert_called_once_with(phone,root,'qa')
            signin.reset_mock()
            with self.assertRaises(env.EnvironmentBlocked):
                env.confirm_signed_in_after_restart(phone, 'h5_pre')
            signin.assert_called_once_with(phone, root, 'h5_pre')

    def test_target_uses_explicit_h5_or_qa_build(self):
        batch={'selection':{'app_id':'com.kfb.model','runtime_environment':'h5_pre'}}
        self.assertEqual(ui_batch_dispatch._required_environment(batch),'h5_pre')
        batch['selection']['expected_build']={'environment':'qa'}
        self.assertEqual(ui_batch_dispatch._required_environment(batch),'qa')
        self.assertNotEqual(mobile_build_retest.key('om_1','qa'),mobile_build_retest.key('om_1','h5_pre'))

    def test_android_groups_with_duplicate_labels(self):
        root=ET.Element('panel')
        for label,y,selected in [('接口与网页环境',0,False),('正式',50,False),('测试',50,False),
                                 ('网页预发布',50,True),('测试',300,True)]:
            ET.SubElement(root,'node',text=label,bounds=f'[12,{y}][80,{y+30}]',selected=str(selected).lower())
        self.assertEqual(env.read_environment(root,'android')[0],'h5_pre')

    def test_web_prerelease_readback_when_android_does_not_mark_a_radio_selected(self):
        root = ET.Element('panel')
        for label in ('接口与网页环境', '正式', '测试', '网页预发布'):
            ET.SubElement(root, 'node', text=label, bounds='[0,10][100,30]')
        for host in ('print.wisebeginner3d.com', 'pre-threejsview.wisebeginner3d.com'):
            ET.SubElement(root, 'node', text='https://' + host + '/')
        self.assertEqual(env.read_environment(root, 'android')[0], 'h5_pre')
        phone = Mock(platform='android')
        progress = []
        with patch.object(env, 'open_panel', return_value=root), patch.object(env, 'leave_settings'), patch.object(env, 'confirm_signed_in_after_restart'), patch.object(env.time, 'sleep'):
            env.verify(phone, 'h5_pre', progress.append)
        phone.restart.assert_called_once()
        phone.tap.assert_not_called()
        self.assertIn('重启', progress[-1])
        root[-2].set('text', 'https://qa-print.wisebeginner3d.com/')
        with patch.object(env,'open_panel',return_value=root), patch.object(env,'leave_settings'), patch.object(env,'confirm_signed_in_after_restart'), patch.object(env.time,'sleep'):
            with self.assertRaisesRegex(env.EnvironmentBlocked, '正式接口'):
                env.verify(phone, 'h5_pre', progress.append)

    def test_leave_settings_checks_signin_before_return_to_profile(self):
        def page(*labels):
            root = ET.Element('app', bounds='[0,0][400,800]')
            for label in labels:
                ET.SubElement(root, 'node', text=label, bounds='[10,10][50,50]')
            return root
        device = Mock(platform='android')
        device.source.side_effect = [page('接口与网页环境', '退出切换'),
                                     page('清理缓存空间', '退出登录'), page('我的设备', '打印记录')]
        with patch.object(env.time, 'sleep'):
            env.leave_settings(device, require_login=True)
        device.tap.assert_called_once()
        device.back.assert_called_once()
        device.source.side_effect = [page('验证码登录')]
        with self.assertRaisesRegex(env.EnvironmentBlocked, '登录'):
            env.leave_settings(device, require_login=True)

    def test_pending_environment_must_be_applied_before_killing_the_app(self):
        def page(*labels):
            root = ET.Element('app', bounds='[0,0][400,800]')
            for label in labels:
                ET.SubElement(root, 'node', text=label, bounds='[10,10][50,50]')
            return root
        phone = Mock(platform='android')
        phone.source.side_effect = [page('有未保存的修改，立即生效？','立即生效'), page('手机一键登录')]
        env.leave_settings(phone, require_login=False)
        phone.tap.assert_called_once_with(30,30)
        phone.source.side_effect = [page('手机一键登录'), page('获取验证码')]
        with patch.object(env.time, 'sleep'), self.assertRaisesRegex(env.EnvironmentBlocked, '手机号验证'):
            env.confirm_signed_in_after_restart(phone)

class EnvironmentSwitchReceipt(unittest.TestCase):
    def test_retry_is_idempotent_but_new_switch_has_new_batch_key(self):
        first = 'a' * 32
        second = 'b' * 32
        self.assertEqual(mobile_build_retest.key('om_1', 'qa', first),
                         mobile_build_retest.key('om_1', 'qa', first))
        self.assertNotEqual(mobile_build_retest.key('om_1', 'qa', first),
                            mobile_build_retest.key('om_1', 'qa', second))

    def test_same_environment_still_requires_cold_readback(self):
        phone = Mock(platform='ios')
        with patch.object(env, 'open_panel', return_value=ios('0','0')), patch.object(env, 'leave_settings'), patch.object(env,'confirm_signed_in_after_restart'), patch.object(env.time,'sleep'):
            env.verify(phone,'production',lambda message:None)
        phone.restart.assert_called_once()


def test_scope_reuse_requires_same_target_device_build_and_success():
    env._verified_scopes.clear()
    phone = Mock(platform='ios')
    job = dict(runtime_environment='qa',target_package='app',device_id='dev',job_id='j1',runtime_environment_scope='a'*64)
    with patch.object(env,'verify') as verify:
        for update in ({},{'job_id':'j2'},{'release_install':True},{'runtime_environment_scope':'b'*64}):
            env.verify_in_scope(phone,dict(job,**update),lambda _:None)
        assert verify.call_count == 3  # reused j2 never enters Settings
        phone.assert_not_called()
        verify.side_effect = ValueError('changed')
        try: env.verify_in_scope(phone,job,lambda _:None)
        except ValueError: pass
        assert not env._verified_scopes


def test_ios_same_scope_live_read_skips_restart_and_returns_to_app():
    phone = Mock(platform='ios')
    with patch.object(env,'open_panel',return_value=ios('1','0')), patch.object(env,'leave_settings') as leave:
        messages=[]
        env.verify(phone,'qa',messages.append,already_verified=True)
        phone.restart.assert_not_called()
        leave.assert_called_once_with(phone,require_login=True)
        assert messages[-1]=='已核验当前环境为测试'
    assert not env._current_target(None,'ios','h5_pre','h5_pre',env.read_environment(ios('1','1'),'ios')[1])


def test_workbench_freezes_environment_across_smoke_and_remaining_only_for_same_build():
    def scope(batch_id,version='om_msg',env='qa',source='req'):
        b=dict(selection={'expected_build':{'build_id':version}},ui_batch_id=batch_id,owner_user_id='u',app_id='app')
        return ui_batch_dispatch._environment_delivery(b,{'metadata':{'source_id':source}},env)['runtime_environment_scope']
    assert scope('smoke') == scope('remaining')
    assert scope('smoke') != scope('remaining',env='h5_pre')
    assert scope('smoke') != scope('remaining',source='other')
    assert scope('smoke') != scope('smoke',version='om_new')
    assert scope('smoke',version='installed-60') != scope('remaining',version='installed-60')


def test_android_reuse_requires_exclusive_h5_host_and_matching_api():
    root = ET.Element('panel')
    for host in ('qa-print', 'qa-threejsview'):
        ET.SubElement(root, 'node', text='https://' + host + '.wisebeginner3d.com/')
    assert env._current_target(root, 'android', 'qa', 'qa', None)
    unexpected = ET.SubElement(root, 'node', text='https://pre-threejsview.wisebeginner3d.com/')
    assert not env._current_target(root, 'android', 'qa', 'qa', None)
    root.remove(unexpected)
    root[0].set('text', 'https://print.wisebeginner3d.com/')
    assert not env._current_target(root, 'android', 'qa', 'qa', None)


def test_device_switched_by_another_user_between_cases_is_corrected_and_restarted():
    phone = Mock(platform='ios')
    panels = [ios('0', '0'), ios('1', '0'), ios('1', '0')]
    with patch.object(env, 'open_panel', side_effect=panels), patch.object(env, 'leave_settings'), \
            patch.object(env, 'confirm_signed_in_after_restart'), patch.object(env.time, 'sleep'):
        env.verify(phone, 'qa', lambda _: None, already_verified=True)
    phone.click_element.assert_called_once()
    phone.restart.assert_called_once()


def test_split_android_panel_reads_independent_hosts_and_scopes_duplicate_option_labels():
    panel = ET.Element('app')
    for index, (title, host) in enumerate((
        ('应用接口环境', 'qa-print.wisebeginner3d.com'), ('网页环境', 'qa-threejsview.wisebeginner3d.com'),
        ('埋点上报环境', 'event.gongfudou.com'),
    )):
        for label, offset in [(title, 10), ('正式', 30), ('测试', 30), ('预发布', 30), ('https://'+host, 50)]:
            y = 100*index+offset
            ET.SubElement(panel, 'node', text=label, bounds=f'[20,{y}][80,{y+10}]')
    mode, controls = env.read_environment(panel, 'android')
    assert mode == 'qa' and env._current_target(panel, 'android', mode, mode, controls)
    assert env.center(controls['web'][1]['测试'])[1] == 135
    panel.find(".//node[@text='https://qa-print.wisebeginner3d.com']").set('text','https://print.wisebeginner3d.com')
    assert env.read_environment(panel, 'android')[0] == 'mixed'


def test_multiple_same_release_cases_refer_to_the_first_real_proof_and_expire_on_idle():
    env._verified_scopes.clear()
    phone = Mock(platform='android')
    job = dict(runtime_environment='qa',target_package='app',device_id='p40',job_id='first',
               runtime_environment_scope='c'*64)
    notes=[]
    with patch.object(env,'verify') as check, patch.object(env.time,'monotonic',side_effect=[0,2,2,50,50,1900,1900]):
        for name in ('first','second','third','later'):
            env.verify_in_scope(phone,dict(job,job_id=name),notes.append)
    assert check.call_count == 2
    assert len(notes) == 2 and all('首次环境回执 first' in line for line in notes)
    env._verified_scopes.clear()
def test_android_launch_wakes_a_dozing_test_device(monkeypatch):
    from mobile_app_environment import Android
    device = Android('adb','phone','com.kfb.model')
    calls = []
    def call(*args):
        calls.append(args)
        if args[-2:] == ('dumpsys','power'):
            return b'mWakefulness=Dozing'
        if args[-2:] == ('window','policy'):
            return b'    KeyguardServiceDelegate\n      showing=false\n      secure=false'
        if args[-2:] == ('dumpsys','window'):
            return b'mCurrentFocus=Window{abc u0 com.kfb.model/.Main}'
        if 'resolve-activity' in args:
            return b'com.kfb.model/.Main'
        return b''
    monkeypatch.setattr(device,'call',call)
    device.launch()
    assert ('shell','input','keyevent','KEYCODE_WAKEUP') in calls
    assert ('shell','wm','dismiss-keyguard') not in calls
    assert calls.index(('shell','input','keyevent','KEYCODE_WAKEUP')) < calls.index(
        ('shell','am','start','-W','-n','com.kfb.model/.Main'))


def test_android_launch_stops_at_a_secure_keyguard(monkeypatch):
    import pytest
    from mobile_app_environment import Android, EnvironmentBlocked
    device = Android('adb','phone','com.kfb.model')
    calls = []
    def call(*args):
        calls.append(args)
        return {
            ('shell','dumpsys','power'): b'mWakefulness=Awake',
            ('shell','dumpsys','window','policy'):
                b'    KeyguardServiceDelegate\n      showing=true\n      secure=true\n    unrelated\n      secure=false',
        }[args]
    monkeypatch.setattr(device,'call',call)
    with pytest.raises(EnvironmentBlocked, match='系统锁屏'):
        device.launch()
    assert ('shell','wm','dismiss-keyguard') not in calls
