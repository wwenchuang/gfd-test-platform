import pytest
from task_server.services.mobile_ui_edition import PHONE, TABLET, edition_from_text


@pytest.mark.parametrize('title,expected', [
    ('[iPhone] 调研', PHONE), ('手机端 问卷', PHONE), ('平板端', TABLET),
    ('智小白 3DHD', TABLET), ('【iPad】问卷', TABLET), ('Pad首页', TABLET),
    ('手机号验证', None), ('手机号码登录', None), ('APP 首页', None), ('APP、Pad', None),
    ('手机和平板的问卷', None), ('padding', None), ('Android / iOS', None),
    ('手机绑定的数量', PHONE), ('FHD 显示器', None), ('平板填写手机号', TABLET),
])
def test_ui_scope(title, expected):
    assert edition_from_text(title) == expected


def test_phone_number_in_hd_title_does_not_schedule_a_phone():
    from task_server.services import requirement_auto_smoke as smoke
    fields = [{'field_name': '平台', 'field_value': [{'label': 'iOS'}, {'label': 'Android'}]}]
    for title in ('Pad 端手机号登录', 'HD版输入手机号', 'Tablet 端验证码', 'iPad APP 设置页'):
        assert {app for app, os in smoke.editions(title, fields)} == {smoke.HD}
    for title in ('APP、Pad', '手机和平板', 'iPhone / iPad', 'APP, iPad'):
        assert {app for app, os in smoke.editions(title, fields)} == {smoke.HD, smoke.PHONE}


def test_android_tablet_phone_package_alone_is_not_a_phone():
    from task_server.services import requirement_auto_smoke as smoke
    device = dict(model='HONOR MagicPad3 Pro', platform='android', device_id='d', status='online',
                  installed_apps=[dict(package=smoke.PHONE, installed=True, version_name='1', version_code='2')])
    assert not smoke.device_options({'r': dict(online=True, devices=[device])}, smoke.PHONE, 'android', '1')
