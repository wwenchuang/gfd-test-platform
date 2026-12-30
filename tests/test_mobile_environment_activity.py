"""Runner-only regression checks. No device connection or account lookup."""
import sys
from types import SimpleNamespace
import xml.etree.ElementTree as ET

import pytest

import mobile_app_environment as env


APP = 'com.kfb.model'
BUNDLE = 'com.kfb.3d'
LOGIN = APP + '/.worklogin.signin.LoginActivity'
MAIN = APP + '/.main.shell.MainActivity'


def activity(name, prefix='mResumedActivity: '):
    return f'  {prefix}ActivityRecord{{a1 u0 {name} t42}}\n'


def window(name):
    return f'  mCurrentFocus=Window{{1ab u0 {name}}}\n'


class Phone:
    device_id = 'virtual'
    def __init__(self, platform, *frames):
        self.platform = platform
        self.package = APP if platform == 'android' else BUNDLE
        self.frames = list(frames)
        self.foreground = self.package
        self.current = window(MAIN)
        self.resumed = activity(MAIN)
        self.clicks = []
        self.ids = [{'ELEMENT': 'btn'}]
        self.reads = 0

    def launch(self):
        pass

    def restart(self):
        pass

    def source(self):
        self.reads += 1
        return self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]

    def tap(self, x, y):
        self.clicks.append((x, y))

    def call(self, *parts):
        if self.platform == 'android':
            if parts == ('shell', 'dumpsys', 'window'):
                return self.current.encode()
            if parts == ('shell', 'dumpsys', 'activity', 'activities'):
                return self.resumed.encode()
        elif parts[:2] == ('GET', '/wda/activeAppInfo'):
            return {'value': {'bundleId': self.foreground}}
        elif parts[:2] == ('POST', '/elements'):
            assert parts[2] == {'using': 'accessibility id', 'value': '关闭活动弹框'}
            return {'value': self.ids}
        elif parts[:2] == ('GET', '/element/btn/rect'):
            return {'value': dict(x=10, y=20, width=40, height=30)}
        elif parts[:2] == ('POST', '/element/btn/click'):
            self.clicks.append('btn')
            return {'value': None}
        raise AssertionError(parts)


def home():
    return ET.Element('home')


def modal(platform, labels=None, package=APP, dx=0):
    root = ET.Element('page')
    close = '关闭活动' if platform == 'android' else '关闭活动弹框'
    for label in labels or [close, '查看活动']:
        x = (10 if label == close else 100) + dx
        if platform == 'android':
            ET.SubElement(root, 'node', {'package': package, 'content-desc': label, 'clickable': 'true',
                            'enabled': 'true', 'bounds': f'[{x},20][{x+40},50]'})
        else:
            ET.SubElement(root, 'button', type='XCUIElementTypeButton', visible='true', enabled='true',
                          label=label, name=label, x=str(x), y='20', width='40', height='30')
    return root


@pytest.fixture(autouse=True)
def fake_runner(monkeypatch):
    monkeypatch.setitem(sys.modules, 'mobile_environment_guest_login', SimpleNamespace(
        GuestLoginBlocked=RuntimeError, recover_guest=lambda *args: False))
    monkeypatch.setattr(env.time, 'sleep', lambda _: None)
    monkeypatch.setattr(env, '_verified_scopes', {})
    def no_account(*args, **kwargs):
        raise AssertionError('login focus was accepted')
    monkeypatch.setattr(env, 'os', SimpleNamespace(open=no_account, fdopen=no_account, O_RDONLY=0, O_NOFOLLOW=0))


def check_login(phone):
    env.sign_in_test_account(phone, home(), 'qa')


@pytest.mark.parametrize('prefix', ['topResumedActivity=', 'mResumedActivity: ', 'ResumedActivity: '])
def test_unique_login_and_full_window_name(prefix):
    phone = Phone('android')
    phone.resumed = activity(LOGIN, prefix)
    phone.current = window(LOGIN.replace('/.', '/' + APP + '.'))
    with pytest.raises(AssertionError, match='focus was accepted'):
        check_login(phone)


@pytest.mark.parametrize('resumed,focused', [
    (activity(LOGIN), window(MAIN)), (activity(LOGIN), window(LOGIN + 'Fake')),
    (activity(LOGIN, 'topResumedActivity='), window(LOGIN) * 2),
    (activity(LOGIN, 'topResumedActivity='), window(LOGIN).replace('u0', 'u10')),
    (activity(LOGIN, 'topResumedActivity='), window(LOGIN + '$Other')),
    (activity(LOGIN, 'topResumedActivity=') + activity(MAIN), window(LOGIN)),
    (activity(LOGIN, 'topResumedActivity=') + activity(MAIN).replace('u0', 'u1'), window(LOGIN)),
    (activity(LOGIN, 'mLastResumedActivity='), window(LOGIN)),
    (activity(LOGIN).replace('u0', 'u1'), window(LOGIN)),
    (activity(LOGIN, 'topResumedActivity='), ''),
])
def test_inconsistent_login_cannot_open_account(resumed, focused):
    phone = Phone('android')
    phone.current, phone.resumed = focused, resumed
    with pytest.raises(env.EnvironmentBlocked, match='登录页面'):
        check_login(phone)


def exercise(phone, monkeypatch, restart=False):
    def verify(device, target, progress):
        device.launch()
        assert device.source().tag == 'home'
        if restart:
            device.restart()
            assert device.source().tag == 'home'
    monkeypatch.setattr(env, 'verify', verify)
    job = dict(device_id='virtual', target_package=phone.package, runtime_environment='qa',
               runtime_environment_scope='1' * 64, job_id='example')
    notes = []
    env.verify_in_scope(phone, job, notes.append)
    return notes


@pytest.mark.parametrize('platform,click', [('android', (30, 35)), ('ios', 'btn')])
def test_popup_appears_late_at_start_and_again_after_restart(platform, click, monkeypatch):
    frames = [home(), modal(platform), modal(platform), home()]
    phone = Phone(platform, *(frames * 2))
    notes = exercise(phone, monkeypatch, restart=True)
    assert phone.clicks == [click, click]
    assert len([s for s in notes if '已关闭活动' in s]) == 2


@pytest.mark.parametrize('platform', ['android', 'ios'])
def test_popup_stays_visible_never_double_taps(platform, monkeypatch):
    phone = Phone(platform, modal(platform))
    with pytest.raises(env.EnvironmentBlocked):
        exercise(phone, monkeypatch)
    assert len(phone.clicks) == 1 and phone.reads < 12
    assert not env._verified_scopes


@pytest.mark.parametrize('platform', ['android', 'ios'])
@pytest.mark.parametrize('bad', ['duplicate', 'partial', 'wrong-app', 'moving', 'disabled'])
def test_unsafe_controls_never_tapped(platform, bad, monkeypatch):
    popup = modal(platform)
    phone = Phone(platform, popup)
    if bad == 'duplicate':
        popup.append(popup[0])
    elif bad == 'partial':
        popup.remove(popup[1])
    elif bad == 'wrong-app':
        phone.current = window(MAIN + 'Fake')
        phone.foreground = 'com.other'
    elif bad == 'moving':
        phone.frames.append(modal(platform, dx=40))
    else:
        popup[0].set('enabled', 'false')
    with pytest.raises(env.EnvironmentBlocked):
        exercise(phone, monkeypatch)
    assert not phone.clicks and not env._verified_scopes


def test_foreign_node_cannot_dismiss_android_activity(monkeypatch):
    phone = Phone('android', modal('android', package='com.other'))
    with pytest.raises(env.EnvironmentBlocked):
        exercise(phone, monkeypatch)
    assert not phone.clicks


def test_ambiguous_wda_elements_block_click(monkeypatch):
    phone = Phone('ios', modal('ios'))
    phone.ids.append({'ELEMENT': 'other'})
    with pytest.raises(env.EnvironmentBlocked):
        exercise(phone, monkeypatch)
    assert not phone.clicks


@pytest.mark.parametrize('platform', ['android', 'ios'])
def test_unrelated_ui_not_tapped(platform, monkeypatch):
    phone = Phone(platform, home())
    exercise(phone, monkeypatch)
    assert not phone.clicks and phone.reads < 6


@pytest.mark.parametrize('platform', ['ios', 'android'])
def test_popup_after_two_initial_home_frames(platform, monkeypatch):
    popup = modal(platform)
    phone = Phone(platform, home(), home(), popup, popup, home())
    exercise(phone, monkeypatch)
    assert len(phone.clicks) == 1


def test_ios_must_recheck_foreground_after_wda_lookup(monkeypatch):
    phone = Phone('ios', modal('ios'))
    real_call = phone.call
    def changed(*parts):
        result = real_call(*parts)
        if parts[1] == '/element/btn/rect':
            phone.foreground = 'com.other'
        return result
    phone.call = changed
    with pytest.raises(env.EnvironmentBlocked):
        exercise(phone, monkeypatch)
    assert not phone.clicks


@pytest.mark.parametrize('platform', ['ios', 'android'])
def test_no_touching_other_apps_even_with_the_same_modal(platform, monkeypatch):
    phone = Phone(platform, modal(platform))
    phone.package = 'com.other'
    def verify(device, target, progress):
        device.launch()
        assert device.source().tag == 'page'
    monkeypatch.setattr(env, 'verify', verify)
    env.verify_in_scope(phone, dict(device_id='virtual', target_package='com.other',
                                    runtime_environment='production'), lambda _: None)
    assert not phone.clicks and phone.reads == 1


def test_partial_disappearance_does_not_count_as_a_closed_popup(monkeypatch):
    popup = modal('android')
    phone = Phone('android', popup, popup, modal('android', ['查看活动']))
    with pytest.raises(env.EnvironmentBlocked):
        exercise(phone, monkeypatch)
    assert len(phone.clicks) == 1 and not env._verified_scopes


def test_second_popup_before_restart_cannot_be_dismissed_twice(monkeypatch):
    popup = modal('android')
    phone = Phone('android', popup, popup, home(), popup)
    def verify(device, target, progress):
        device.launch()
        assert device.source().tag == 'home'
        device.source()
    monkeypatch.setattr(env, 'verify', verify)
    with pytest.raises(env.EnvironmentBlocked):
        env.verify_in_scope(phone, dict(device_id='virtual', target_package=APP,
                                       runtime_environment='qa'), lambda _: None)
    assert len(phone.clicks) == 1 and not env._verified_scopes


UPDATE = APP + '/com.mango.bridge.update.ui.AppUpdateTransAct'


def update_modal():
    root = home()
    for suffix, label, box in [
            ('title', '发布新版本啦', '[30,20][130,60]'),
            ('update_content_title', '更新内容', '[30,80][130,115]'),
            ('btn_later', '下次再说', '[10,200][100,250]'),
            ('btn_update', '立即更新', '[120,200][210,250]')]:
        ET.SubElement(root, 'node', {'package': APP, 'resource-id': APP + ':id/base_u3d_dlg_' + suffix,
                                    'text': label, 'bounds': box, 'enabled': 'true', 'clickable': 'true'})
    return root


def update_guard(*frames):
    phone = Phone('android', *frames)
    phone.current = window(UPDATE)
    phone.device_id = 'UQG0220513008845'
    return phone, env.preflight_device(phone, lambda _: None, env.EnvironmentBlocked, env.bounds)


def test_update_preflight_rechecks_native_choice_and_exit():
    panel = update_modal()
    phone, guard = update_guard(panel, panel, home())
    phone.tap = lambda x, y: (phone.clicks.append((x, y)), setattr(phone, 'current', window(MAIN)))
    guard.launch()
    guard.source()
    assert phone.clicks == [(55, 225)]


@pytest.mark.parametrize('bad', ['stuck', 'other', 'force', 'overlap', 'moves', 'disabled', 'foreign'])
def test_update_preflight_never_touches_unsafe_button(bad):
    panel, again = update_modal(), update_modal()
    phone, guard = update_guard(panel, again)
    if bad == 'force':
        panel.remove(panel[2])
    if bad == 'other':
        phone.current = window(MAIN)
    if bad == 'overlap':
        panel[3].set('bounds', panel[2].get('bounds'))
    if bad == 'moves':
        again[2].set('bounds', '[1,200][80,250]')
    if bad == 'disabled':
        panel[2].set('enabled', 'false')
    if bad == 'foreign':
        panel[2].set('package', 'other')
    with pytest.raises(env.EnvironmentBlocked):
        guard.source()
    assert phone.clicks == ([(55, 225)] if bad == 'stuck' else [])


@pytest.mark.parametrize("known", [True, False])
def test_drop_stale_home_frame_on_update_transition(known):
    phone, guard = update_guard(update_modal(), update_modal(), home())
    original = phone.source
    def transition():
        phone.source = original
        raise env.EnvironmentBlocked('当前界面不属于目标应用，已丢弃预检画面')
    phone.source = transition
    phone.tap = lambda x, y: (phone.clicks.append((x, y)), setattr(phone, 'current', window(MAIN)))
    if known:
        guard.source()
        assert phone.clicks == [(55, 225)]
    else:
        phone.current = window('other/.Login')
        with pytest.raises(env.EnvironmentBlocked, match='丢弃'):
            guard.source()
        assert not phone.clicks


def test_qa_android_campaign_guard_does_not_touch_unverified_or_survey(monkeypatch):
    from mobile_environment_guard import qa_observe_guard
    phone=Phone('android',modal('android'))
    guard=qa_observe_guard(phone,lambda _:None,env.EnvironmentBlocked,env.bounds)
    guard.restart()
    with pytest.raises(env.EnvironmentBlocked, match='画面'):
        guard.source()
    assert not phone.clicks
    survey=modal('android',['非常愿意','不愿意','关闭'])
    phone.frames=[survey]
    guard.restart()
    assert guard.source() is survey
    assert not phone.clicks
    phone.package='other.app'
    assert qa_observe_guard(phone,lambda _:None,env.EnvironmentBlocked,env.bounds) is phone
