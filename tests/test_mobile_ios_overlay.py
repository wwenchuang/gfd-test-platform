"""Scoped tests for the workbench iPhone OTA installer."""
import contextlib
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from scripts import mobile_ios_overlay as ota


class IOSOverlayTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.runner = SimpleNamespace(WORKSPACE=Path(temp.name), ios_connected_device_ids=lambda: [ota.DEVICE],
                                      ios_usb_forward=lambda _: contextlib.nullcontext(8100))
        self.job = dict(platform='ios', target_package=ota.BUNDLE, device_id=ota.DEVICE, job_id='job_123',
                        release_install=dict(url='https://www.pgyer.com/MGcnaqnM', build='234',
                                             version='2.0.5', code='79', message_id='om_abc'))
        self.before = dict(bundle=ota.BUNDLE, version='2.0.5', code='79', container_url='old')
        self.after = dict(self.before, container_url='new')

    def test_fresh_same_version_overlay_and_duplicate_delivery(self):
        def submit(_port, _notice, mark):
            mark()
        with patch.object(ota, 'snapshot', side_effect=[self.before, self.after]), \
                patch.object(ota, 'submit', side_effect=submit) as send:
            receipt = ota.install(self.job, self.runner)
            self.assertEqual(receipt['after'], self.after)
            self.assertEqual(receipt['before'], self.before)
            self.assertEqual(ota.install(self.job, self.runner), receipt)
            self.assertEqual(send.call_count, 1)

    def test_confirmation_response_loss_and_retry_only_reads(self):
        def submit(_port, _notice, mark):
            mark()
            raise RuntimeError('lost response')

        with patch.object(ota, 'snapshot', side_effect=[self.before, self.before]), \
                patch.object(ota, 'submit', side_effect=submit), patch.object(ota, 'READBACK_SECONDS', 0):
            with self.assertRaisesRegex(RuntimeError, '容器'):
                ota.install(self.job, self.runner)
        with patch.object(ota, 'snapshot', return_value=self.after), patch.object(ota, 'submit') as send:
            self.assertEqual(ota.install(self.job, self.runner)['after'], self.after)
            send.assert_not_called()

    def test_reject_another_device_and_untrusted_urls(self):
        for field, value in [('device_id', 'another-device'), ('url', 'https://www.pgyer.com.invalid/MGcnaqnM')]:
            with self.subTest(field=field), patch.object(ota, 'snapshot') as read:
                j = dict(self.job)
                if field == 'url':
                    j['release_install'] = dict(j['release_install'], url=value)
                else:
                    j[field] = value
                with self.assertRaises(ValueError):
                    ota.install(j, self.runner)
                read.assert_not_called()

    def test_only_exact_system_prompt_for_this_origin_and_application(self):
        good = '“www.pgyer.com”想要安装“智小白3D”'
        self.assertTrue(ota.confirmation_matches(good))
        for invalid in (good.replace('.com', '.com.bad'), good.replace('3D', '3D HD'), '安装'):
            self.assertFalse(ota.confirmation_matches(invalid))

    def test_device_page_checks_build_number_and_rejects_a_web_address_field(self):
        tree = ET.fromstring('''<XCUIElementTypeApplication>
            <XCUIElementTypeTextField label="地址" value="pgyer.com" visible="true"/>
            <XCUIElementTypeWebView>
              <XCUIElementTypeStaticText label="智小白3D" visible="true"/>
              <XCUIElementTypeLink label="安装" x="130" y="380" width="130" height="40" visible="true"/>
              <XCUIElementTypeStaticText label="2.0.5(build 234)" visible="false"/>
              <XCUIElementTypeTextField label="地址" value="www.pgyer.com" visible="true"/>
            </XCUIElementTypeWebView></XCUIElementTypeApplication>''')
        phone = Mock()
        phone.source.return_value = tree
        phone.call.return_value = {'value': {'width': 390, 'height': 844}}
        self.assertEqual(ota.verify_build(phone, tree, self.job['release_install']).get('label'), '安装')
        wrong = dict(self.job['release_install'], build='23')
        with patch.object(ota.time, 'sleep'), self.assertRaisesRegex(RuntimeError, 'Build'):
            ota.verify_build(phone, tree, wrong)
        tree[0].set('value', '\u200epgyer.com')
        ota.check_origin(tree)
        tree[0].set('value', 'pgyer.com\u200e.attacker.test')
        with self.assertRaisesRegex(RuntimeError, '域名'):
            ota.check_origin(tree)
        tree[0].set('value', 'pgyer.com.attacker.test')
        with self.assertRaisesRegex(RuntimeError, '域名'):
            ota.check_origin(tree)

    def test_wrong_version_in_new_container_fails_readback(self):
        with patch.object(ota, 'snapshot', return_value=dict(self.after, code='78')), \
                patch.object(ota, 'READBACK_SECONDS', 0), self.assertRaisesRegex(RuntimeError, '容器'):
            ota.readback(self.before, self.job['release_install'])


def test_safari_is_activated_before_opening_release_link():
    events = []
    phone = Mock()
    phone.launch.side_effect=lambda: events.append('launch')
    def call(method,path,body=None):
        events.append(path)
        return {'value':{'bundleId':ota.SAFARI}}
    phone.call.side_effect=call
    with patch.object(ota,'IOS',return_value=phone), patch.object(ota,'ready_page'), patch.object(ota,'verify_build'), patch.object(ota,'_click_install'), patch.object(ota,'confirm'):
        ota.submit(8100,{'url':'https://www.pgyer.com/test'},lambda:None)
    assert events[:3] == ['launch','/wda/activeAppInfo','/url']


NOTICE = dict(url='https://www.pgyer.com/example', version='2.0.6', build='250', code='80', message_id='om_example')


def release_page(y=400, *, visible=True, compact=True, version='2.0.6(build 250)', label='安装'):
    bar = ('<XCUIElementTypeOther name="TabBarItemTitle" label="地址" value="&#x200e;pgyer.com" visible="true"/>'
           if compact else '<XCUIElementTypeTextField label="地址" value="www.pgyer.com" visible="true"/>')
    return ET.fromstring(f'''<XCUIElementTypeApplication>{bar}
        <XCUIElementTypeWebView>
          <XCUIElementTypeStaticText label="智小白3D" visible="true"/>
          <XCUIElementTypeStaticText label="{version}" visible="false"/>
          <XCUIElementTypeLink label="{label}" x="130" y="{y - 20}" width="130" height="40"
                               visible="{str(visible).lower()}"/>
        </XCUIElementTypeWebView></XCUIElementTypeApplication>''')


class SafariPageTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.rect = dict(x=130, y=380, width=130, height=40)
        self.phone = Mock()
        self.phone.call.side_effect = self.call
        self.phone.touch.side_effect = lambda x, y, end: self.events.append('up' if end[1] < y else 'down')
        self.alert = '''<root><XCUIElementTypeAlert visible="true" label="“www.pgyer.com”想要安装“智小白3D”">
            <XCUIElementTypeButton label="安装" visible="true"/>
            <XCUIElementTypeButton label="取消" visible="true"/></XCUIElementTypeAlert></root>'''

    def call(self, method, path, body=None):
        if path == '/wda/activeAppInfo':
            return {'value': dict(bundleId=ota.SAFARI)}
        if path == '/url':
            return {'value': None}
        if path == '/window/size':
            return {'value': dict(width=390, height=844)}
        if path == '/element':
            self.assertEqual(body['using'], 'xpath')
            self.assertIn('XCUIElementTypeWebView', body['value'])
            self.assertIn('XCUIElementTypeLink', body['value'])
            return {'value': {'ELEMENT': 'link'}}
        if path == '/element/link/rect':
            return {'value': self.rect}
        if path == '/source':
            return {'value': self.alert}
        if path in ('/element/link/click', '/alert/accept'):
            self.events.append(path)
            return {'value': None}
        self.fail('Unexpected request ' + path)

    def submit(self, *trees):
        pages = iter(trees)
        self.phone.source.side_effect = lambda: next(pages, trees[-1])
        with patch.object(ota, 'IOS', return_value=self.phone), patch.object(ota.time, 'sleep'), \
                patch.object(ota.time, 'monotonic', side_effect=range(100)):
            ota.submit(8100, NOTICE, lambda: self.events.append('mark'))
        self.phone.tap.assert_not_called()

    def test_hidden_link_scrolls_past_ad_then_native_toolbar_collapses(self):
        self.submit(release_page(y=1080, visible=False, compact=False), release_page())
        self.assertEqual(self.events, ['up', '/element/link/click', 'mark', '/alert/accept'])

    def test_overshoot_scrolls_back_and_allows_english_install(self):
        self.submit(release_page(y=26, label='Install'), release_page(label='Install'))
        self.assertEqual(self.events, ['down', '/element/link/click', 'mark', '/alert/accept'])

    def test_hidden_link_scroll_budget_is_finite(self):
        with self.assertRaises(RuntimeError):
            self.submit(release_page(y=1130, visible=False))
        self.assertGreater(len(self.events), 0)
        self.assertLessEqual(len(self.events), 5)
        self.assertEqual(set(self.events), {'up'})

    def test_compact_safari_address_must_be_unambiguous_native_and_visible(self):
        ota.check_origin(release_page())
        for variant in ('web', 'hidden', 'fake-host', 'ambiguous', 'other-control'):
            page = release_page()
            if variant == 'web':
                page[1].append(page[0])
                page.remove(page[0])
            elif variant == 'hidden':
                page[0].set('visible', 'false')
            elif variant == 'fake-host':
                page[0].set('value', '\u200epgyer.com.attacker.test')
            elif variant == 'ambiguous':
                page.append(release_page(compact=False)[0])
            else:
                page[0].set('name', 'other')
            with self.subTest(variant=variant), self.assertRaisesRegex(RuntimeError, '域名'):
                ota.check_origin(page)

    def test_never_click_untrusted_or_changed_release(self):
        for change in ('origin', 'build', 'wrong-version', 'moved', 'duplicate', 'other-webview', 'rect'):
            good = release_page(compact=False)
            second = release_page(compact=False)
            if change == 'origin':
                second[0].set('value', 'www.pgyer.com.bad')
            elif change == 'build':
                second[1][1].set('label', '2.0.6(build 2500)')
            elif change == 'wrong-version':
                second[1][1].set('label', '2.0.8(build 250)')
            elif change == 'moved':
                second[1][2].set('y', '450')
            elif change == 'duplicate':
                second[1].append(release_page()[1][2])
            elif change == 'other-webview':
                other = ET.SubElement(second, 'XCUIElementTypeWebView')
                other.append(second[1][1])
                second[1].remove(second[1][1])
            else:
                self.rect['x'] = 50
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                self.submit(good, second)
            self.assertNotIn('/element/link/click', self.events)
            self.assertNotIn('mark', self.events)
            self.phone.tap.assert_not_called()

    def test_unrelated_or_multiple_alerts_cannot_be_confirmed(self):
        original = ET.fromstring(self.alert)
        for change in ('wrong-app', 'duplicate-alert', 'duplicate-button'):
            tree = ET.fromstring(self.alert)
            if change == 'wrong-app':
                tree[0].set('label', '“pgyer.com”想要安装“其他应用”')
            elif change == 'duplicate-alert':
                tree.append(original[0])
            else:
                tree[0].append(original[0][0])
            self.alert = ET.tostring(tree, encoding='unicode')
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                ota.confirm(self.phone, lambda: self.fail('marked unrelated install'))
            self.assertEqual(self.events, [])
            self.alert = ET.tostring(original, encoding='unicode')

    def test_current_release_and_another_build_in_same_page_are_ambiguous(self):
        page = release_page()
        page[1].append(release_page(version='2.0.6(build 251)')[1][1])
        with self.assertRaisesRegex(RuntimeError, 'Build'):
            self.submit(page)
        self.assertEqual(self.events, [])

    def test_scroll_cannot_continue_after_native_address_disappears(self):
        hidden = release_page(y=1100, visible=False)
        fake = release_page(y=900, visible=False)
        fake[1].append(fake[0])
        fake.remove(fake[0])
        with self.assertRaisesRegex(RuntimeError, '域名'):
            self.submit(hidden, fake, release_page())
        self.assertEqual(self.events, ['up'])

    def test_native_link_must_be_visible_even_if_center_is_within_viewport(self):
        self.submit(release_page(y=620, visible=False), release_page())
        self.assertEqual(self.events, ['up', '/element/link/click', 'mark', '/alert/accept'])
