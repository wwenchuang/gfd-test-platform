"""Narrow native controls for environment preflight, never for business steps."""
import base64
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import time


_ANDROID = 'com.kfb.model'
_IOS = 'com.kfb.3d'
_RESUMED = re.compile(r'^(?:topResumedActivity\s*=|mResumedActivity\s*:|ResumedActivity\s*:)\s*(.*)$')
_FOCUS = re.compile(r'^mCurrentFocus\s*=\s*(.*)$')


def _records(raw, marker):
    return [match[1] for line in raw.decode(errors='replace').splitlines()
            if (match := marker.match(line.strip()))]


def _exact(record, kind, suffix):
    # Anchor the owner and the complete component. In particular, never match
    # u10, a different app's activity, LoginActivity$Other or a previous task.
    match = re.match(kind + r'\{[^\s}]+\s+u0\s+([^\s}]+)(?=[\s}])', record)
    return bool(match and match[1] in (_ANDROID + '/' + suffix, _ANDROID + '/' + _ANDROID + suffix))


def _focused(device, suffix):
    windows = _records(device.call('shell', 'dumpsys', 'window'), _FOCUS)
    return len(windows) == 1 and _exact(windows[0], 'Window', suffix)


def login_focused(device):
    if device.package != _ANDROID:
        return False
    suffix = '.worklogin.signin.LoginActivity'
    active = _records(device.call('shell', 'dumpsys', 'activity', 'activities'), _RESUMED)
    return (bool(active) and all(_exact(item, 'ActivityRecord', suffix) for item in active)
            and _focused(device, suffix))


def preflight_device(device, progress, blocked, bounds):
    if ((device.platform == 'android' and device.package == _ANDROID) or
            (device.platform == 'ios' and device.package == _IOS)):
        return _Preflight(device, progress, blocked, bounds)
    return device


def qa_observe_guard(device, progress, blocked, bounds):
    """Never use a generic dismiss action on an unverified login or survey."""
    if device.platform == 'android' and device.package == _ANDROID:
        guard = _Preflight(device, progress, blocked, bounds)
        guard._known_only = guard._qa_observe = True
        return guard
    return qa_ios_guard(device, progress, blocked, bounds)


def qa_ios_guard(device, progress, blocked, bounds):
    """Only close verified campaign artwork in the current QA application."""
    if device.platform != 'ios' or device.package not in (_IOS, 'com.kfb.3dhd'):
        return device
    guard = _Preflight(device, progress, blocked, bounds)
    guard._known_only = guard._qa_observe = True
    return guard


def dismiss_startup_activities(device, progress, blocked, bounds):
    """Check one already-launched business app, without relaunch or navigation."""
    guard = preflight_device(device, progress, blocked, bounds)
    if guard is device:
        raise blocked('活动检查仅支持指定的智小白 3D 应用')
    guard._opening = guard._known_only = True
    return guard.source()


# 6 x 8 mean RGB tiles, exclusively the middle of the campaign artwork.
# References average the two native captures. No screen positions or user data.
_ART = {
    '晒单耗材': base64.b64decode(
        'aLjHb7e+lrGgmMXQf8vfVsvpgdfi7eCN8uzj6Obm6+flouL25N6U7uTC7ubj2d/o'
        '4d7g7ufb+N5w7OLQ7OPTo7Gr17GV3tbK99xp6Obo2OLij77G0KB40szK9MxS5N3P'
        '8OHUyLel7djJ8NzA8MNt9dqn593b8efm8Ofh6uDb9+HK6LZ05M/D7t/Z6NzP+OHH'),
    '圣诞': base64.b64decode(
        'rZdOp5dVlIxom5VvaXaWh4VopK7bqrPcn6rbpLDclKPbmabbna7aorHavb3Nzsaw'
        'qrHZnq3agKL2rLj13tK17tR4w8L0kan1la71usH00eDNqs2ZwMi0n7Lxt7/21Lq1'
        'odHMmbyDu59tr7Psucjzt9jDsNO5r6qYkYxqrLPW6Mqa3dqDyMtgiqxlmZFxrMaf'),
    '教育': base64.b64decode(
        'psn+zuH+qs3+wtr+msP+i7z+rrTzuLTxvqvsyrTt4LPo8r/o+qfw9rHy86vw8LXs'
        '7r3x5sP05evz8u3l5ODZ5eLb7+3l6ezv5+3uzsm80sy/1tDF2NPK5+rn5ersnJWH'
        '2NHB1NDEm5WH5Ofk4+jsqqOT29XHzcWzsJ6Lzr254+jryMK0wraawLOV2qCD0qGZ'),
}


def _rgb(data, x, y, width, height):
    # The macOS launchers use /usr/bin/python3 without Pillow. sips works
    # offline. Its input and cropped output live only in a private temp dir.
    try:
        from PIL import Image
    except ImportError:
        with tempfile.TemporaryDirectory(prefix='midscene-art-') as directory:
            src, dst = Path(directory)/'frame.png', Path(directory)/'art.bmp'
            src.write_bytes(data)
            subprocess.run(['/usr/bin/sips', '-c', str(height), str(width), '--cropOffset',
                            str(y), str(x), '-s', 'format', 'bmp', str(src), '--out', str(dst)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, check=True)
            bmp = dst.read_bytes()
        w, h, planes, bits, mode = struct.unpack_from('<iiHHI', bmp, 18)
        if (bmp[:2] != b'BM' or (w,h,planes) != (width,-height,1)
                or (bits,mode) not in ((24,0),(32,3))):
            raise ValueError('unrecognized artwork bitmap')
        offset = struct.unpack_from('<I', bmp, 10)[0]
        step = bits//8
        stride = ((width*step+3)//4)*4
        if len(bmp) != offset + stride*height:
            raise ValueError('incomplete artwork bitmap')
        def pixel(col, row):
            pos = offset + row*stride + col*step
            return bmp[pos:pos+3][::-1]
        return pixel
    import io
    with Image.open(io.BytesIO(data)) as image:
        sample = image.crop((x, y, x+width, y+height)).convert('RGB')
    return lambda col, row: sample.getpixel((col, row))


def _artwork(data, view, viewport=None, *, tablet=False):
    if not (24 <= len(data) <= 16000000 and data[:8] == b'\x89PNG\r\n\x1a\n'
            and data[12:16] == b'IHDR'):
        return None
    sw, sh = struct.unpack_from('>II', data, 16)
    if not (320 <= min(sw,sh) and sw*sh <= 10000000 and (sw > sh if tablet else sw < sh)):
        return None
    scale = 1
    if viewport is not None:
        scale = sw // viewport['width']
        if scale not in (1,2,3) or (viewport['width']*scale, viewport['height']*scale) != (sw,sh):
            return None
    x, y, right, bottom = (int(v*scale) for v in view)
    w, h = right-x, bottom-y
    lower, upper = (.25, .36) if tablet else (.70, .85)
    if not (0 <= x < right <= sw and 0 <= y < bottom <= sh and sw*lower <= w <= sw*upper):
        return None
    width, height = w*40//100, h*33//100
    pixel = _rgb(data, x+w*30//100, y+h*32//100, width, height)
    values = []
    for row in range(8):
        for col in range(6):
            pixels = [pixel(i,j) for j in range(row*height//8, (row+1)*height//8, 4)
                      for i in range(col*width//6, (col+1)*width//6, 4)]
            values.extend(sum(channel)//len(channel) for channel in zip(*pixels))
    for name, target in _ART.items():
        diff = [abs(a-b) for a,b in zip(values,target)]
        if len(diff) == len(target) == 144 and max(diff) <= 15 and sum(diff) <= 4*len(diff):
            return name
    return None


def _art_layout(pair):
    (x,y,r,b), (left,top,right,bottom) = pair
    width = right-left
    return (1.48*width <= bottom-top <= 1.56*width and
            0 < y-bottom < .08*width and abs(x+r-left-right) < .06*width
            and .12*width <= r-x <= .2*width and .12*width <= b-y <= .2*width)


class _Preflight:
    """Intercept preflight reads only. A later cold start gets its own check."""

    def __init__(self, device, progress, blocked, bounds):
        self._device = device
        self._progress = progress
        self._blocked = blocked
        self._bounds = bounds
        self._opening = self._dismissed = self._known_only = self._deferred = False

    def __getattr__(self, name):
        return getattr(self._device, name)

    def launch(self):
        self._device.launch()
        self._opening, self._dismissed, self._deferred = True, False, False

    def restart(self):
        self._device.restart()
        self._opening, self._dismissed, self._deferred = True, False, False

    def _controls(self, root):
        android = self.platform == 'android'
        close = '关闭活动' if android else '关闭活动弹框'
        controls = {close: [], '查看活动': []}
        for node in root.iter():
            if node.get('visible') == 'false' or node.get('visible-to-user') == 'false':
                continue
            if android:
                names = {node.get('content-desc')}
            elif node.get('type') == 'XCUIElementTypeButton':
                names = {node.get('name'), node.get('label')}
            else:
                continue
            for name in names & controls.keys():
                controls[name].append(node)
        return controls[close], controls['查看活动']

    def _check_overlay(self, root):
        for node in root.iter():
            if node.get('visible') == 'false' or node.get('visible-to-user') == 'false':
                continue
            if (node.get('type') in ('XCUIElementTypeAlert', 'XCUIElementTypeSheet')
                    or node.get('class', '').endswith('Dialog')
                    or 'permissioncontroller' in node.get('package', '')):
                raise self._blocked('存在系统询问或其他弹层，未点击活动控件')

    def _popup(self, root):
        close, view = self._controls(root)
        if close or self._known_only:
            self._check_overlay(root)
        if not close:
            if view and self._known_only:
                raise self._blocked('活动弹窗控件不完整，未执行关闭')
            return None
        if len(close) != 1 or len(view) != 1:
            raise self._blocked('无法唯一确认活动弹窗的查看和关闭控件')
        button, view = close[0], view[0]
        android = self.platform == 'android'
        for node in (button, view):
            if node.get('enabled') == 'false' or (android and node.get('package') != _ANDROID):
                raise self._blocked('活动弹窗控件不可用或不属于目标应用')
        if android and button.get('clickable') != 'true':
            raise self._blocked('活动关闭控件不可点击')
        rect, other = self._bounds(button), self._bounds(view)
        if any(x < 0 or y < 0 or r <= x or b <= y for x, y, r, b in (rect, other)):
            raise self._blocked('活动弹窗控件位置无效')
        x, y = (rect[0]+rect[2])//2, (rect[1]+rect[3])//2
        if other[0] <= x < other[2] and other[1] <= y < other[3]:
            raise self._blocked('活动弹窗关闭位置与查看按钮重叠')
        return rect, other

    _qa_observe = False

    def _campaign(self, view):
        viewport = None
        if self.platform == 'android':
            if not _focused(self._device, '.main.shell.MainActivity'):
                raise self._blocked('活动弹窗不在目标 App 主界面')
            data = self.call('exec-out', 'screencap', '-p')
        else:
            if self.call('GET','/wda/activeAppInfo')['value'].get('bundleId') != self.package:
                raise self._blocked('活动弹窗不在目标 iPhone 应用内')
            viewport = self.call('GET','/window/size')['value']
            data = self.call('GET','/screenshot')['value']
        try:
            if viewport is not None:
                data = base64.b64decode(data, validate=True)
            if self._qa_observe and self.package == 'com.kfb.3dhd':
                return _artwork(data, view, viewport, tablet=True)
            campaign = _artwork(data, view, viewport)
            if campaign == '晒单耗材' and not self._qa_observe:
                return None
            return campaign
        except (TypeError, ValueError, OSError, struct.error, KeyError, ZeroDivisionError,
                subprocess.SubprocessError):
            return None

    def _confirm_close(self, pair, campaign):
        self._progress('预检发现活动弹窗，正在复核关闭控件')
        time.sleep(.18)
        if self._popup(self._device.source()) != pair:
            raise self._blocked('活动弹窗已变化，未点击旧位置')
        if campaign and self._campaign(pair[1]) != campaign:
            raise self._blocked('活动画面已变化，停止关闭')
        self._close(pair[0])
        self._dismissed = True

    def _close(self, rect):
        x, y, right, bottom = rect
        if self.platform == 'android':
            if not _focused(self._device, '.main.shell.MainActivity'):
                raise self._blocked('活动弹窗不在目标 App 主界面')
            self._device.tap((x+right)//2, (y+bottom)//2)
            return
        def active():
            return self.call('GET', '/wda/activeAppInfo')['value'].get('bundleId') == self.package
        if not active():
            raise self._blocked('活动弹窗不在目标 iPhone 应用内')
        items = self.call('POST', '/elements',
                          {'using': 'accessibility id', 'value': '关闭活动弹框'})['value']
        ids = set(items[0].values()) if isinstance(items, list) and len(items) == 1 else set()
        uid = ids.pop() if len(ids) == 1 else None
        if not isinstance(uid, str) or not re.fullmatch(r'[\w-]{1,128}', uid):
            raise self._blocked('无法唯一定位 iPhone 活动关闭控件')
        path = '/element/' + uid
        live = self.call('GET', path + '/rect')['value']
        if (any(abs(live[k] - expected) >= 2 for k, expected in
                zip(('x', 'y', 'width', 'height'), (x, y, right-x, bottom-y))) or not active()):
            raise self._blocked('iPhone 前台或活动弹窗位置已变化')
        self.call('POST', path + '/click', {})

    def _update_buttons(self, root):
        prefix = _ANDROID + ':id/base_u3d_dlg_'
        nodes = [n for n in root.iter() if n.get('resource-id', '').startswith(prefix)]
        if not nodes:
            return None
        self._check_overlay(root)
        buttons = []
        for suffix, label in (('title', '发布新版本啦'), ('update_content_title', '更新内容'),
                              ('btn_later', '下次再说'), ('btn_update', '立即更新')):
            choices = [n for n in nodes if n.get('resource-id') == prefix + suffix]
            if len(choices) != 1 or choices[0].get('package') != _ANDROID or choices[0].get('text') != label:
                raise self._blocked('未能确认可选升级弹窗，未操作')
            node = choices[0]
            if suffix.startswith('btn_'):
                if node.get('enabled') != 'true' or node.get('clickable') != 'true' or node.get('visible-to-user') == 'false':
                    raise self._blocked('升级控件不可用，未操作')
                buttons.append(self._bounds(node))
        (l, t, r, b), (x, y, right, bottom) = buttons
        if not (0 <= l < r <= x < right and 0 <= t < b and 0 <= y < bottom and max(y, t) < min(b, bottom)):
            raise self._blocked('升级选项无法安全区分')
        return buttons

    def _startup_source(self):
        if (self.platform != 'android' or self._known_only
                or getattr(self._device, 'device_id', '') != 'UQG0220513008845'):
            return self._device.source()
        activity = 'com.mango.bridge.update.ui.AppUpdateTransAct'
        try:
            root = self._device.source()
        except self._blocked as exc:
            # The native updater can replace the animated home while it is captured.
            # Discard that frame and read the new window once, never tap from stale data.
            if str(exc) != '当前界面不属于目标应用，已丢弃预检画面' or not _focused(self._device, activity):
                raise
            root = self._device.source()
            if not self._update_buttons(root):
                raise
        buttons = self._update_buttons(root)
        if not buttons:
            return root
        if (self._deferred or not _focused(self._device, activity)
                or self._update_buttons(self._device.source()) != buttons or not _focused(self._device, activity)):
            raise self._blocked('升级提示重复或窗口已变化，未操作')
        l, t, r, b = buttons[0]
        self._deferred = True
        self._device.tap((l + r) // 2, (t + b) // 2)
        for _ in range(5):
            time.sleep(.35)
            root = self._device.source()
            if not self._update_buttons(root) and _focused(self._device, '.main.shell.MainActivity'):
                self._progress('已选择下次再说并确认返回智小白首页')
                return root
        raise self._blocked('未确认升级提示消失，已停止重复点击')

    def source(self):
        # A launch may briefly expose the home page before the campaign loads.
        # Continue checking later preflight reads without delaying each one.
        opening, self._opening = self._opening, False
        root = self._startup_source()
        popup = self._popup(root)
        for _ in range(2 if opening else 0):
            if popup:
                break
            time.sleep(.35)
            root = self._startup_source()
            popup = self._popup(root)
        if not popup:
            return root
        if self._dismissed:
            raise self._blocked('活动弹窗再次出现，已停止重复点击')
        close, view = popup
        # Existing small native action buttons retain the single-click limit.
        # Artwork-sized surfaces must match the approved layout and picture.
        artwork = view[2]-view[0] > close[2]-close[0] or view[3]-view[1] > close[3]-close[1]
        first = self._campaign(view) if _art_layout(popup) else None
        if (self._known_only or artwork) and not first:
            raise self._blocked('无法确认活动画面，未点击关闭')
        self._confirm_close(popup, first)
        # Only the two different observed campaigns may follow one another.
        # A moving dialog, a repeated image, or a partial tree is never tapped.
        for attempt in range(2):
            clear = False
            for _ in range(4):
                time.sleep(.25)
                root = self._startup_source()
                self._check_overlay(root)
                closes, views = self._controls(root)
                if not closes and not views:
                    if first and not clear:
                        # One transient home frame can separate the two images.
                        clear = True
                        continue
                    self._progress('已关闭活动弹窗，继续环境核验')
                    return root
                clear = False
                if attempt or not first or len(closes) != 1 or len(views) != 1:
                    continue
                if self._popup(root) != popup:
                    continue
                second = self._campaign(popup[1])
                if second and second != first:
                    self._progress('确认连续活动：'+first+'、'+second+'，正在复核第二个活动')
                    self._confirm_close(popup, second)
                    break
            else:
                break
        raise self._blocked('活动弹窗关闭后仍可见，停止环境核验')
