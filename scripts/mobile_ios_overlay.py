"""Install an identified workbench release using the selected iPhone's Safari OTA UI."""
import contextlib
import fcntl
import json
import os
import re
import stat
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit

from mobile_app_environment import IOS, center

DEVICE = '00008110-000150CC21C2801E'
BUNDLE = 'com.kfb.3d'
SAFARI = 'com.apple.mobilesafari'
HOSTS = ('pgyer.com', 'www.pgyer.com')
INSTALL_LABELS = ('安装', 'Install')
MAX_SWIPES = 5
BUILD_LABEL = re.compile(r'(\d+(?:\.\d+)+)\s*[(（]\s*build\s*(\d+)\s*[)）]', re.I)
READBACK_SECONDS = 150
PASSWORD_FILE = Path.home() / 'Applications/MidsceneIOS/.pgy-mobile-install-password'


def release_url(url):
    parsed = urlsplit(url)
    if (parsed.scheme != 'https' or parsed.netloc not in HOSTS or parsed.query or parsed.fragment
            or not re.fullmatch(r'/(?:app/build/)?[A-Za-z0-9_-]+/?', parsed.path)):
        raise ValueError('iOS 通知没有有效的蒲公英分发地址')
    return url


def snapshot():
    with tempfile.TemporaryDirectory(prefix='ios-ota-info-') as directory:
        path = Path(directory) / 'app.json'
        try:
            subprocess.run(['xcrun', 'devicectl', 'device', 'info', 'apps', '--device', DEVICE,
                            '--bundle-id', BUNDLE, '--json-output', str(path)],
                           check=True, timeout=12, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            result = json.loads(path.read_text())['result']
            apps = [a for a in result['apps'] if a.get('bundleIdentifier') == BUNDLE]
            app, = apps
            url = app['url']
            if (not re.fullmatch(r'file:///private/var/containers/Bundle/Application/'
                                 r'[0-9a-fA-F-]{36}/[^/?#]+\.app/', url)
                    or not app.get('version') or not app.get('bundleVersion')):
                raise ValueError
            return dict(bundle=BUNDLE, version=app['version'], code=app['bundleVersion'], container_url=url)
        except (KeyError, ValueError, TypeError, OSError, subprocess.SubprocessError):
            raise RuntimeError('无法读取指定 iPhone 已安装手机版的版本和应用容器') from None


def nodes(root, kind, labels=(), visible=True):
    return [n for n in root.iter('XCUIElementType' + kind)
            if (not visible or n.get('visible') == 'true')
            and (not labels or any(n.get(k) in labels for k in ('name', 'label')))]


def check_origin(root):
    # A web page can supply its own field named Address. Only use Safari's native toolbar.
    web_nodes = {n for web in root.iter('XCUIElementTypeWebView') for n in web.iter()}
    fields = [n for n in nodes(root, 'TextField', ('地址', 'Address', 'URL'))
              if n not in web_nodes]
    # Safari collapses the native address bar into a tab title after a swipe.
    fields.extend(n for n in nodes(root, 'Other') if n not in web_nodes
                  and n.get('name') == 'TabBarItemTitle' and n.get('label') in ('地址', 'Address'))
    if len(fields) == 1:
        value = fields[0].get('value', '').strip().removeprefix('\u200e')
        if value in HOSTS or (value.startswith('https://') and urlsplit(value).netloc in HOSTS):
            return
    raise RuntimeError('未从 Safari 地址栏核实蒲公英官方域名')


def control(root, kind, labels):
    matches = nodes(root, kind, labels)
    return matches[0] if len(matches) == 1 else None


def password():
    try:
        with os.fdopen(os.open(PASSWORD_FILE, os.O_RDONLY | os.O_NOFOLLOW)) as f:
            st = os.fstat(f.fileno())
            if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077
                    or not 0 < st.st_size <= 256):
                raise ValueError
            value = f.read().strip()
            if not value or '\n' in value or '\r' in value:
                raise ValueError
            return value
    except (ValueError, OSError):
        raise RuntimeError('执行机缺少可用的 iOS 分发密码配置') from None


def ready_page(phone):
    deadline = time.monotonic() + 28
    entered = False
    while time.monotonic() < deadline:
        root = phone.source()
        fields = nodes(root, 'SecureTextField')
        # A large banner may push both the title and install link below the fold.
        if not fields and nodes(root, 'StaticText', ('智小白3D',), visible=False):
            check_origin(root)
            return root
        if not entered and len(fields) == 1:
            check_origin(root)
            element = phone.call('POST', '/element', {'using': 'class name',
                                 'value': 'XCUIElementTypeSecureTextField'})['value']
            uid = next(iter(element.values()))
            phone.call('POST', '/element/' + uid + '/click', {})
            phone.call('POST', '/element/' + uid + '/value', {'value': list(password())})
            # WebDriver's element click also brings the submit control into view above the keyboard.
            candidates = nodes(root, 'Button', ('立刻进入', '立即进入', 'Enter'), visible=False)
            if len(candidates) != 1:
                raise RuntimeError('分发页密码提交按钮不唯一')
            label = candidates[0].get('label')
            control_id = phone.call('POST', '/element', {'using': 'accessibility id', 'value': label})['value']
            phone.call('POST', '/element/' + next(iter(control_id.values())) + '/click', {})
            entered = True
        time.sleep(.6)
    raise RuntimeError('Safari 未显示智小白3D 手机版安装入口，请核对分发密码和页面')


def _release_link(root, expected):
    """Bind title, Build and link to one WebView. Never combine a nested ad with the release."""
    check_origin(root)
    parents = {child: parent for parent in root.iter() for child in parent}

    def owner(node):
        while node is not None and node.tag != 'XCUIElementTypeWebView':
            node = parents.get(node)
        return node

    titles = {owner(n) for n in nodes(root, 'StaticText', ('智小白3D',), visible=False)}
    builds = {}
    for node in nodes(root, 'StaticText', visible=False):
        match = BUILD_LABEL.fullmatch((node.get('label') or '').strip())
        if match:
            builds.setdefault(owner(node), set()).add(match.groups())
    pages = [web for web in titles if web is not None and expected in builds.get(web, ())]
    if not pages:
        return None
    if len(pages) != 1 or len(builds[pages[0]]) != 1:
        raise RuntimeError('蒲公英 Build 信息不唯一')
    links = [n for n in nodes(root, 'Link', INSTALL_LABELS, visible=False) if owner(n) is pages[0]]
    if len(links) > 1:
        raise RuntimeError('蒲公英安装入口不唯一')
    return links[0] if links else None


def verify_build(phone, root, notice):
    expected = (notice['version'], notice['build'])
    size = phone.call('GET', '/window/size')['value']
    width, height = int(size['width']), int(size['height'])
    x = width // 2
    for attempt in range(MAX_SWIPES + 1):
        link = _release_link(root, expected)
        if link is not None:
            cx, cy = center(link)
            if link.get('visible') == 'true' and 0 < cx < width and height * .12 < cy < height * .80:
                # Recheck the release after layout settles, before selecting the native element.
                time.sleep(.25)
                fresh = phone.source()
                current = _release_link(fresh, expected)
                if (current is None or nodes(fresh, 'Link', INSTALL_LABELS) != [current]
                        or center(current) != (cx, cy)):
                    raise RuntimeError('安装前页面内容或入口位置已变化，请核对蒲公英 Build')
                return current
        if attempt == MAX_SWIPES:
            break
        start, end = height * 72 // 100, height * 29 // 100
        if link is not None and cy < height // 2:
            start, end = end, start
        phone.touch(x, start, (x, end))
        time.sleep(.8)
        root = phone.source()
    raise RuntimeError('手机分发页未定位到匹配版本和 Build 的可见安装入口')


def _click_install(phone, link):
    # Never tap the old screen coordinates after a banner or toolbar has moved.
    selector = ("//XCUIElementTypeWebView//XCUIElementTypeLink[@visible='true' and "
                "(@label='安装' or @label='Install' or @name='安装' or @name='Install')]")
    element = phone.call('POST', '/element', {'using': 'xpath', 'value': selector})['value']
    uid = next(iter(element.values()))
    rect = phone.call('GET', '/element/' + uid + '/rect')['value']
    x, y = center(link)
    if (rect['width'] <= 0 or rect['height'] <= 0 or abs(rect['x'] + rect['width'] / 2 - x) >= 3
            or abs(rect['y'] + rect['height'] / 2 - y) >= 3):
        raise RuntimeError('蒲公英安装控件位置已变化，未点击')
    phone.call('POST', '/element/' + uid + '/click', {})


def confirmation_matches(label):
    return bool(re.fullmatch(r'[“"](?:www\.)?pgyer\.com[”"]\s*想要安装\s*[“"]智小白3D[”"]',
                             label or '') or re.fullmatch(
        r'[“"](?:www\.)?pgyer\.com[”"] would like to install [“"]智小白3D[”"]\.?',
        label or '', re.I))


def confirm(phone, mark):
    until = time.monotonic() + 22
    while time.monotonic() < until:
        root = ET.fromstring(phone.call('GET', '/source')['value'])
        alerts = nodes(root, 'Alert')
        if alerts:
            if len(alerts) != 1 or not confirmation_matches(alerts[0].get('label')):
                raise RuntimeError('iOS 安装弹窗的来源或目标应用不符')
            button = control(alerts[0], 'Button', ('安装', 'Install'))
            cancel = control(alerts[0], 'Button', ('取消', 'Cancel'))
            if button is None or cancel is None:
                raise RuntimeError('iOS 安装确认按钮不明确')
            mark()
            phone.call('POST', '/alert/accept', {'name': button.get('label')})
            return
        time.sleep(.6)
    raise RuntimeError('iOS 未显示蒲公英安装智小白3D 的系统确认弹窗')


def submit(port, notice, mark):
    phone = IOS(port, SAFARI)
    try:
        phone.launch()
        until = time.monotonic() + 12
        while phone.call('GET', '/wda/activeAppInfo')['value'].get('bundleId') != SAFARI:
            if time.monotonic() >= until:
                raise RuntimeError('Safari 未进入前台，尚未打开安装页面')
            time.sleep(.4)
        phone.call('POST', '/url', {'url': notice['url'], 'bundleId': SAFARI})
        root = ready_page(phone)
        link = verify_build(phone, root, notice)
        _click_install(phone, link)
        confirm(phone, mark)
    finally:
        with contextlib.suppress(Exception):
            phone.close()


def save(path, state):
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as f:
        json.dump(state, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def readback(before, notice):
    deadline = time.monotonic() + READBACK_SECONDS
    while True:
        try:
            after = snapshot()
        except RuntimeError:
            after = None
        if after and before['container_url'] != after['container_url']:
            if after['version'] == notice['version'] and after['code'] == notice['code']:
                return after
        if time.monotonic() >= deadline:
            raise RuntimeError('iOS 安装确认已尝试，尚未读到本次新应用容器与目标版本，请复核同一任务')
        time.sleep(2)


def install(job, runner):
    notice = job.get('release_install')
    job_id = job.get('job_id')
    if (job.get('platform') != 'ios' or job.get('device_id') != DEVICE or job.get('target_package') != BUNDLE
            or not isinstance(job_id, str) or not re.fullmatch(r'[\w-]{1,128}', job_id)
            or not isinstance(notice, dict) or not all(isinstance(notice.get(k), str)
               for k in ('url', 'version', 'code', 'build', 'message_id'))
            or not re.fullmatch(r'\d+(?:\.\d+)+', notice['version']) or not notice['code'].isdigit()
            or not notice['build'].isdigit() or not re.fullmatch(r'om_[a-zA-Z0-9]+', notice['message_id'])):
        raise ValueError('iOS 安装任务的目标设备、包名或通知不匹配')
    release_url(notice['url'])
    directory = Path(runner.WORKSPACE) / job_id
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    state_file = directory / 'ios-overlay-state.json'
    with (directory / 'ios-overlay.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('同一 iOS 覆盖安装任务正在执行') from None
        state = json.loads(state_file.read_text()) if state_file.exists() else {}
        if state and state.get('notice') != notice:
            raise ValueError('iOS 安装任务的通知已变化')
        if state.get('receipt'):
            return state['receipt']
        if DEVICE not in runner.ios_connected_device_ids():
            raise RuntimeError('指定 iPhone 未连接')
        if not state:
            state = dict(notice=notice, before=snapshot())

            def mark():
                state['confirmation_attempt'] = time.time()
                save(state_file, state)

            try:
                with runner.ios_usb_forward(DEVICE) as port:
                    submit(port, notice, mark)
            except Exception:
                if not state_file.exists():
                    raise
        if not state.get('confirmation_attempt') or time.time() - state['confirmation_attempt'] > 900:
            raise RuntimeError('iOS 安装确认回执已过核验时段，请按原任务人工复核')
        after = readback(state['before'], notice)
        receipt = dict(platform='ios', device_id=DEVICE, device=DEVICE, bundle=BUNDLE, package=BUNDLE,
                       verified=True, mode='upgrade', version_code=after['code'],
                       version=after['version'], code=after['code'], build=notice['build'],
                       message_id=notice['message_id'], method='ios_safari_ota', before=state['before'], after=after)
        save(state_file, dict(state, receipt=receipt))
        return receipt
