"""Read-only QA checks use the account row and edition-specific controls."""
import xml.etree.ElementTree as ET
from unittest.mock import Mock
import pytest
import mobile_app_environment as env


def page(*nodes):
    root = ET.Element("app", bounds="[0,0][1180,820]")
    for text, y, *kind in nodes:
        ET.SubElement(root, "n", text=text, bounds=f"[10,{y}][100,{y+20}]",
                      type="XCUIElementType" + (kind[0] if kind else "StaticText"))
    return root


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(env.time, 'sleep', lambda _: None)


def test_phone_reads_security_row_before_approved_developer_prompt(monkeypatch):
    dev = Mock(platform='ios', package='com.kfb.3d')
    dev.viewport_height.return_value = 820
    settings = page(('设置', 70), ('个人资料', 120), ('账户安全', 160, 'Button'), ('清理缓存空间', 200),
                    ('智小白公众号二维码，长按保存', 520, 'Image'), ('退出登录', 730))
    security = page(('账户与安全', 41), ('修改手机号', 133), ('138****1234', 134),
                    ('nav back black', 51, 'Button'), ('13700001234', 225))
    auth = page(('退出切换', 20, 'Button'), ('', 120, 'SecureTextField'),
                ('同意免责声明并进入开发者模式', 242, 'Button'))
    security[2].set("bounds", "[200,134][340,154]")
    panel = page(('测试环境', 40), ('预发版环境', 90))
    dev.source.side_effect = [settings, security, settings, auth, panel]
    authorize = Mock()
    monkeypatch.setattr(env, 'authorize_panel', authorize)
    checked = env._ProfileCheck(dev)
    assert env.open_panel(checked, observe=True) is panel
    assert checked.visible == {'138****1234'}
    assert dev.tap.call_count == 2
    dev.repeat_tap.assert_called_once()
    authorize.assert_called_once_with(checked, auth)


def test_developer_page_requires_trusted_path_and_only_submits_once(monkeypatch):
    dev = Mock(platform='ios', package='com.kfb.3d')
    dev.viewport_height.return_value = 820
    settings = page(('清理缓存空间', 200), ('二维码', 520, 'Image'), ('退出登录', 730))
    auth = page(('退出切换', 20, 'Button'), ('', 120, 'SecureTextField'),
                ('同意免责声明并进入开发者模式', 242, 'Button'))
    authorize = Mock()
    monkeypatch.setattr(env, 'authorize_panel', authorize)
    dev.source.return_value = auth
    with pytest.raises(env.EnvironmentBlocked, match='授权'):
        env.open_panel(dev, observe=True)
    authorize.assert_not_called()
    dev.source.side_effect = [settings, auth, auth, auth]
    with pytest.raises(env.EnvironmentBlocked, match='授权'):
        env.open_panel(dev, observe=True)
    assert authorize.call_count == 1


def android_phone_settings():
    root = page(('设置', 40), ('清理缓存空间', 150), ('版本', 200), ('二维码', 520), ('退出登录', 710))
    for n in root.iter():
        n.set('package', 'com.kfb.model')
    root[3].set('class', 'android.widget.ImageView')
    root[3].set('bounds', '[480,420][620,560]')
    return root


def android_phone_dialog():
    root = page(('退出切换', 40), ('请输入密码', 160), ('同意免责声明并进入开发者模式', 330))
    for n in root.iter():
        n.set('package', 'com.kfb.model')
        n.set('enabled', 'true')
        n.set('clickable', 'true')
        n.set('class', 'android.widget.TextView')
    root[1].set('class', 'android.widget.EditText')
    root[1].set('resource-id', 'com.kfb.model:id/bd_develop_act_pwd')
    root[2].set('resource-id', 'com.kfb.model:id/bd_develop_act_ok')
    return root


def test_android_phone_qa_authorizes_once_from_settings(monkeypatch):
    device = Mock(platform='android', package='com.kfb.model')
    settings, auth = android_phone_settings(), android_phone_dialog()
    panel = page(('接口与网页环境', 150))
    device.source.side_effect = [settings, auth, panel]
    authorize = Mock()
    monkeypatch.setattr(env, 'authorize_panel', authorize)
    assert env.open_panel(device, observe=True) is panel
    device.repeat_tap.assert_called_once()
    assert authorize.call_count == 1
    device.source.side_effect = [settings, auth, auth]
    with pytest.raises(env.EnvironmentBlocked, match='未确认开发者授权'):
        env.open_panel(device, observe=True)
    assert authorize.call_count == 2


@pytest.mark.parametrize('problem', [
    'direct', 'wrong_settings', 'wrong_package', 'wrong_submit', 'wrong_exit',
    'duplicate_field', 'duplicate_submit', 'disabled', 'filled', 'wrong_qr',
])
def test_android_phone_qa_rejects_untrusted_authorization(monkeypatch, problem):
    device = Mock(platform='android', package='com.kfb.model')
    settings, auth = android_phone_settings(), android_phone_dialog()
    if problem == 'wrong_settings':
        settings.set('package', 'com.kfb.model.hd')
    elif problem == 'wrong_qr':
        settings[3].set('package', 'com.kfb.model.hd')
    elif problem == 'wrong_package':
        auth[1].set('package', 'com.kfb.model.hd')
    elif problem == 'wrong_submit':
        auth[2].set('text', '同意进入开发者模式')
    elif problem == 'wrong_exit':
        auth[0].set('text', '退出登录')
    elif problem == 'duplicate_field':
        other = ET.SubElement(auth, 'n', dict(auth[1].attrib))
        other.set('resource-id', 'com.kfb.model:id/other')
    elif problem == 'duplicate_submit':
        other = ET.SubElement(auth, 'n', dict(auth[2].attrib))
        other.set('resource-id', 'com.kfb.model:id/other')
    elif problem == 'disabled':
        auth[2].set('enabled', 'false')
    elif problem == 'filled':
        auth[1].set('text', 'existing')
    device.source.side_effect = [auth] if problem == 'direct' else [settings, auth]
    authorize = Mock()
    monkeypatch.setattr(env, 'authorize_panel', authorize)
    with pytest.raises(env.EnvironmentBlocked):
        env.open_panel(device, observe=True)
    authorize.assert_not_called()


@pytest.mark.parametrize('problem', ['unfocused', 'changed', 'valid'])
def test_android_phone_qa_rechecks_field_and_submit(tmp_path, monkeypatch, problem):
    monkeypatch.setattr(env.Path, 'home', lambda: tmp_path)
    dummy = tmp_path / 'Library/Application Support/Midscene/environment-access/android-com.kfb.model'
    dummy.parent.mkdir(parents=True)
    dummy.write_text('fixture')
    dummy.chmod(0o600)
    device = Mock(platform='android', package='com.kfb.model')
    focused, filled = android_phone_dialog(), android_phone_dialog()
    focused[1].set('focused', 'false' if problem == 'unfocused' else 'true')
    filled[1].set('focused', 'true')
    filled[1].set('text', '••••')
    if problem == 'changed':
        filled[2].set('text', '其他操作')
    panel = page(('接口与网页环境', 150))
    device.source.side_effect = [android_phone_settings(), android_phone_dialog(), focused, filled, panel]
    if problem == 'valid':
        assert env.open_panel(device, observe=True) is panel
        assert device.tap.call_count == 2
    else:
        with pytest.raises(env.EnvironmentBlocked):
            env.open_panel(device, observe=True)
        assert device.tap.call_count == 1
    assert device.enter_secret.call_count == (0 if problem == 'unfocused' else 1)


def test_ipad_sidebar_then_profile_gear():
    dev = Mock(platform='ios', package='com.kfb.3dhd')
    dev.source.side_effect = [
        page(('首页', 180), ('创作', 420), ('我的', 650), ('home_tab_mine_unselected_1', 610, 'Image')),
        page(('我的设备', 600), ('打印记录', 600), ('mine setting', 100, 'Button')),
        page(('测试环境', 40), ('预发版环境', 90))]
    env.open_panel(dev, observe=True)
    assert [c.args for c in dev.tap.call_args_list] == [(55,660), (55,110)]


@pytest.mark.parametrize('platform,package', [('ios','com.kfb.3dhd'),('android','com.kfb.model.hd')])
def test_tablet_only_trusts_parent_phone_row(platform, package):
    device = Mock(platform=platform, package=package)
    profile = page(('我的设备', 150), ('13700001234', 100))
    settings = page(('设置', 40), ('家长手机号', 161), ('138****1234', 159), ('退出登录', 600))
    settings[2].set("bounds", "[200,159][340,179]")
    device.source.side_effect = [profile, settings]
    guard = env._ProfileCheck(device)
    guard.source()
    assert not guard.visible
    guard.source()
    assert guard.visible == {'138****1234'}


def hd_panel(web='qa-threejsview-hd', checked='测试', api='qa-print'):
    group = page(('接口与网页环境', 20))
    group.set('package', 'com.kfb.model.hd')
    options = ET.SubElement(group, 'options')
    for label in ('测试','正式','网页预发布'):
        row = ET.SubElement(options, 'radio', checked=str(label==checked).lower())
        ET.SubElement(row, 'label', text=label, bounds='[10,50][40,70]')
    for host in (api, web):
        ET.SubElement(group, 'url', text='https://'+host+'.wisebeginner3d.com/', bounds='[10,80][90,100]')
    return group


def test_hd_qa_requires_both_own_hosts_and_selected_radio():
    panel = hd_panel()
    assert env._current_target(panel, 'android', 'qa', *env.read_environment(panel, 'android'))
    for mismatch in [hd_panel('qa-threejsview'), hd_panel(checked='正式'), hd_panel(api='print'),
                     hd_panel('qa-threejsview-hd.attacker'), hd_panel('pre-threejsview')]:
        with pytest.raises(env.EnvironmentBlocked):
            env.read_environment(mismatch, 'android')
    panel.set('package','com.kfb.model')
    with pytest.raises(env.EnvironmentBlocked):
        env.read_environment(panel, 'android')


@pytest.mark.parametrize('platform', ['ios','android'])
def test_only_safe_blank_space_in_hd_settings(platform):
    root=page(('设置',50), ('清理缓存空间',500), ('退出登录',720,'Button'))
    root[2].set('bounds','[400,720][770,785]')
    group=ET.SubElement(root, 'row', type='XCUIElementTypeButton', bounds='[116,640][1064,710]',
                        attrib={'resource-id':'com.kfb.model.hd:id/item_version'})
    ET.SubElement(group,'n',text='魔法版本', bounds='[140,650][240,680]')
    point=env._tablet_entry(root,platform,1180,820)
    assert point == (1122,752) if platform=='ios' else point == (1122,675)
    ET.SubElement(root,'n',type='XCUIElementTypeButton',clickable='true',bounds='[1070,640][1180,800]')
    with pytest.raises(env.EnvironmentBlocked):
        env._tablet_entry(root,platform,1180,820)


def test_short_mask_is_not_accepted_from_task_or_text(tmp_path, monkeypatch):
    monkeypatch.setattr(env.Path, 'home', lambda: tmp_path)
    job = dict(device_id='phone', ui_batch_id='b', target_package='com.kfb.3d', qa_observe=True,
               runtime_environment='qa', qa_account_mask='138****1234', yaml_content='read only',
               ui_execution_contract='ui-v1', confirmed=True)
    assert not env._consume_confirmation(job)
    receipt = env._confirmation_path(job)
    receipt.parent.mkdir(parents=True)
    receipt.write_bytes(b'confirmed-visible-3-2')
    receipt.chmod(0o600)
    for mutation in [dict(qa_observe=False),dict(target_package='com.kfb.3dhd'),
                     dict(qa_account_mask='138****2334'), dict(device_id='pad'), dict(yaml_content='other'),
                     dict(runtime_environment='production')]:
        assert not env._consume_confirmation(dict(job, **mutation))
    assert env._consume_confirmation(job)
    assert not env._consume_confirmation(job)
    receipt.write_bytes(b'confirmed-visible-3-2')
    receipt.chmod(0o600)
    env.os.utime(receipt,(1,1))
    assert not env._consume_confirmation(job)


def test_short_mask_row_does_not_invent_missing_digits():
    phone = Mock(platform='ios',package='com.kfb.3d')
    row = page(('账户与安全', 41), ('修改手机号', 133), ('138******34', 134), ('13700001234', 225))
    row[2].set("bounds", "[200,134][340,154]")
    phone.source.return_value = row
    guard = env._ProfileCheck(phone)
    guard.source()
    assert guard.short == {'138******34'} and not guard.visible


def test_qa_hints_do_not_include_private_fields():
    from task_server.services.reviewed_smoke_plan import environment_hint
    for text, expected in [
        ('指定账号仅显示前 3 后 2 位', '登录确认'),
        ('平板设置页空白区域被遮挡', '空白区域'),
        ('平板应用或网页未处于 QA', 'HD'),
        ('无法确认活动画面，未点击关闭', '活动'),
        ('App 未确认开发者授权', '授权配置')]:
        hint = environment_hint(text + ' 13800001234')
        assert expected in hint and '138' not in hint


def test_short_mask_needs_both_local_approval_and_visible_matching_digits(monkeypatch):
    device = Mock(platform='ios',package='com.kfb.3d')
    row = page(('账户与安全', 41), ('修改手机号', 130), ('138******34', 130))
    row[2].set("bounds", "[200,130][340,150]")
    device.source.return_value = row
    monkeypatch.setattr(env,'open_panel',lambda guard,observe:guard.source())
    monkeypatch.setattr(env,'read_environment',lambda *args:('qa',{}))
    monkeypatch.setattr(env,'_current_target',lambda *args:True)
    monkeypatch.setattr(env,'leave_settings',Mock())
    confirm = Mock(side_effect=[False,True])
    monkeypatch.setattr(env,'_consume_confirmation',confirm)
    job=dict(runtime_environment='qa', device_id='test', target_package=device.package,
             qa_observe=True, qa_account_mask='138****9876')
    log=[]
    with pytest.raises(env.EnvironmentBlocked,match='登录确认'):
        env.verify_in_scope(device,job,log.append)
    confirm.assert_not_called()
    job['qa_account_mask']='138****1234'
    with pytest.raises(env.EnvironmentBlocked,match='登录确认'):
        env.verify_in_scope(device,job,log.append)
    env.verify_in_scope(device,job,log.append)
    assert any('后 2 位' in line for line in log)
    assert '138' not in str(log) and '末四位' not in str(log)


def test_tablet_cannot_borrow_authorization_from_unknown_app():
    device = Mock(platform='ios', package='com.kfb.3dhd.other')
    with pytest.raises(env.EnvironmentBlocked, match='应用不匹配'):
        env.authorize_panel(device, page())
    device.enter_secret.assert_not_called()


def test_qa_business_start_leaves_questionnaire_alone():
    device = Mock(platform='ios',package='com.kfb.3dhd')
    device.source.return_value=page(('请问你愿意推荐吗', 420), ('关闭', 620,'Button'), ('评分',500))
    env.prepare_ios_qa_home(device,lambda m:None)
    device.tap.assert_not_called()
    device.call.assert_not_called()
    device.restart.assert_called_once()


def _native_phone(*items):
    tree = page(*items)
    for item in tree.iter():
        item.set('package','com.kfb.model')
        item.set('resource-id','com.kfb.model:id/tv_title')
    return tree


def test_android_only_reads_the_confirmed_phone_row():
    phone = Mock(platform='android', package='com.kfb.model')
    profile = _native_phone(('我的设备', 40), ('13700001234', 75))
    settings = _native_phone(('设置',40), ('个人资料',120), ('账户安全',180), ('清理缓存空间',230))
    security = _native_phone(('账户与安全',40), ('修改手机号',120), ('138****1234',120), ('注销账号',320))
    security[2].set('resource-id','com.kfb.model:id/tv_right_text')
    security[2].set('bounds','[100,121][292,139]')
    panel = _native_phone(('应用接口环境',40), ('网页环境',120))
    phone.source.side_effect = [profile,settings,security,panel]
    guard=env._ProfileCheck(phone)
    guard.source()
    assert not guard.visible
    assert env.open_panel(guard,observe=True) is panel
    phone.tap.assert_called_once_with(*env.center(settings[2]))
    phone.back.assert_called_once_with(security)
    assert guard.visible == {'138****1234'}
    for field,value in [('resource-id','unrelated'),('bounds','[100,240][292,258]'),
                        ('text','138******34'),('visible','false'),('package','other')]:
        item=security[2]
        old=item.get(field,'')
        item.set(field,value)
        assert env._android_phone_account(security) is None
        item.set(field,old)
    security.append(ET.fromstring(ET.tostring(security[2])))
    assert env._android_phone_account(security) is None


@pytest.mark.parametrize('platform,app',[('android','com.kfb.model'),('ios','com.kfb.3dhd')])
def test_questionnaire_blocks_navigation_without_tapping_behind_it(platform,app):
    phone=Mock(platform=platform,package=app)
    phone.source.return_value=page(('我的',640), ('设置',50), ('1',150), ('5',150), ('10',150),
                                   ('非常不愿意',190), ('非常愿意',190), ('提交',300))
    with pytest.raises(env.EnvironmentBlocked,match='评分弹窗'):
        env.open_panel(phone,observe=True)
    phone.tap.assert_not_called()
    phone.back.assert_not_called()


@pytest.mark.parametrize('package,numbers,expect,help_text', [
    ('com.kfb.3dhd', ['137****5678'], '与指定账号不一致', '家长手机号'),
    ('com.kfb.model.hd', ['137****5678'], '与指定账号不一致', '家长手机号'),
    ('com.kfb.3dhd', [], '未读取到指定账号', '显示'),
    ('com.kfb.3dhd', ['137****5678', '138****1234'], '多个账号', '多个账号'),
    ('com.kfb.3d', ['137******78'], '与指定账号不一致', '登录账号'),
    ('com.kfb.3d', ['137****5678'], '与指定账号不一致', '登录账号'),
])
def test_qa_account_guidance_uses_only_unambiguous_evidence(monkeypatch, package, numbers, expect, help_text):
    from task_server.services.reviewed_smoke_plan import environment_hint
    tablet = package.endswith('hd')
    device = Mock(platform='ios' if package.startswith('com.kfb.3d') else 'android', package=package)
    row = page(('设置' if tablet else '账户与安全', 45),
               ('家长手机号' if tablet else '修改手机号', 275),
               *((number, 275) for number in numbers))
    for node in row[2:]:
        node.set('bounds', '[911,275][1040,301]')
    device.source.return_value = row
    monkeypatch.setattr(env, 'open_panel', lambda guard, observe: guard.source())
    monkeypatch.setattr(env, 'read_environment', lambda *args: ('qa', {}))
    monkeypatch.setattr(env, '_current_target', lambda *args: True)
    monkeypatch.setattr(env, 'leave_settings', Mock())
    confirmation = Mock(return_value=True)
    monkeypatch.setattr(env, '_consume_confirmation', confirmation)
    job = dict(runtime_environment='qa', device_id='test', target_package=package,
               qa_observe=True, qa_account_mask='138****1234')
    log = []
    with pytest.raises(env.EnvironmentBlocked, match=expect) as exc:
        env.verify_in_scope(device, job, log.append)
    assert help_text in environment_hint(str(exc.value) + ' 13700005678')
    assert all(digits not in str(log) + str(exc.value) + environment_hint(str(exc.value))
               for digits in ['137', '138', '1234', '5678'])
    confirmation.assert_not_called()
    device.tap.assert_not_called()
